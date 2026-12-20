"""Symbolic comparison of *hypothetical* GitHub request scopes.

The fragment is explicitly bounded, but does not enumerate requests. It is
not an intent format, runtime authorizer, or a general JSON Schema compiler.
"""
import re
import time

from referencing import Registry

from .effects import MODELS, _compatible, analyze_effects
from .parser import MAX_INTEGER, ParseError, check_json_value
from .validator import CONTRACTS, StrictValidator

MAX_RESOURCE_LENGTH = 256
MAX_PAYLOAD_BYTES = 4096
MAX_CANDIDATES = 4
MAX_RULES = 16
MAX_CHOICES = 16
QUERY_TIMEOUT_MS = 2500
TOTAL_TIMEOUT_MS = 15000

# Only the current, explicitly understood field schemas are translated.
# A change to their grammar must be reviewed, not silently approximated.
_IDENTIFIER = r"^[A-Za-z0-9_.-]+(?![\s\S])"
_BRANCH = r"^[A-Za-z0-9][A-Za-z0-9._/-]*(?![\s\S])"
_REF = r"^refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]*(?![\s\S])"
_PATH = r"^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)[A-Za-z0-9_. /-]+(?<!/)(?![\s\S])"
_SHA = r"^[0-9a-fA-F]{40}(?![\s\S])"
_PATTERNS = {_IDENTIFIER: "identifier", _BRANCH: "branch", _REF: "ref", _PATH: "path", _SHA: "sha"}

_LITERAL = {"type": ["string", "integer"]}
_PREDICATE = {
    "oneOf": [
        {"type": "object", "properties": {key: schema}, "required": [key], "additionalProperties": False}
        for key, schema in (
            ("eq", _LITERAL),
            ("one_of", {"type": "array", "items": _LITERAL, "minItems": 1,
                        "maxItems": MAX_CHOICES, "uniqueItems": True}),
            ("any", {"const": True}),
            ("prefix", {"type": "string", "minLength": 1, "maxLength": MAX_RESOURCE_LENGTH}),
            ("subtree", {"type": "string", "minLength": 1, "maxLength": MAX_RESOURCE_LENGTH}),
            ("range", {"type": "object", "properties": {"min": {"type": "integer", "minimum": 1},
                       "max": {"type": "integer", "minimum": 1}},
                       "minProperties": 1, "additionalProperties": False}),
        )
    ]
}
_RULE = {"type": "object", "properties": {
    "operation": {"enum": sorted(MODELS)},
    "where": {"type": "object", "additionalProperties": _PREDICATE}},
    "required": ["operation", "where"], "additionalProperties": False}
AMBIGUITY_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {"version": {"type": "integer", "const": 1},
                   "candidates": {"type": "array", "minItems": 2, "maxItems": MAX_CANDIDATES,
                       "items": {"type": "object", "properties": {
                           "id": {"type": "string", "minLength": 1, "maxLength": 64,
                                  "pattern": r"^[A-Za-z0-9_.-]+(?![\s\S])"},
                           "allow": {"type": "array", "items": _RULE, "maxItems": MAX_RULES},
                           "deny": {"type": "array", "items": _RULE, "maxItems": MAX_RULES}},
                           "required": ["id", "allow", "deny"], "additionalProperties": False}}},
    "required": ["version", "candidates"], "additionalProperties": False,
}


def _field_kind(schema):
    if schema == {"type": "integer", "minimum": 1}:
        return "integer"
    if set(schema) == {"enum"} and schema["enum"] and all(type(v) is str and re.fullmatch(r"[A-Za-z0-9_.-]+", v) and len(v) <= MAX_RESOURCE_LENGTH for v in schema["enum"]):
        return "enum"
    if schema in ({"type": "string"}, {"type": "string", "minLength": 1}):
        return "payload"
    pattern = schema.get("pattern")
    if type(pattern) is str and pattern in _PATTERNS and (
        schema == {"type": "string", "pattern": pattern, "minLength": 1}
        or (pattern == _SHA and schema == {"type": "string", "pattern": pattern})
    ):
        return _PATTERNS[pattern]
    raise ValueError("unsupported_ambiguity_contract_schema")


def _fields(operation):
    model = MODELS[operation]
    try:
        if not _compatible(model):
            raise ValueError("unsupported_ambiguity_contract_drift")
        props = CONTRACTS[model.tasks[0]]["schema"]["properties"]
        return {key: (_field_kind(props[key]), props[key]) for key in model.fields}
    except (KeyError, TypeError):
        raise ValueError("unsupported_ambiguity_contract_drift") from None


