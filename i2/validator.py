"""Schema validation shared by coverage, CLI and guarded execution."""
from importlib.resources import files

from jsonschema import Draft202012Validator, validators
from referencing import Registry

from .parser import ParseError, check_json_value, parse_json

# I2's stricter authorization profile: JSON Schema accepts 7.0 as an integer,
# but GitHub identifiers must be represented by an actual integer token.
StrictValidator = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda checker, instance: type(instance) is int
    ),
)


def load_contracts():
    catalog = parse_json(files("i2").joinpath("contracts/github.json").read_bytes())
    for contract in catalog.values():
        schema = contract["schema"]
        Draft202012Validator.check_schema(schema)
        if (schema.get("type") != "object" or schema.get("additionalProperties") is not False
                or set(schema["required"]) != set(schema["properties"])
                or set(schema["required"]) != set(contract["dimensions"])):
            raise ValueError("Invalid task contract coverage metadata")
    return catalog


CONTRACTS = load_contracts()

ENVELOPE_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "task": {"type": "string", "enum": sorted(CONTRACTS)},
        "confirmed": {"type": "object"},
        "suggested": {"type": "object"},
    },
    "required": ["task"],
    "additionalProperties": False,
}


def _pointer(parts):
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def _issue(code, path, field=None):
    result = {"code": code, "path": _pointer(path)}
    if field is not None:
        result["field"] = field
    return result


def _validate_legacy(intent):
    """Validate structure without granting authorization or inventing values.

    Missing top-level task dimensions are incomplete, not malformed. Invalid
    values or other schema violations take precedence over incompleteness.
    """
    result = {"status": "invalid", "task": None, "required": [],
              "valid_fields": [], "missing": [], "issues": []}
    try:
        check_json_value(intent)
    except ParseError as exc:
        result["issues"].append(_issue(exc.code, []))
        return result
    if isinstance(intent, dict) and isinstance(intent.get("task"), str):
        if intent["task"] in CONTRACTS:
            result["task"] = intent["task"]
    for error in StrictValidator(ENVELOPE_SCHEMA, registry=Registry()).iter_errors(intent):
        path = list(error.absolute_path)
        if error.validator == "additionalProperties":
            for key in sorted(set(intent) - set(ENVELOPE_SCHEMA["properties"])):
                result["issues"].append(_issue("unknown_field", [key]))
        elif error.validator == "required":
            result["issues"].append(_issue("required", ["task"]))
        else:
            result["issues"].append(_issue(error.validator, path))
    if result["issues"]:
        result["issues"].sort(key=lambda issue: (issue["path"], issue["code"]))
        return result

    task = result["task"]
    confirmed = intent.get("confirmed", {})
    schema = CONTRACTS[task]["schema"]
    required = schema["required"]
    result["required"] = list(required)
    result["missing"] = [key for key in required if key not in confirmed]
    bad_fields = set()
    for error in StrictValidator(schema, registry=Registry()).iter_errors(confirmed):
        path = list(error.absolute_path)
        if not path and list(error.absolute_schema_path) == ["required"]:
            # Missing top-level dimensions intentionally feed clarification.
            continue
        if not path and list(error.absolute_schema_path) == ["additionalProperties"]:
            for key in sorted(set(confirmed) - set(schema["properties"])):
                result["issues"].append(_issue("unknown_field", ["confirmed", key], key))
            continue
        field = path[0] if path and path[0] in schema["properties"] else None
        if field is not None:
            bad_fields.add(field)
        result["issues"].append(_issue(error.validator, ["confirmed", *path], field))
    result["valid_fields"] = [key for key in required if key in confirmed and key not in bad_fields]
    result["issues"].sort(key=lambda issue: (issue["path"], issue["code"]))
    result["status"] = ("invalid" if result["issues"] else
                        "incomplete" if result["missing"] else "valid")
    return result


def validate_intent(intent):
    """Validate either legacy intent or the versioned claim representation."""
    from .intent import is_versioned, validate_versioned
    if is_versioned(intent):
        return validate_versioned(intent)
    return _validate_legacy(intent)
