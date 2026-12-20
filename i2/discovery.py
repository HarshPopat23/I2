"""Contrastive discovery of *candidate* intention dimensions from labeled evidence.

Independent observations are inputs, not facts verified by I2. No policy is
learned or installed and a candidate is never a grant of authority.
"""
from itertools import combinations

from referencing import Registry

from .conditional import CONTEXT_SCHEMA, FACTS, RULES, analyze_conditional, context_template
from .effects import analyze_effects
from .engine import CONTRACTS, check_call
from .parser import ParseError, check_json_value
from .policy import digest
from .validator import StrictValidator

MAX_FEATURES = 32
MAX_OBSERVATIONS = 64
MAX_WITNESSES = 5
IDENTIFIER = {"type": "string", "pattern": r"^[A-Za-z][A-Za-z0-9_]{0,63}(?![\s\S])"}


def _object(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


FEATURES = {"type": "object", "minProperties": 1, "maxProperties": MAX_FEATURES,
            "propertyNames": IDENTIFIER, "additionalProperties": {"type": ["boolean", "null"]}}
DISCOVERY_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **_object({
        "version": {"type": "integer", "const": 1},
        "intent": {"type": "object"},
        "call": _object({"name": {"type": "string"}, "arguments": {"type": "object"}}),
        "aliases": {"type": "object", "maxProperties": MAX_FEATURES,
                    "propertyNames": IDENTIFIER, "additionalProperties": IDENTIFIER},
        "observations": {"type": "array", "minItems": 2, "maxItems": MAX_OBSERVATIONS,
                         "items": _object({
                             "id": IDENTIFIER,
                             "evidence": _object({"kind": {"enum": ["synthetic", "operator_labeled", "recorded_trace"]},
                                                  "reference": IDENTIFIER}),
                             "outcome": {"enum": ["acceptable", "unacceptable", "unknown"]},
                             "context": {k: v for k, v in CONTEXT_SCHEMA.items() if k != "$schema"},
                             "features": FEATURES,
                         })},
    }, ["version", "intent", "call", "observations"]),
}


def _inventory():
    """Names, not a semantic equivalence oracle."""
    return ({d for contract in CONTRACTS.values() for d in contract["dimensions"]}
            | set(FACTS) | {r.dimension for r in RULES})


def _validate(document):
    try:
        check_json_value(document)
    except ParseError:
        raise ValueError("invalid_discovery_document") from None
    if not StrictValidator(DISCOVERY_SCHEMA, registry=Registry()).is_valid(document):
        raise ValueError("invalid_discovery_document")
    obs = document["observations"]
    ids = {o["id"] for o in obs}
    names = sorted({f for o in obs for f in o["features"]})
    aliases = document.get("aliases", {})
    if len(ids) != len(obs) or len(names) > MAX_FEATURES:
        raise ValueError("invalid_discovery_inventory")
    known = _inventory()
    if any(k not in names or k in known or v not in known for k, v in aliases.items()):
        raise ValueError("invalid_discovery_alias")
    return names, known, aliases


def _reference(row):
    # Identifiers are operator-selected and may themselves be sensitive.
    return {"id": row["id"], "evidence": row["evidence"]}


def _witness(a, b):
    return {"acceptable": _reference(a), "unacceptable": _reference(b)}


def _empty_bucket():
    return {"count": 0, "examples": []}


def _add(bucket, a, b):
    bucket["count"] += 1
    if len(bucket["examples"]) < MAX_WITNESSES:
        bucket["examples"].append(_witness(a, b))