def _literal_valid(value, kind, schema):
    if not StrictValidator(schema, registry=Registry()).is_valid(value):
        return False
    if kind == "integer":
        return type(value) is int and 1 <= value <= MAX_INTEGER
    if kind == "payload":
        return len(value.encode("utf-8")) <= MAX_PAYLOAD_BYTES
    return value.isascii() and len(value) <= MAX_RESOURCE_LENGTH


def _validate_predicate(predicate, kind, schema):
    op, value = next(iter(predicate.items()))
    if op in ("eq", "one_of"):
        values = [value] if op == "eq" else value
        if not all(_literal_valid(v, kind, schema) for v in values):
            raise ValueError("invalid_ambiguity_literal")
    elif kind == "payload":
        # Never guess or broaden message/body/title/content payloads.
        raise ValueError("unsupported_ambiguity_payload_predicate")
    elif op == "any":
        return
    elif op == "range" and kind == "integer":
        if value.get("min", 1) > value.get("max", MAX_INTEGER):
            raise ValueError("invalid_ambiguity_range")
    elif op == "prefix" and kind in _PATTERNS.values():
        if not re.fullmatch(r"[A-Za-z0-9_. /-]+", value):
            raise ValueError("invalid_ambiguity_prefix")
    elif op == "subtree" and kind == "path":
        if not _literal_valid(value, kind, schema):
            raise ValueError("invalid_ambiguity_subtree")
    else:
        raise ValueError("unsupported_ambiguity_predicate")


def validate_ambiguity(document):
    """Strict structural and semantic validation, never a grant of authority."""
    try:
        check_json_value(document)
    except ParseError:
        raise ValueError("invalid_ambiguity_document") from None
    if not StrictValidator(AMBIGUITY_SCHEMA, registry=Registry()).is_valid(document):
        raise ValueError("invalid_ambiguity_document")
    candidates = document["candidates"]
    if len({candidate["id"] for candidate in candidates}) != len(candidates):
        raise ValueError("duplicate_ambiguity_candidate")
    fields = {}
    for candidate in candidates:
        for side in ("allow", "deny"):
            for rule in candidate[side]:
                operation = rule["operation"]
                if operation not in fields:
                    fields[operation] = _fields(operation)
                model_fields = fields[operation]
                if set(rule["where"]) != set(model_fields):
                    raise ValueError("ambiguity_fields_must_match_operation")
                for key, predicate in rule["where"].items():
                    _validate_predicate(predicate, *model_fields[key])
    return fields


def _matches(value, predicate):
    """Independent concrete interpreter; no Z3 calls or decoded model reuse."""
    op, operand = next(iter(predicate.items()))
    if op == "any":
        return True
    if op == "eq":
        return type(value) is type(operand) and value == operand
    if op == "one_of":
        return any(type(value) is type(item) and value == item for item in operand)
    if op == "range":
        return operand.get("min", 1) <= value <= operand.get("max", MAX_INTEGER)
    if op == "prefix":
        return value.startswith(operand)
    if op == "subtree":
        return value == operand or value.startswith(operand + "/")
    raise ValueError("unsupported_ambiguity_predicate")


def _candidate_allows(candidate, operation, arguments):
    def match(rule):
        return rule["operation"] == operation and all(
            _matches(arguments[key], predicate) for key, predicate in rule["where"].items())
    return any(map(match, candidate["allow"])) and not any(map(match, candidate["deny"]))


def evaluate_candidates(document, call):
    """Concrete membership in hypothetical candidate scopes, not native authorization."""
    return _evaluate_validated(document, validate_ambiguity(document), call)


def _evaluate_validated(document, fields, call):
    try:
        check_json_value(call)
    except ParseError:
        raise ValueError("invalid_ambiguity_call") from None
    if type(call) is not dict or set(call) != {"name", "arguments"}:
        raise ValueError("invalid_ambiguity_call")
    effects = analyze_effects(call["name"], call["arguments"])
    if effects["status"] != "modeled":
        raise ValueError("invalid_ambiguity_call")
    operation = effects["operation"]
    model_fields = fields.get(operation) or _fields(operation)
    if not all(_literal_valid(call["arguments"][key], *domain) for key, domain in model_fields.items()):
        raise ValueError("outside_ambiguity_domain")
    return {c["id"]: _candidate_allows(c, operation, call["arguments"]) for c in document["candidates"]}


