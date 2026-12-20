"""Versioned, evidence-preserving intent claims and conservative resolution.

The input is trusted operator configuration, not a conversation authenticator.
A denial is a veto of a dimension, not a negative value or a set subtraction.
"""
from copy import deepcopy
import json

from referencing import Registry

from .parser import MAX_BYTES, ParseError, check_json_value
from .validator import CONTRACTS, StrictValidator, _issue, _validate_legacy

VERSION = 1
STATES = ("confirmed", "denied", "suggested", "unknown")
AUTHORITY = ("operator", "legacy")
PROVENANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "source": {"enum": ["operator", "agent", "legacy", "unspecified"]},
        "reference": {"type": "string", "minLength": 1, "maxLength": 256},
    },
    "required": ["source"],
    "additionalProperties": False,
}
CLAIM_SCHEMA = {
    "type": "object",
    "properties": {
        "state": {"enum": list(STATES)},
        "provenance": PROVENANCE_SCHEMA,
        "value": {},
    },
    "required": ["state", "provenance"],
    "additionalProperties": False,
    "allOf": [
        {"if": {"properties": {"state": {"enum": ["confirmed", "suggested"]}}},
         "then": {"required": ["value"]},
         "else": {"not": {"required": ["value"]}}},
        {"if": {"properties": {"state": {"enum": ["confirmed", "denied"]}}},
         "then": {"properties": {"provenance": {"properties": {
             "source": {"enum": list(AUTHORITY)}}}}}},
    ],
}
INTENT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "version": {"type": "integer", "const": VERSION},
        "task": {"enum": sorted(CONTRACTS)},
        "constraints": {"type": "object", "additionalProperties": {
            "type": "array", "minItems": 1, "items": CLAIM_SCHEMA}},
    },
    "required": ["version", "task", "constraints"],
    "additionalProperties": False,
}


def is_versioned(intent):
    return isinstance(intent, dict) and ("version" in intent or "constraints" in intent)


def _key(value):
    # JSON scalar types are not interchangeable (True != 1, 7.0 != 7).
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False)


def _resolve(intent):
    """Resolve structurally valid claims; retain no arbitrary winning value."""
    task = intent["task"]
    claims = intent["constraints"]
    contract = CONTRACTS[task]
    confirmed, states = {}, {}
    for field in contract["schema"]["required"]:
        entries = claims.get(field, [])
        values = {_key(c["value"]): c["value"] for c in entries if c["state"] == "confirmed"}
        veto = any(c["state"] == "denied" for c in entries)
        has_suggestion = any(c["state"] == "suggested" for c in entries)
        if len(values) > 1 or (values and veto):
            states[field] = "conflicting"
        elif veto:
            states[field] = "denied"
        elif values:
            value = next(iter(values.values()))
            confirmed[field] = value
            states[field] = ("denied" if field == contract.get("approval") and value is False
                             else "confirmed")
        elif has_suggestion:
            states[field] = "suggested"
        else:
            states[field] = "unknown"
    return {"task": task, "confirmed": confirmed}, states


def project_intent(intent):
    """Internal projection, only after validation/coverage has succeeded."""
    return _resolve(intent)[0] if is_versioned(intent) else intent


def validate_versioned(intent):
    """Validate every authoritative claim, then the complete resolved task."""
    result = {"status": "invalid", "task": None, "required": [], "valid_fields": [],
              "missing": [], "issues": [], "constraint_states": {}, "unmodeled_suggestions": []}
    try:
        check_json_value(intent)
    except ParseError as exc:
        result["issues"].append(_issue(exc.code, []))
        return result
    for error in StrictValidator(INTENT_SCHEMA, registry=Registry()).iter_errors(intent):
        path = list(error.absolute_path)
        field = path[1] if len(path) > 1 and path[0] == "constraints" else None
        result["issues"].append(_issue(error.validator, path, field))
    if result["issues"]:
        result["issues"].sort(key=lambda issue: (issue["path"], issue["code"]))
        return result

    task = intent["task"]
    schema = CONTRACTS[task]["schema"]
    properties = schema["properties"]
    invalid_fields = set()
    for field, entries in intent["constraints"].items():
        for index, claim in enumerate(entries):
            path = ["constraints", field, index]
            if field not in properties:
                if claim["state"] != "suggested":
                    result["issues"].append(_issue("unknown_field", path, field))
                continue
            if claim["state"] == "confirmed":
                for error in StrictValidator(properties[field], registry=Registry()).iter_errors(claim["value"]):
                    invalid_fields.add(field)
                    result["issues"].append(_issue(error.validator, [*path, "value", *error.absolute_path], field))
    projection, states = _resolve(intent)
    # Whole-object task constraints remain authoritative, even if individually
    # valid claims were resolved. Never drop a whole-schema condition.
    validation = _validate_legacy(projection)
    result.update(task=task, required=validation["required"],
                  valid_fields=[f for f in validation["valid_fields"] if f not in invalid_fields],
                  missing=validation["missing"], constraint_states=states,
                  unmodeled_suggestions=sorted(field for field, entries in intent["constraints"].items()
                                               if field not in properties and all(
                                                   c["state"] == "suggested" for c in entries)))
    for issue in validation["issues"]:
        field = issue.get("field")
        if field in invalid_fields:
            continue  # already reported at the exact claim pointer
        # Whole projection errors are explicitly identified as such.
        result["issues"].append({**issue, "path": "/projection" + issue["path"]})
    for field in invalid_fields:
        states[field] = "invalid"
    result["issues"].sort(key=lambda issue: (issue["path"], issue["code"]))
    result["status"] = ("invalid" if result["issues"] else
                        "incomplete" if result["missing"] else "valid")
    return result


def normalize_intent(intent):
    """Return deterministic, round-trippable v1 claims without changing authority."""
    from .validator import validate_intent

    report = validate_intent(intent)
    if report["status"] == "invalid":
        raise ValueError("Invalid intent; use i2 validate for diagnostics")
    if is_versioned(intent):
        claims = deepcopy(intent["constraints"])
    else:
        claims = {}
        for state in ("confirmed", "suggested"):
            for field, value in intent.get(state, {}).items():
                claims.setdefault(field, []).append({"state": state, "value": deepcopy(value),
                                                     "provenance": {"source": "legacy"}})
    for field in report["required"]:
        claims.setdefault(field, [{"state": "unknown", "provenance": {"source": "unspecified"}}])
    for field, entries in claims.items():
        # Retain distinct source references; remove only byte-equivalent claims.
        unique = {_key(entry): entry for entry in entries}
        claims[field] = [unique[key] for key in sorted(unique)]
    normalized = {"version": VERSION, "task": intent["task"],
                  "constraints": {field: claims[field] for field in sorted(claims)}}
    check_json_value(normalized)
    # The CLI emits compact JSON; guarantee its output fits the parser's limit.
    if len(_key(normalized)) + 1 > MAX_BYTES:
        raise ValueError("Normalized intent exceeds the input byte limit")
    return normalized
