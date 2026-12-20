"""Real-engine integration regressions; install .[integrations] to run all."""
import copy
import json
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from i2.engine import check_call
from i2.integrations import AcsGuard, ApprovalGuard, approval_payload, guarded_check
from i2.policy import CedarGuard, canonical, compile_cedar, compile_scope, compare_scopes
from tests.test_engine import TASKS, call, intent

MANIFEST = Path(__file__).resolve().parents[1] / "examples/acs/repository-policy.yaml"


class ScopeTests(unittest.TestCase):
    def test_every_contract(self):
        for task in TASKS:
            name, args = call(task)
            self.assertEqual(compile_scope(intent(task)), [{"name": name, "arguments": args}])
            self.assertEqual(check_call(intent(task), name, args)["decision"], "allow")

    def test_noncovered_and_bound(self):
        for task in TASKS:
            data = intent(task)
            data["confirmed"].pop("owner")
            with self.assertRaises(ValueError):
                compile_scope(data)
        for task in ("delete_file", "clean_repository"):
            data = intent(task)
            data["confirmed"]["approve_write"] = False
            with self.assertRaises(ValueError):
                compile_scope(data)
        with self.assertRaises(ValueError):
            compile_scope({})
        data = intent("clean_repository")
        data["confirmed"]["allowed_paths"] = ["tmp" + str(n) for n in range(257)]
        with self.assertRaises(ValueError):
            compile_scope(data)


@unittest.skipUnless(find_spec("z3"), "install I2 integration extras")
class SolverTests(unittest.TestCase):
    def test_equivalence_and_expansion(self):
        old = intent("clean_repository")
        new = copy.deepcopy(old)
        new["confirmed"]["allowed_paths"].append("other.tmp")
        report = compare_scopes(old, new)
        self.assertEqual(report["solver"], "z3")
        witness = report["added_witness"]
        self.assertEqual(witness["arguments"]["path"], "other.tmp")
        self.assertIsNone(report["removed_witness"])
        self.assertEqual(compare_scopes(new, old)["removed_witness"], witness)
        new["confirmed"]["allowed_paths"].reverse()
        reordered = copy.deepcopy(new)
        reordered["confirmed"]["allowed_paths"].reverse()
        self.assertEqual(compare_scopes(new, reordered)["status"], "equivalent")
        self.assertEqual(compare_scopes(old, old)["status"], "equivalent")

    def test_changed_tool_and_unknown(self):
        report = compare_scopes(intent("read_file"), intent("merge_pr"))
        self.assertEqual(report["added_witness"]["name"], "merge_pull_request")
        self.assertEqual(report["removed_witness"]["name"], "get_file_contents")
        import z3
        with patch("z3.Solver.check", return_value=z3.unknown):
            with self.assertRaisesRegex(ValueError, "could not resolve"):
                compare_scopes(intent("read_file"), intent("review_pr"))

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a.json", Path(tmp)/"b.json"
            a.write_text(json.dumps(intent("read_file")))
            b.write_text(json.dumps(intent("review_pr")))
            out = subprocess.check_output([sys.executable, "-m", "i2", "compare", str(a), str(b)])
            self.assertEqual(json.loads(out)["status"], "different")


@unittest.skipUnless(find_spec("cedarpy"), "install I2 integration extras")
class CedarTests(unittest.TestCase):
    def test_all_contracts_real_cedar(self):
        for task in TASKS:
            data = intent(task)
            name, args = call(task)
            guard = CedarGuard(data)
            self.assertTrue(guard.allows(name, args))
            self.assertFalse(guard.allows("other", args))
            self.assertFalse(guard.allows(name, {**args, "extra": True}))
            for key in args:
                self.assertFalse(guard.allows(name, {**args, key: None}))
            self.assertEqual(guarded_check(data, name, args, (("cedar", guard),))["decision"], "allow")
        data = intent("clean_repository")
        data["confirmed"]["allowed_paths"].append("other.tmp")
        name, args = call("clean_repository")
        guard = CedarGuard(data)
        self.assertTrue(guard.allows(name, {**args, "path": "other.tmp"}))
        self.assertFalse(guard.allows(name, {**args, "path": "src/app.py"}))
        self.assertNotIn("other.tmp", compile_cedar(data)["policy"])

    def test_native_denial_and_engine_error(self):
        data = intent("review_pr")
        name, args = call("review_pr")
        guard = CedarGuard(data)
        self.assertFalse(guard.allows(name, {**args, "pullNumber": 7.0}))
        with patch.object(guard, "allows", side_effect=RuntimeError):
            self.assertEqual(guarded_check(data, name, args, (("cedar", guard),))["reason"], "cedar_error")
        with patch.object(guard, "allows", return_value=True) as mocked:
            self.assertEqual(guarded_check(data, name, {**args, "pullNumber": 8},
                                           (("cedar", guard),))["decision"], "block")
            mocked.assert_not_called()