def _regex(z3, kind):
    alnum = z3.Union(z3.Range("a", "z"), z3.Range("A", "Z"), z3.Range("0", "9"))
    basic = z3.Union(alnum, z3.Re("_"), z3.Re("-"), z3.Re("."))
    branch = z3.Concat(alnum, z3.Star(z3.Union(basic, z3.Re("/"))))
    if kind == "identifier":
        return z3.Plus(basic)
    if kind == "branch":
        return branch
    if kind == "ref":
        return z3.Concat(z3.Re("refs/heads/"), branch)
    if kind == "sha":
        return z3.Loop(z3.Union(z3.Range("0", "9"), z3.Range("a", "f"), z3.Range("A", "F")), 40, 40)
    if kind == "path":
        # Segments are nonempty, not "." or ".."; slash separates segments.
        non_dot = z3.Union(alnum, z3.Re("_"), z3.Re("-"), z3.Re(" "))
        chars = z3.Union(non_dot, z3.Re("."))
        segment = z3.Union(
            z3.Concat(z3.Star(z3.Re(".")), non_dot, z3.Star(chars)),
            z3.Concat(z3.Re("..."), z3.Star(z3.Re("."))))
        return z3.Concat(segment, z3.Star(z3.Concat(z3.Re("/"), segment)))
    raise ValueError("unsupported_ambiguity_contract_schema")


def _workflow_regex(z3):
    filename = z3.Union(z3.Range("a", "z"), z3.Range("A", "Z"), z3.Range("0", "9"),
                        z3.Re("_"), z3.Re("-"), z3.Re("."), z3.Re(" "))
    return z3.Concat(z3.Re(".github/workflows/"), z3.Star(filename),
                     z3.Union(z3.Re(".yml"), z3.Re(".yaml")))


class _SymbolicOperation:
    def __init__(self, z3, operation, fields, candidates):
        self.z3, self.operation = z3, operation
        self.fields = fields
        self.variables, self.payloads, self.constraints = {}, {}, []
        rules = [r for c in candidates for side in ("allow", "deny") for r in c[side]
                 if r["operation"] == operation]
        for key, (kind, schema) in fields.items():
            if kind == "payload":
                # Exact payloads only, represented by indexes to preserve arbitrary UTF-8
                # exactly instead of depending on solver-specific string escapes.
                values = sorted({v for r in rules for v in (
                    r["where"][key]["one_of"] if "one_of" in r["where"][key]
                    else [r["where"][key]["eq"]])})
                self.payloads[key] = values
                variable = z3.Int(key)
                self.constraints.extend((variable >= 0, variable < len(values)))
            elif kind == "integer":
                variable = z3.Int(key)
                self.constraints.extend((variable >= 1, variable <= MAX_INTEGER))
            else:
                variable = z3.String(key)
                self.constraints.append(z3.Length(variable) <= MAX_RESOURCE_LENGTH)
                if kind == "enum":
                    self.constraints.append(z3.Or(*[variable == z3.StringVal(v) for v in schema["enum"]]))
                else:
                    self.constraints.append(z3.InRe(variable, _regex(z3, kind)))
            self.variables[key] = variable
        self.predicates = [self._candidate(c) for c in candidates]

    def _predicate(self, key, constraint):
        z3 = self.z3
        variable = self.variables[key]
        op, operand = next(iter(constraint.items()))
        if op == "any":
            return z3.BoolVal(True)
        if op in ("eq", "one_of"):
            values = [operand] if op == "eq" else operand
            if key in self.payloads:
                values = [self.payloads[key].index(value) for value in values]
            return z3.Or(*[variable == value for value in values])
        if op == "range":
            return z3.And(variable >= operand.get("min", 1),
                          variable <= operand.get("max", MAX_INTEGER))
        if op == "prefix":
            return z3.PrefixOf(operand, variable)
        if op == "subtree":
            return z3.Or(variable == operand, z3.PrefixOf(operand + "/", variable))
        raise ValueError("unsupported_ambiguity_predicate")

    def _candidate(self, candidate):
        z3 = self.z3
        def union(side):
            return z3.Or(*[z3.And(*[self._predicate(key, predicate) for key, predicate in rule["where"].items()])
                           for rule in candidate[side] if rule["operation"] == self.operation])
        return z3.And(union("allow"), z3.Not(union("deny")))

    def partitions(self):
        if self.operation in ("update_file", "delete_file"):
            workflow = self.z3.InRe(self.variables["path"], _workflow_regex(self.z3))
            return (("workflow_definition", workflow), ("other_path", self.z3.Not(workflow)))
        return (("all", self.z3.BoolVal(True)),)

    def decode(self, model):
        args = dict(MODELS[self.operation].fixed)
        for key, variable in self.variables.items():
            value = model.eval(variable, model_completion=True)
            if key in self.payloads:
                args[key] = self.payloads[key][value.as_long()]
            elif self.fields[key][0] == "integer":
                args[key] = value.as_long()
            else:
                args[key] = value.as_string()
        return {"name": MODELS[self.operation].tool, "arguments": args}


