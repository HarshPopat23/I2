"""Deterministic coverage and exact argument comparison (no intent inference)."""
from importlib.resources import files
import json
from jsonschema import Draft202012Validator

RISK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def load_contracts():
    return json.loads(files("i2").joinpath("contracts/github.json").read_text(encoding="utf-8"))


CONTRACTS = load_contracts()


def strict_json(text):
    """Reject ambiguous duplicate object keys and non-JSON numeric constants."""
    def object_hook(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def bad_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    return json.loads(text, object_pairs_hook=object_hook, parse_constant=bad_constant)


def analyze(intent):
    """Return coverage of modeled dimensions; proposed values never count."""
    result = {"status": "invalid", "task": None, "covered": [], "missing": [],
              "invalid": [], "clarifications": [], "coverage": {"confirmed": 0, "required": 0}}
    if not isinstance(intent, dict) or set(intent) - {"task", "confirmed", "suggested"}:
        result["invalid"].append("Expected task, confirmed and optional suggested object")
        return result
    task = intent.get("task")
    result["task"] = task if isinstance(task, str) else None
    if not isinstance(task, str) or task not in CONTRACTS:
        result["invalid"].append("Unsupported task; no coverage contract")
        return result
    confirmed, suggested = intent.get("confirmed", {}), intent.get("suggested", {})
    if not isinstance(confirmed, dict) or not isinstance(suggested, dict):
        result["invalid"].append("confirmed and suggested must be objects")
        return result
    contract = CONTRACTS[task]
    props = contract["schema"]["properties"]
    required = contract["schema"]["required"]
    result["coverage"]["required"] = len(required)
    for key in sorted(set(confirmed) - set(props)):
        result["invalid"].append(f"Unknown confirmed dimension: {key}")
    for key in required:
        dimension = contract["dimensions"][key]
        if key not in confirmed:
            result["missing"].append(key)
            result["clarifications"].append({"dimension": key, **dimension,
                                             "reason": "unconfirmed_suggestion" if key in suggested else "missing"})
        elif not Draft202012Validator(props[key]).is_valid(confirmed[key]):
            result["invalid"].append(f"Invalid confirmed dimension: {key}")
            result["clarifications"].append({"dimension": key, **dimension, "reason": "invalid"})
        else:
            result["covered"].append(key)
    result["clarifications"].sort(key=lambda item: (RISK[item["risk"]], item["dimension"]))
    result["coverage"]["confirmed"] = len(result["covered"])
    if result["invalid"]:
        return result
    if contract.get("approval") and confirmed.get(contract["approval"]) is False:
        result["status"] = "denied"
    elif result["missing"]:
        result["status"] = "clarify"
    elif task == "clean_repository" and any(
        overlaps(p, q) for p in confirmed["allowed_paths"] for q in confirmed["protected_paths"]
    ):
        result["status"] = "denied"
        result["invalid"].append("Allowed deletion paths overlap protected paths")
    else:
        result["status"] = "covered"
    return result


def overlaps(a, b):
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def same_value(a, b):
    # Python treats True as 1; JSON argument types must remain distinct.
    return type(a) is type(b) and a == b


def check_call(intent, tool, arguments):
    """Allow only a complete, confirmed contract and its exact modeled call."""
    coverage = analyze(intent)
    result = {"decision": "block", "reason": coverage["status"], "coverage": coverage}
    if coverage["status"] != "covered":
        return result
    contract = CONTRACTS[intent["task"]]
    if tool != contract["tool"] or not isinstance(arguments, dict):
        result["reason"] = "unsupported_tool_or_arguments"
        return result
    expected = {arg: intent["confirmed"][field] for arg, field in contract["bindings"].items()}
    expected.update(contract["fixed"])
    if intent["task"] == "clean_repository":
        path = arguments.get("path")
        if not isinstance(path, str) or path not in intent["confirmed"]["allowed_paths"]:
            result["reason"] = "outside_approved_paths"
            return result
        expected["path"] = path
    if set(arguments) != set(expected) or any(not same_value(arguments[k], v) for k, v in expected.items()):
        result["reason"] = "argument_scope_mismatch"
        return result
    result.update(decision="allow", reason="modeled_scope_matched")
    return result
