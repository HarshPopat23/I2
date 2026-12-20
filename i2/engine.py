"""Deterministic coverage and exact argument comparison (no intent inference)."""
from .parser import ParseError, check_json_value, parse_json as strict_json
from .validator import CONTRACTS, load_contracts, validate_intent
from .intent import is_versioned, project_intent

RISK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def analyze(intent):
    """Return coverage of modeled dimensions; proposed values never count."""
    result = {"status": "invalid", "task": None, "covered": [], "missing": [],
              "invalid": [], "clarifications": [], "coverage": {"confirmed": 0, "required": 0}}
    validation = validate_intent(intent)
    task = validation["task"]
    result["task"] = task
    result["validation"] = validation
    result["covered"] = validation["valid_fields"]
    result["missing"] = validation["missing"]
    result["coverage"]["required"] = len(validation["required"])
    for issue in validation["issues"]:
        result["invalid"].append(f'{issue["code"]}: {issue["path"] or "/"}')
    if task is None or not validation["required"]:
        return result
    states = validation.get("constraint_states", {})
    is_versioned_intent = is_versioned(intent)
    if is_versioned_intent:
        result["constraint_states"] = states
        intent = project_intent(intent) if not result["invalid"] else {"task": task}
    confirmed, suggested = intent.get("confirmed", {}), intent.get("suggested", {})
    contract = CONTRACTS[task]
    invalid_fields = {issue.get("field") for issue in validation["issues"]}
    for key in validation["required"]:
        dimension = contract["dimensions"][key]
        if states.get(key) == "denied":
            continue  # An explicit veto is not an invitation to override it.
        if key in invalid_fields and is_versioned_intent:
            result["clarifications"].append({"dimension": key, **dimension, "reason": "invalid"})
        elif key in validation["missing"]:
            result["clarifications"].append({"dimension": key, **dimension,
                "reason": ("conflicting" if states.get(key) == "conflicting" else
                           "unconfirmed_suggestion" if states.get(key) == "suggested" or key in suggested
                           else "missing")})
        elif key in invalid_fields:
            result["clarifications"].append({"dimension": key, **dimension, "reason": "invalid"})
    result["clarifications"].sort(key=lambda item: (RISK[item["risk"]], item["dimension"]))
    result["coverage"]["confirmed"] = len(result["covered"])
    if result["invalid"]:
        return result
    if "denied" in states.values() or (contract.get("approval") and confirmed.get(contract["approval"]) is False):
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
    intent = project_intent(intent)
    contract = CONTRACTS[intent["task"]]
    if type(tool) is not str or tool != contract["tool"] or type(arguments) is not dict:
        result["reason"] = "unsupported_tool_or_arguments"
        return result
    try:
        check_json_value(arguments)
    except ParseError:
        result["reason"] = "invalid_json_arguments"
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