def _solve(symbolic, condition, deadline):
    z3 = symbolic.z3
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        return "unknown", None
    solver = z3.Solver()
    solver.set(timeout=min(QUERY_TIMEOUT_MS, remaining))
    try:
        solver.add(*symbolic.constraints, condition)
        status = solver.check()
        if status == z3.unsat:
            return "no_difference", None
        if status == z3.sat:
            return "different", symbolic.decode(solver.model())
    except (z3.Z3Exception, IndexError):
        # Never certify an undecodable model or solver error as equivalence.
        pass
    return "unknown", None


def analyze_ambiguity(document):
    """Find directional disagreements for each candidate, operation and partition.

    Each query asks for a request allowed by that candidate and denied by at
    least one other. An UNSAT result is local to the modeled fragment;
    timeouts or unsupported input are never reported as equivalence.
    """
    fields = validate_ambiguity(document)
    try:
        import z3
    except ImportError:
        raise ValueError("Z3 unavailable; install i2-intent-coverage[solver]") from None
    candidates = document["candidates"]
    operations = sorted({rule["operation"] for c in candidates for rule in c["allow"]})
    deadline = time.monotonic() + TOTAL_TIMEOUT_MS/1000
    queries = []
    for operation in operations:
        symbolic = _SymbolicOperation(z3, operation, fields[operation], candidates)
        for partition, predicate in symbolic.partitions():
            for index, candidate in enumerate(candidates):
                # A candidate with no allow rules for this operation cannot witness this direction.
                if not any(rule["operation"] == operation for rule in candidate["allow"]):
                    continue
                condition = z3.And(predicate, symbolic.predicates[index],
                                   z3.Or(*[z3.Not(other) for i, other in enumerate(symbolic.predicates) if i != index]))
                status, call = _solve(symbolic, condition, deadline)
                query = {"candidate": candidate["id"], "operation": operation, "partition": partition,
                         "status": status}
                if status == "unknown":
                    query["reason"] = "solver_unknown_or_budget"
                if status == "different":
                    try:
                        verdicts = _evaluate_validated(document, fields, call)
                        effects = analyze_effects(call["name"], call["arguments"])
                        workflow = any(e["kind"] in ("workflow_definition_changed", "workflow_definition_removed")
                                       for e in effects["conditional"])
                        if (not verdicts[candidate["id"]] or all(verdicts.values())
                                or effects["operation"] != operation
                                or (partition != "all" and workflow != (partition == "workflow_definition"))):
                            raise ValueError("witness_mismatch")
                    except (ValueError, KeyError, TypeError):
                        query.update(status="unknown", reason="witness_validation_failed")
                    else:
                        query.update(witness=call, hypothetical_membership=verdicts, effects=effects)
                queries.append(query)
    differences = sum(q["status"] == "different" for q in queries)
    unknown = sum(q["status"] == "unknown" for q in queries)
    return {"status": "ambiguous" if differences else "inconclusive" if unknown else "equivalent",
            "complete": unknown == 0, "authorization_evaluated": False,
            "domain": {"kind": "symbolic_bounded_fragment", "max_resource_length": MAX_RESOURCE_LENGTH,
                       "max_payload_bytes": MAX_PAYLOAD_BYTES, "max_integer": MAX_INTEGER,
                       "payloads": "explicit_literals_only"},
            "solver": "z3", "candidate_ids": [c["id"] for c in candidates],
            "queried_operations": operations, "queries": queries,
            "counts": {"different": differences, "unknown": unknown,
                       "no_difference": len(queries) - differences - unknown}}
