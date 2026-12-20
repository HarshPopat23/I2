"""Compile and compare bounded, explicitly confirmed request scopes."""
import hashlib
import json

from .engine import CONTRACTS, analyze, check_call
from .intent import project_intent
from .parser import check_json_value

MAX_CALLS = 256
MAX_SCOPE_BYTES = 8 * 1024 * 1024


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def compile_scope(intent):
    """Enumerate exactly the current contracts' supported calls, not GitHub effects."""
    if analyze(intent)["status"] != "covered":
        raise ValueError("Only completely covered intent can be compiled")
    contract = CONTRACTS[intent["task"]]
    confirmed = project_intent(intent)["confirmed"]
    args = {arg: confirmed[field] for arg, field in contract["bindings"].items()}
    args.update(contract["fixed"])
    paths = confirmed["allowed_paths"] if intent["task"] == "clean_repository" else [None]
    if len(paths) > MAX_CALLS:
        raise ValueError("Compiled scope exceeds call limit")
    calls = []
    total = 0
    for path in paths:
        arguments = dict(args) if path is None else {**args, "path": path}
        call = {"name": contract["tool"], "arguments": arguments}
        total += len(canonical(call))
        if total > MAX_SCOPE_BYTES:
            raise ValueError("Compiled scope exceeds size limit")
        if check_call(intent, call["name"], arguments)["decision"] != "allow":
            raise ValueError("Generated scope is inconsistent with native authorization")
        calls.append(call)
    return sorted(calls, key=canonical)


def compare_scopes(before, after):
    """Ask Z3 for a concrete request in either finite scope difference."""
    try:
        import z3
    except ImportError:
        raise ValueError("Z3 unavailable; install i2-intent-coverage[solver]") from None
    old, new = compile_scope(before), compile_scope(after)
    candidates = {canonical(call): call for call in old + new}
    keys = sorted(candidates)
    indexes = {key: i for i, key in enumerate(keys)}
    candidate = z3.Int("candidate")
    def membership(calls):
        return z3.Or(*[candidate == indexes[canonical(call)] for call in calls])
    old_members, new_members = membership(old), membership(new)
    def witness(left, right):
        solver = z3.Solver()
        solver.set(timeout=5000)
        solver.add(candidate >= 0, candidate < len(keys), left, z3.Not(right))
        status = solver.check()
        if status == z3.unsat:
            return None
        if status != z3.sat:
            raise ValueError("Z3 could not resolve scope comparison")
        return candidates[keys[solver.model().eval(candidate).as_long()]]
    added = witness(new_members, old_members)
    removed = witness(old_members, new_members)
    for call, allowed, denied in [(added, after, before), (removed, before, after)]:
        if call is not None and (
            check_call(allowed, call["name"], call["arguments"])["decision"] != "allow"
            or check_call(denied, call["name"], call["arguments"])["decision"] != "block"
        ):
            raise ValueError("Solver witness disagrees with native authorization")
    return {"status": "different" if added or removed else "equivalent",
            "added_witness": added, "removed_witness": removed,
            "domain": "finite_modeled_requests", "solver": "z3"}


def compile_cedar(intent):
    calls = compile_scope(intent)
    # Only trusted hashes are interpolated; never put user strings into policy syntax.
    values = ", ".join(f'"{digest(call)}"' for call in calls)
    policy = ('permit(principal == I2Principal::"operator", '
              'action == Action::"call", resource == I2Scope::"approved") '
              'when { [' + values + '].contains(context.call_digest) };')
    return {"policy": policy, "calls": calls, "scope_digest": digest(calls)}


class CedarGuard:
    def __init__(self, intent):
        try:
            from cedarpy import is_authorized
        except ImportError:
            raise ValueError("Cedar unavailable; install i2-intent-coverage[cedar]") from None
        self._authorize = is_authorized
        compiled = compile_cedar(intent)
        self.policy = compiled["policy"]
        # Parse and evaluate a real allowed request before accepting configuration.
        try:
            allowed = self.allows(compiled["calls"][0]["name"], compiled["calls"][0]["arguments"])
        except Exception:
            raise ValueError("Cedar policy evaluation failed") from None
        if not allowed:
            raise ValueError("Compiled Cedar policy did not authorize its own scope")

    def allows(self, tool, arguments):
        check_json_value(arguments)
        request = {"principal": 'I2Principal::"operator"', "action": 'Action::"call"',
                   "resource": 'I2Scope::"approved"',
                   "context": {"call_digest": digest({"name": tool, "arguments": arguments})}}
        result = self._authorize(request, self.policy, [])
        return result.allowed and not result.diagnostics.errors
