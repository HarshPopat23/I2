"""Optional, restrictive checks; integrations can never override native denial."""
from copy import deepcopy
import time
from uuid import uuid4

from .engine import CONTRACTS, check_call
from .effects import analyze_effects
from .conditional import analyze_conditional
from .parser import read_json
from .policy import canonical, compile_scope, digest, CedarGuard


class AcsGuard:
    def __init__(self, manifest):
        try:
            from agent_control_spec import ActivatedPolicy
            from agent_hooks import AgentContextBuilder, Decision
        except ImportError:
            raise ValueError("ACS unavailable; install i2-intent-coverage[acs]") from None
        try:
            self.policy = ActivatedPolicy.activate(str(manifest))
            if not self.policy.governs("pre_tool_call"):
                raise ValueError("Missing pre_tool_call")
        except Exception:
            raise ValueError("ACS policy activation failed or lacks pre_tool_call") from None
        self.builder = AgentContextBuilder(agent_id="i2-gateway", framework="i2",
                                           session_id=uuid4().hex)
        self.allow = Decision.ALLOW

    def allows(self, tool, arguments):
        context = self.builder.pre_tool_call(call_id=uuid4().hex, name=tool, args=deepcopy(arguments))
        verdict = self.policy.evaluate("pre_tool_call", context)
        # Transforms and liftable denies need a separate approval protocol: block here.
        return verdict.decision is self.allow and not verdict.warnings


def approval_payload(intent, expires_at):
    """Versioned signed payload; stable within I2's canonical JSON profile."""
    if type(expires_at) is not int or not 0 < expires_at < 2**63:
        raise ValueError("Approval expiry must be a positive Unix timestamp")
    return {"purpose": "i2-intent-approval-v1", "expires_at": expires_at,
            "intent_digest": digest(intent), "scope_digest": digest(compile_scope(intent)),
            "contract_digest": digest(CONTRACTS[intent["task"]])}


class ApprovalGuard:
    def __init__(self, intent, envelope, public_key):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.exceptions import InvalidSignature
        except ImportError:
            raise ValueError("Signing unavailable; install i2-intent-coverage[approval]") from None
        try:
            if type(envelope) is not dict or set(envelope) != {"expires_at", "signature"}:
                raise ValueError()
            if type(public_key) is not str or len(public_key) != 64:
                raise ValueError()
            signature = envelope["signature"]
            if type(signature) is not str or len(signature) != 128:
                raise ValueError()
            payload = approval_payload(intent, envelope["expires_at"])
            key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
            key.verify(bytes.fromhex(signature), canonical(payload))
        except (ValueError, TypeError, InvalidSignature):
            raise ValueError("Invalid approval signature or payload") from None
        self.call_digests = frozenset(digest(call) for call in compile_scope(intent))
        self.expires_at = payload["expires_at"]
        if not self.current():
            raise ValueError("Approval expired")

    def current(self):
        return time.time() < self.expires_at

    def allows(self, tool, arguments):
        return self.current() and digest({"name": tool, "arguments": arguments}) in self.call_digests


def build_guards(intent, *, cedar=False, acs_manifest=None, approval=None, approval_key=None):
    guards = []
    if bool(approval) != bool(approval_key):
        raise ValueError("Both --approval and --approval-key are required")
    if approval:
        guards.append(("approval", ApprovalGuard(intent, read_json(approval), read_json(approval_key))))
    if cedar:
        guards.append(("cedar", CedarGuard(intent)))
    if acs_manifest:
        guards.append(("acs", AcsGuard(acs_manifest)))
    return tuple(guards)


def guarded_check(intent, tool, arguments, guards=(), *, conditional_context=None):
    result = check_call(intent, tool, arguments)
    result["effects"] = analyze_effects(tool, arguments)
    if conditional_context is not None:
        result["conditional_coverage"] = analyze_conditional(tool, arguments, conditional_context)
    if result["decision"] != "allow":
        return result
    if conditional_context is not None and result["conditional_coverage"]["status"] != "covered":
        return {**result, "decision": "block", "reason": "conditional_coverage_" + result["conditional_coverage"]["status"]}
    for name, guard in guards:
        try:
            allowed = guard.allows(tool, arguments)
        except Exception:
            return {**result, "decision": "block", "reason": f"{name}_error"}
        if allowed is not True:
            return {**result, "decision": "block", "reason": f"{name}_denied"}
    return result
