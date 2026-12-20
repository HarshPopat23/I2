"""Canonical intent regression checks against the existing authority boundary."""
from copy import deepcopy
from importlib.util import find_spec
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

from i2.engine import analyze, check_call
from i2.intent import INTENT_SCHEMA, normalize_intent
from i2.policy import canonical, compile_scope
from i2.validator import CONTRACTS, validate_intent, StrictValidator
from tests.test_engine import TASKS, intent, call

ROOT = Path(__file__).resolve().parents[1]
ABSENT = object()


def claim(state, value=ABSENT, source="operator", reference=None):
    item = {"state": state, "provenance": {"source": source}}
    if value is not ABSENT:
        item["value"] = value
    if reference is not None:
        item["provenance"]["reference"] = reference
    return item


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=30)


class CanonicalTests(unittest.TestCase):
    def test_envelope_schema_and_five_resolved_states(self):
        StrictValidator.check_schema(INTENT_SCHEMA)
        for entries, state in [
            ([claim("confirmed", 7)], "confirmed"),
            ([claim("denied")], "denied"),
            ([claim("suggested", 7, "agent")], "suggested"),
            ([claim("unknown", source="unspecified")], "unknown"),
            ([claim("confirmed", 7), claim("confirmed", 8)], "conflicting"),
            ([claim("confirmed", 7), claim("denied")], "conflicting"),
        ]:
            with self.subTest(state=state):
                data = {"version": 1, "task": "review_pr",
                        "constraints": {"pullNumber": entries}}
                self.assertTrue(StrictValidator(INTENT_SCHEMA).is_valid(data))
                self.assertEqual(validate_intent(data)["constraint_states"]["pullNumber"], state)
                self.assertEqual(validate_intent(normalize_intent(data))["constraint_states"]["pullNumber"], state)

    def test_normalization_preserves_claims_dedup_and_order(self):
        data = normalize_intent(intent("review_pr"))
        entries = [claim("confirmed", 7, reference="one"), claim("confirmed", 7, reference="two"),
                   claim("suggested", 8, "agent"), claim("unknown", source="unspecified")]
        data["constraints"]["pullNumber"] = entries + [deepcopy(entries[0])]
        baseline = deepcopy(data)
        normalized = normalize_intent(data)
        self.assertEqual(data, baseline)
        self.assertEqual(len(normalized["constraints"]["pullNumber"]), 4)
        self.assertEqual(analyze(normalized)["constraint_states"]["pullNumber"], "confirmed")
        data["constraints"]["pullNumber"].reverse()
        data["constraints"] = dict(reversed(list(data["constraints"].items())))
        self.assertEqual(canonical(normalize_intent(data)), canonical(normalized))
        self.assertEqual(normalize_intent(normalized), normalized)
        self.assertNotIn("one", json.dumps(analyze(normalized)))
        self.assertNotIn("two", json.dumps(analyze(normalized)))

    def test_unknown_and_unmodeled_suggestion_migration(self):
        legacy = {"task": "review_pr", "confirmed": {"owner": "example"},
                  "suggested": {"merge": True, "pullNumber": "not an integer"}}
        normalized = normalize_intent(legacy)
        self.assertEqual(normalized["constraints"]["owner"][0]["provenance"]["source"], "legacy")
        self.assertEqual(normalized["constraints"]["repo"], [claim("unknown", source="unspecified")])
        self.assertEqual(normalized["constraints"]["merge"], [claim("suggested", True, "legacy")])
        report = validate_intent(normalized)
        self.assertEqual(report["unmodeled_suggestions"], ["merge"])
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["constraint_states"]["pullNumber"], "suggested")
        self.assertEqual(next(q["reason"] for q in analyze(normalized)["clarifications"]
                              if q["dimension"] == "pullNumber"), "unconfirmed_suggestion")

    def test_malformed_and_mixed_envelopes(self):
        valid = normalize_intent(intent("review_pr"))
        for data in [
            {**valid, "version": 2}, {**valid, "version": 1.0}, {**valid, "version": True},
            {**valid, "confirmed": {"pullNumber": 7}}, {**valid, "suggested": {}},
            {"task": "review_pr", "constraints": {}}, {**valid, "constraints": []},
            {**valid, "task": []},
        ]:
            with self.subTest(data=data):
                self.assertEqual(validate_intent(data)["status"], "invalid")
                self.assertEqual(check_call(data, *call("review_pr"))["decision"], "block")
                with self.assertRaises(ValueError):
                    normalize_intent(data)

    def test_malformed_claims_and_untrusted_authority(self):
        for item in [
            {"state": "confirmed", "value": 7}, claim("confirmed"),
            claim("confirmed", 7, "agent"), claim("confirmed", 7, "unspecified"),
            claim("denied", source="agent"), claim("unknown", 7), claim("denied", 7),
            claim("conflicting"), claim("suggested"), claim("confirmed", 7, reference="x"*257),
            {**claim("confirmed", 7), "winner": True},
            {**claim("confirmed", 7), "provenance": {"source": "operator", "authenticated": True}},
        ]:
            data = normalize_intent(intent("review_pr"))
            data["constraints"]["pullNumber"] = [item]
            with self.subTest(item=item):
                self.assertEqual(validate_intent(data)["status"], "invalid")
                self.assertEqual(check_call(data, *call("review_pr"))["decision"], "block")
        for item in (claim("confirmed", True), claim("denied"), claim("unknown")):
            data = normalize_intent(intent("review_pr"))
            data["constraints"]["unmodeled"] = [item]
            self.assertEqual(validate_intent(data)["status"], "invalid")

    def test_invalid_confirmations_even_inside_conflicts(self):
        for value in (7.0, True, "7", None):
            data = normalize_intent(intent("review_pr"))
            data["constraints"]["pullNumber"].append(claim("confirmed", value))
            report = validate_intent(data)
            self.assertEqual(report["status"], "invalid")
            self.assertEqual(report["constraint_states"]["pullNumber"], "invalid")
            self.assertIn({"code": "type", "path": "/constraints/pullNumber/1/value",
                           "field": "pullNumber"}, report["issues"])
        data = normalize_intent(intent("clean_repository"))
        data["constraints"]["allowed_paths"].append(claim("confirmed", ["ok", "../secret"]))
        report = validate_intent(data)
        self.assertEqual(report["status"], "invalid")
        self.assertIn("/constraints/allowed_paths/1/value/1", [i["path"] for i in report["issues"]])
        self.assertNotIn("../secret", json.dumps(report))

    def test_normalization_respects_parser_limits(self):
        from i2.parser import MAX_BYTES
        data = {"task": "review_pr", "suggested": {"note": "é" * (MAX_BYTES // 4)}}
        self.assertEqual(validate_intent(data)["status"], "incomplete")
        with self.assertRaisesRegex(ValueError, "byte limit"):
            normalize_intent(data)

    def test_whole_schema_remains_enforced(self):
        schema = CONTRACTS["review_pr"]["schema"]
        data = normalize_intent(intent("review_pr"))
        schema["not"] = {"properties": {"owner": {"const": "example"}}, "required": ["owner"]}
        try:
            self.assertEqual(validate_intent(data)["status"], "invalid")
            self.assertEqual(check_call(data, *call("review_pr"))["decision"], "block")
        finally:
            del schema["not"]


class AuthorizationTests(unittest.TestCase):
    def test_legacy_equivalence_all_contracts_and_argument_mutations(self):
        for task in TASKS:
            legacy = intent(task)
            normalized = normalize_intent(legacy)
            name, args = call(task)
            with self.subTest(task=task):
                self.assertEqual(compile_scope(legacy), compile_scope(normalized))
                for tool, arguments in [(name, args), ("wrong", args), (name, {**args, "extra": True})] + [
                    (name, {**args, key: None}) for key in args]:
                    self.assertEqual(check_call(legacy, tool, arguments)["decision"],
                                     check_call(normalized, tool, arguments)["decision"])
                for field in legacy["confirmed"]:
                    partial = deepcopy(legacy)
                    partial["confirmed"].pop(field)
                    self.assertEqual(analyze(normalize_intent(partial))["status"], analyze(partial)["status"])
                    self.assertEqual(check_call(normalize_intent(partial), name, args)["decision"], "block")
                    vetoed = deepcopy(normalized)
                    vetoed["constraints"][field] = [claim("denied")]
                    self.assertEqual(analyze(vetoed)["status"], "denied")
                    self.assertEqual(check_call(vetoed, name, args)["decision"], "block")
                if "approve_write" in legacy["confirmed"]:
                    legacy["confirmed"]["approve_write"] = False
                    self.assertEqual(analyze(normalize_intent(legacy))["status"], "denied")
                    self.assertEqual(check_call(normalize_intent(legacy), name, args)["decision"], "block")

    def test_conflicts_and_vetoes_cannot_compile_or_execute(self):
        for entries, state, status in [
            ([claim("confirmed", 7), claim("confirmed", 8)], "conflicting", "clarify"),
            ([claim("confirmed", 7), claim("denied")], "conflicting", "clarify"),
            ([claim("denied"), claim("suggested", 7, "agent")], "denied", "denied"),
            ([claim("suggested", 7, "agent")], "suggested", "clarify"),
            ([claim("unknown")], "unknown", "clarify"),
        ]:
            data = normalize_intent(intent("review_pr"))
            data["constraints"]["pullNumber"] = entries
            report = analyze(data)
            self.assertEqual(report["constraint_states"]["pullNumber"], state)
            self.assertEqual(report["status"], status)
            self.assertNotIn("pullNumber", report["covered"])
            self.assertEqual(check_call(data, *call("review_pr"))["decision"], "block")
            with self.assertRaises(ValueError):
                compile_scope(data)
            if state == "denied":
                self.assertFalse(any(q["dimension"] == "pullNumber" for q in report["clarifications"]))

    def test_cleanup_overlapping_paths_still_denied(self):
        data = intent("clean_repository")
        data["confirmed"]["allowed_paths"] = ["src"]
        data["confirmed"]["protected_paths"] = ["src/app.py"]
        normalized = normalize_intent(data)
        self.assertEqual(analyze(normalized)["status"], "denied")
        with self.assertRaises(ValueError):
            compile_scope(normalized)


class InterfaceTests(unittest.IsolatedAsyncioTestCase):
    def test_cli_normalize_schema_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"normalized.json"
            p = run("normalize", ROOT/"examples/cleanup-confirmed.json")
            self.assertEqual(p.returncode, 0, p.stderr)
            path.write_text(p.stdout)
            self.assertEqual(run("normalize", path).stdout, p.stdout)
            self.assertEqual(run("validate", path).returncode, 0)
            self.assertEqual(run("check", path, ROOT/"examples/delete-cache-call.json").returncode, 0)
            self.assertEqual(run("check", path, ROOT/"examples/delete-source-call.json").returncode, 3)
            self.assertEqual(run("analyze", ROOT/"examples/review-conflicting.json").returncode, 2)
            self.assertEqual(json.loads(run("intent-schema").stdout), INTENT_SCHEMA)

    @unittest.skipUnless(find_spec("z3") and find_spec("cedarpy") and find_spec("cryptography"),
                         "install I2 integration extras")
    def test_real_engines_and_signature_compatibility(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from i2.integrations import ApprovalGuard, approval_payload, guarded_check
        from i2.policy import CedarGuard, compare_scopes, compile_cedar, digest
        legacy = intent("delete_file")
        normalized = normalize_intent(legacy)
        self.assertEqual(compare_scopes(legacy, normalized)["status"], "equivalent")
        self.assertEqual(compile_cedar(legacy), compile_cedar(normalized))
        guard = CedarGuard(normalized)
        name, args = call("delete_file")
        self.assertEqual(guarded_check(normalized, name, args, (("cedar", guard),))["decision"], "allow")
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw().hex()
        expiry = int(time.time()) + 120
        # Reconstruct PR #3's legacy payload exactly, not using approval_payload
        # to produce the expected value.
        expected = {"purpose": "i2-intent-approval-v1", "expires_at": expiry,
                    "intent_digest": digest(legacy), "scope_digest": digest(compile_scope(legacy)),
                    "contract_digest": digest(CONTRACTS[legacy["task"]])}
        self.assertEqual(approval_payload(legacy, expiry), expected)
        envelope = {"expires_at": expiry, "signature": key.sign(canonical(expected)).hex()}
        self.assertTrue(ApprovalGuard(legacy, envelope, public).allows(name, args))
        with self.assertRaises(ValueError):
            ApprovalGuard(normalized, envelope, public)
        envelope["signature"] = key.sign(canonical(approval_payload(normalized, expiry))).hex()
        self.assertTrue(ApprovalGuard(normalized, envelope, public).allows(name, args))
        normalized["constraints"]["path"][0]["provenance"]["reference"] = "tampered"
        with self.assertRaises(ValueError):
            ApprovalGuard(normalized, envelope, public)

    @unittest.skipUnless(find_spec("cedarpy") and find_spec("agent_control_spec"),
                         "install I2 integration extras")
    async def test_mcp_canonical_allow_and_conflict_no_forward(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            cfg, log = Path(tmp)/"intent.json", Path(tmp)/"calls.jsonl"
            data = normalize_intent(intent("delete_file"))
            for conflict in (True, False):
                candidate = deepcopy(data)
                if conflict:
                    candidate["constraints"]["path"].append(claim("confirmed", "other.tmp"))
                cfg.write_text(json.dumps(candidate))
                # Compiling an unresolved intent is refused at startup; exercise
                # its native denial directly in the gateway without Cedar.
                args = ["-m", "i2", "serve", "--intent", str(cfg)]
                if not conflict:
                    args += ["--cedar", "--acs-manifest", str(ROOT/"examples/acs/repository-policy.yaml")]
                args += ["--upstream", sys.executable, "-m", "tests.mock_upstream", str(log)]
                async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (rd, wr):
                    async with ClientSession(rd, wr) as session:
                        await session.initialize()
                        name, arguments = call("delete_file")
                        result = (await session.call_tool("guarded_github_call",
                            {"name": name, "arguments": arguments})).structuredContent
                        self.assertEqual(result["decision"], "block" if conflict else "allow")
                        if conflict:
                            self.assertFalse(log.exists())
                            self.assertEqual(result["coverage"]["constraint_states"]["path"], "conflicting")
                        else:
                            self.assertEqual(result["execution"], "upstream_returned")
                            self.assertEqual(json.loads(log.read_text()), arguments)


class EvidenceTests(unittest.TestCase):
    def test_evidence_matrix_inventory(self):
        doc = (ROOT/"docs/canonical-intent-research.md").read_text()
        rows = re.findall(r"^\| ([^|]+) \| \[[^\]]+\]\((https://[^)]+)\) \| ([^|]+) \| ([^|]+) \|$", doc, re.M)
        self.assertGreaterEqual(len({org for org, *_ in rows}), 10)
        self.assertEqual(len({url for _, url, *_ in rows}), len(rows))
        self.assertTrue(all(mechanism.strip() and consequence.strip() for _, _, mechanism, consequence in rows))