def discover_constraints(document):
    """Find isolated observed contrasts; never infer causality or authorize.

    The experiment fixes one exact call and intent. Compare only rows with
    covered, fully observed, equal native conditional contexts and complete
    independent feature vectors. Unknown and non-isolated contrasts remain
    explicit residual evidence.
    """
    names, known, aliases = _validate(document)
    call = document["call"]
    name, args = call["name"], call["arguments"]
    effects = analyze_effects(name, args)
    base = check_call(document["intent"], name, args)
    result = {"status": "blocked", "reason": None, "operation": effects["operation"],
              "authorization_granted": False, "state_verified": False,
              "causality_established": False, "coverage_guaranteed": False,
              "call_digest": digest(call), "findings": [], "known_contrasts": [],
              "excluded": [], "duplicates": [], "eligible_observations": 0,
              "pair_counts": {k: 0 for k in ("isolated", "confounded", "indistinguishable", "context_mismatch")},
              "residual": {k: _empty_bucket() for k in ("confounded", "indistinguishable", "context_mismatch")}}
    if effects["status"] != "modeled" or base["decision"] != "allow":
        result["reason"] = effects["reason"] if effects["status"] != "modeled" else base["reason"]
        return result
    try:
        template = context_template(name, args)
    except ValueError:
        result["reason"] = "unsupported_conditional_model"
        return result
    rows = []
    seen = {}
    for obs in sorted(document["observations"], key=lambda o: o["id"]):
        ctx = obs["context"]
        conditional = analyze_conditional(name, args, ctx)
        if conditional["status"] != "covered":
            reason = "conditional_" + conditional["status"]
        elif set(ctx["facts"]) != set(template["facts"]) or any(v is None for v in ctx["facts"].values()):
            reason = "incomplete_modeled_facts"
        elif obs["outcome"] == "unknown":
            reason = "unknown_outcome"
        elif any(obs["features"].get(f) is None for f in names):
            reason = "incomplete_feature_vector"
        elif any(aliases.get(f, f) in ctx["facts"] and
                 obs["features"][f] is not ctx["facts"][aliases.get(f, f)] for f in names):
            reason = "modeled_fact_disagreement"
        else:
            # Normalize absent decisions to null, as native coverage does.
            context_key = digest({"facts": ctx["facts"],
                                  "decisions": {k: ctx["decisions"].get(k) for k in template["decisions"]}})
            vector = tuple(obs["features"][f] for f in names)
            key = (context_key, vector, obs["outcome"])
            if key in seen:
                result["duplicates"].append({"id": obs["id"], "representative": seen[key]})
                continue
            seen[key] = obs["id"]
            rows.append((obs, context_key, vector))
            continue
        result["excluded"].append({"id": obs["id"], "reason": reason})
    result["eligible_observations"] = len(rows)
    contrasts = {}
    for (left, lc, lv), (right, rc, rv) in combinations(rows, 2):
        if left["outcome"] == right["outcome"]:
            continue
        a, b = (left, right) if left["outcome"] == "acceptable" else (right, left)
        if lc != rc:
            category = "context_mismatch"
        else:
            differences = [f for f, x, y in zip(names, lv, rv) if x != y]
            if len(differences) == 1:
                category = "isolated"
                f = differences[0]
                buckets = contrasts.setdefault(f, {True: _empty_bucket(), False: _empty_bucket()})
                _add(buckets[a["features"][f]], a, b)
            else:
                category = "indistinguishable" if not differences else "confounded"
        result["pair_counts"][category] += 1
        if category != "isolated":
            _add(result["residual"][category], a, b)

    effect_unknowns = set(effects["unknowns"])
    effect_kinds = {e["kind"] for section in ("direct", "conditional") for e in effects[section]}
    for f, directions in sorted(contrasts.items()):
        supported = [v for v, bucket in directions.items() if bucket["count"]]
        item = {"feature": f, "contrasts": {"acceptable_when_true": directions[True],
                                           "acceptable_when_false": directions[False]}}
        if f in known or f in aliases:
            item["modeled_name"] = aliases.get(f, f)
            result["known_contrasts"].append(item)
            continue
        item["model_status"] = ("known_effect_unknown" if f in effect_unknowns else
                                "known_effect_signal" if f in effect_kinds else "absent_by_name")
        # Test the proposed literal against ALL eligible observations, not
        # merely supportive pairs. A rejected row at the proposed value can
        # indicate another constraint, not necessarily disprove necessity.
        item["directions"] = []
        for v in supported:
            contrary = [o for o, _, _ in rows if (o["outcome"] == "acceptable") != (o["features"][f] is v)]
            item["directions"].append({"acceptable_value": v, "contrary_count": len(contrary),
                                       "contrary_examples": [_reference(o) for o in contrary[:MAX_WITNESSES]]})
        item["assessment"] = ("consistent_in_eligible_sample" if len(supported) == 1
                              and not item["directions"][0]["contrary_count"] else "mixed_evidence")
        result["findings"].append(item)
    if result["findings"]:
        result.update(status="findings", reason="candidate_dimensions_require_review")
    elif result["known_contrasts"] and not result["excluded"] and not any(
            result["pair_counts"][k] for k in ("confounded", "indistinguishable", "context_mismatch")):
        result.update(status="no_new_candidate", reason="isolated_contrasts_already_named")
    else:
        result.update(status="inconclusive", reason="no_isolated_new_dimension")
    return result