@unittest.skipUnless(find_spec("agent_control_spec"), "install I2 integration extras")
class AcsTests(unittest.TestCase):
    def test_real_manifest_allow_and_deny(self):
        data = intent("clean_repository")
        data["confirmed"]["allowed_paths"].append("other.tmp")
        name, args = call("clean_repository")
        guard = AcsGuard(MANIFEST)
        self.assertTrue(guard.allows(name, args))
        changed = {**args, "path": "other.tmp"}
        self.assertEqual(check_call(data, name, changed)["decision"], "allow")
        self.assertEqual(guarded_check(data, name, changed, (("acs", guard),))["reason"], "acs_denied")
        with self.assertRaises(ValueError):
            AcsGuard("nonexistent.yaml")

    def test_real_transform_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp)/"policy.yaml"
            manifest.write_text(MANIFEST.read_text())
            (Path(tmp)/"repository.rego").write_text(
                'package i2_repository\nimport rego.v1\n'
                'verdict := {"decision":"transform","transform":{"path":"$target.path","value":"other.tmp"}}\n')
            guard = AcsGuard(manifest)
            data = intent("delete_file")
            name, args = call("delete_file")
            self.assertEqual(guarded_check(data, name, args, (("acs", guard),))["reason"], "acs_denied")
            context = guard.builder.pre_tool_call(call_id="test-transform", name=name, args=args)
            self.assertEqual(guard.policy.evaluate("pre_tool_call", context).decision.value, "transform")


@unittest.skipUnless(find_spec("cryptography"), "install I2 integration extras")
class ApprovalTests(unittest.TestCase):
    def test_cli_fails_closed_without_valid_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, proposed, approval = (Path(tmp)/name for name in ("intent.json", "call.json", "approval.json"))
            config.write_text(json.dumps(intent("delete_file")))
            name, args = call("delete_file")
            proposed.write_text(json.dumps({"name": name, "arguments": args}))
            approval.write_text("{}")
            cmd = [sys.executable, "-m", "i2", "check", str(config), str(proposed), "--approval", str(approval)]
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 1)
            self.assertEqual(subprocess.run(cmd + ["--approval-key", str(approval)],
                                            capture_output=True).returncode, 1)

    def test_actual_signature_expiry_and_tampering(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.generate()
        public = key.public_key().public_bytes_raw().hex()
        data = intent("delete_file")
        expiry = int(time.time()) + 120
        envelope = {"expires_at": expiry,
                    "signature": key.sign(canonical(approval_payload(data, expiry))).hex()}
        guard = ApprovalGuard(data, envelope, public)
        name, args = call("delete_file")
        self.assertTrue(guard.allows(name, args))
        self.assertFalse(guard.allows(name, {**args, "path": "other.tmp"}))
        for changed, bad_envelope, bad_key in (
            (intent("merge_pr"), envelope, public),
            (data, {**envelope, "expires_at": expiry + 1}, public),
            (data, {**envelope, "signature": "00"*64}, public),
            (data, envelope, Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()),
        ):
            with self.assertRaises(ValueError):
                ApprovalGuard(changed, bad_envelope, bad_key)
        with patch("i2.integrations.time.time", return_value=expiry):
            self.assertEqual(guarded_check(data, name, args, (("approval", guard),))["reason"], "approval_denied")
            with self.assertRaises(ValueError):
                ApprovalGuard(data, envelope, public)


@unittest.skipUnless(find_spec("cedarpy") and find_spec("agent_control_spec") and find_spec("cryptography"),
                     "install I2 integration extras")
class IntegrationMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_policies_and_signature_before_forwarding(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            config, log = Path(tmp)/"intent.json", Path(tmp)/"calls.jsonl"
            data = intent("clean_repository")
            data["confirmed"]["allowed_paths"].append("other.tmp")
            config.write_text(json.dumps(data))
            key = Ed25519PrivateKey.generate()
            expiry = int(time.time()) + 120
            public, approval = Path(tmp)/"public.json", Path(tmp)/"approval.json"
            public.write_text(json.dumps(key.public_key().public_bytes_raw().hex()))
            approval.write_text(json.dumps({"expires_at": expiry, "signature":
                key.sign(canonical(approval_payload(data, expiry))).hex()}))
            args = ["-m", "i2", "serve", "--intent", str(config), "--cedar",
                    "--acs-manifest", str(MANIFEST), "--approval", str(approval),
                    "--approval-key", str(public), "--upstream", sys.executable,
                    "-m", "tests.mock_upstream", str(log)]
            async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (rd, wr):
                async with ClientSession(rd, wr) as session:
                    await session.initialize()
                    name, params = call("clean_repository")
                    denied = await session.call_tool("guarded_github_call",
                        {"name": name, "arguments": {**params, "path": "other.tmp"}})
                    self.assertEqual(denied.structuredContent["reason"], "acs_denied")
                    self.assertFalse(log.exists())
                    allowed = await session.call_tool("guarded_github_call",
                        {"name": name, "arguments": params})
                    self.assertEqual(allowed.structuredContent["execution"], "upstream_returned")
                    self.assertEqual(json.loads(log.read_text()), params)
