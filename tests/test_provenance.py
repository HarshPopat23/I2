"""Real signature, durable ledger and local stdio tests; no GitHub credentials."""
from copy import deepcopy
from concurrent.futures import ProcessPoolExecutor
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from i2.conditional import context_template
from i2.policy import canonical
from i2.provenance import (ProvenanceGuard, audit_record, initialize_store,
                           prepare_payload)
from tests.test_conditional import complete_context
from tests.test_engine import TASKS, call, intent


def reserve_worker(intent_doc, envelope, context, options, proposed):
    return ProvenanceGuard(intent_doc, envelope, context, **options).reserve(*proposed)


def cli(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=30)


class Fixture:
    def setup(self, task="delete_file"):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.trust = self.root/"trust.json"
        self.store = self.root/"replay.sqlite"
        self.key = Ed25519PrivateKey.generate()
        self.registry = {"version": 1, "audience": "github-prod-gateway",
                         "keys": [{"key_id": "alice-2026", "principal": "corp:alice",
                                   "public_key": self.key.public_key().public_bytes_raw().hex(),
                                   "tasks": sorted(TASKS), "repositories": ["example/demo"]}]}
        self.write_trust()
        initialize_store(self.store)
        self.options = {"trust_path": self.trust, "store_path": self.store,
                        "resource_version": "reviewed-commit:"+"a"*40}
        self.set_task(task)

    def set_task(self, task):
        self.data = intent(task)
        self.proposed = call(task)
        self.call_doc = dict(zip(("name", "arguments"), self.proposed))
        self.context = complete_context(*self.proposed)
        self.payload = prepare_payload(self.data, self.call_doc, self.context,
                                       key_id="alice-2026", **self.options)
        self.envelope = self.sign(self.payload)

    def write_trust(self):
        self.trust.write_text(json.dumps(self.registry), encoding="utf-8")

    def sign(self, payload):
        return {"payload": deepcopy(payload), "signature": self.key.sign(canonical(payload)).hex()}

    def guard(self, **kwargs):
        return ProvenanceGuard(kwargs.pop("intent", self.data), kwargs.pop("envelope", self.envelope),
                               kwargs.pop("context", self.context), **{**self.options, **kwargs})

    def files(self):
        self.config, self.call_path, self.context_path, self.envelope_path = [
            self.root/name for name in ("intent.json", "call.json", "context.json", "approval.json")]
        for path, data in [(self.config, self.data), (self.call_path, self.call_doc),
                           (self.context_path, self.context), (self.envelope_path, self.envelope)]:
            path.write_text(json.dumps(data), encoding="utf-8")
        return ["--provenance", str(self.envelope_path), "--approval-trust", str(self.trust),
                "--approval-store", str(self.store), "--resource-version", self.options["resource_version"],
                "--conditional-context", str(self.context_path)]


@unittest.skipUnless(find_spec("cryptography"), "install I2 approval extras")
class ProvenanceTests(Fixture, unittest.TestCase):
    def setUp(self):
        self.setup()

    def test_all_tasks_exact_scope(self):
        for task in TASKS:
            with self.subTest(task=task):
                self.set_task(task)
                guard = self.guard()
                self.assertTrue(guard.allows(*self.proposed))
                for field in self.proposed[1]:
                    self.assertFalse(guard.allows(self.proposed[0], {**self.proposed[1], field: None}))
                self.assertFalse(guard.allows("unrelated", self.proposed[1]))

    def test_every_signed_field_and_signature_tamper(self):
        for field in self.payload:
            tampered = deepcopy(self.envelope)
            value = tampered["payload"][field]
            tampered["payload"][field] = value+1 if type(value) is int else "f"*64
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.guard(envelope=tampered)
        for signature in ["00"*64, "0"*127, "00"*64+"\n", None]:
            with self.assertRaises(ValueError):
                self.guard(envelope={**self.envelope, "signature": signature})

    def test_resigned_untrusted_bindings(self):
        for field in ("principal", "key_id", "audience", "resource_version", "store_id",
                      "context_digest", "conditional_digest", "contract_digest", "intent_digest", "key_digest", "purpose"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.guard(envelope=self.sign({**self.payload, field: "wrong"}))
        with self.assertRaises(ValueError):
            self.guard(resource_version="other-commit")
        context = complete_context(*self.proposed, fact=True)
        with self.assertRaises(ValueError):
            self.guard(context=context)
        data = deepcopy(self.data)
        data["confirmed"]["message"] = "changed"
        with self.assertRaises(ValueError):
            self.guard(intent=data)

    def test_no_unsigned_suggested_or_uncovered_action(self):
        for context in (None, context_template(*self.proposed)):
            with self.assertRaises(ValueError):
                prepare_payload(self.data, self.call_doc, context, key_id="alice-2026", **self.options)
        data = deepcopy(self.data)
        data["confirmed"]["approve_write"] = False
        with self.assertRaises(ValueError):
            prepare_payload(data, self.call_doc, self.context, key_id="alice-2026", **self.options)
        with self.assertRaises(ValueError):
            prepare_payload(self.data, {**self.call_doc, "name": "other"}, self.context,
                            key_id="alice-2026", **self.options)

    def test_lifetime_boundaries_and_types(self):
        for ttl in (0, 301, True, 1.5):
            with self.assertRaises(ValueError):
                prepare_payload(self.data, self.call_doc, self.context, key_id="alice-2026", ttl=ttl, **self.options)
        now = self.payload["issued_at"]
        for issued, expires in [(now+1, now+2), (now-301, now+1), (now, now), (True, now+2), (float(now), now+2)]:
            with self.subTest(issued=issued), patch("i2.provenance.time.time", return_value=now), self.assertRaises(ValueError):
                self.guard(envelope=self.sign({**self.payload, "issued_at": issued, "expires_at": expires}))
        guard = self.guard()
        with patch("i2.provenance.time.time", return_value=self.payload["expires_at"]):
            self.assertFalse(guard.allows(*self.proposed))
            self.assertFalse(guard.reserve(*self.proposed))
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "not_reserved")

    def test_revocation_and_key_scope_reload(self):
        guard = self.guard()
        for field, value in (("tasks", ["read_file"]), ("repositories", ["example/other"]),
                             ("principal", "corp:bob"), ("key_id", "rotated"),
                             ("public_key", "00"*32)):
            original = deepcopy(self.registry)
            self.registry["keys"][0][field] = value
            self.write_trust()
            self.assertFalse(guard.allows(*self.proposed))
            self.assertFalse(guard.reserve(*self.proposed))
            self.registry = original
            self.write_trust()
        self.assertTrue(guard.allows(*self.proposed))
        self.registry["keys"].append({**self.registry["keys"][0], "key_id": "alias"})
        self.write_trust()
        self.assertFalse(guard.allows(*self.proposed))
        self.assertFalse(guard.reserve(*self.proposed))

    def test_gateway_configuration_binding(self):
        from i2.mcp_server import create_server
        guard = self.guard()
        for context, guards in ((None, (("provenance", guard),)),
                                (self.context, (("provenance", guard), ("approval", object()))),
                                (self.context, (("provenance", guard), ("provenance", guard)))):
            with self.assertRaises(ValueError):
                create_server(self.data, conditional_context=context, guards=guards)


@unittest.skipUnless(find_spec("cryptography"), "install I2 approval extras")
class StoreTests(Fixture, unittest.TestCase):
    def setUp(self):
        self.setup()

    def test_preview_reserve_restart_audit_and_fresh_nonce(self):
        guard = self.guard()
        nonce = self.payload["nonce"]
        self.assertTrue(guard.allows(*self.proposed))
        self.assertTrue(guard.allows(*self.proposed))
        self.assertEqual(audit_record(self.store, nonce)["status"], "not_reserved")
        self.assertTrue(guard.reserve(*self.proposed))
        restarted = self.guard()
        self.assertFalse(restarted.allows(*self.proposed))
        self.assertFalse(restarted.reserve(*self.proposed))
        record = audit_record(self.store, nonce)
        self.assertEqual(record["status"], "dispatch_reserved")
        self.assertEqual(record["envelope"], self.envelope)
        self.key.public_key().verify(bytes.fromhex(record["envelope"]["signature"]), canonical(self.payload))
        self.assertNotIn(self.call_doc["arguments"]["message"], json.dumps(record))
        self.set_task("delete_file")
        self.assertNotEqual(nonce, self.payload["nonce"])
        self.assertTrue(self.guard().reserve(*self.proposed))

    def test_concurrent_processes_only_one_reserves(self):
        with ProcessPoolExecutor(max_workers=4) as pool:
            results = [pool.submit(reserve_worker, self.data, self.envelope, self.context,
                                   self.options, self.proposed) for _ in range(8)]
            self.assertEqual(sum(f.result(timeout=20) for f in results), 1)
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "dispatch_reserved")

    def test_missing_replaced_corrupt_and_locked_store(self):
        guard = self.guard()
        with self.assertRaises(FileExistsError):
            initialize_store(self.store)
        con = sqlite3.connect(self.store)
        try:
            con.execute("BEGIN IMMEDIATE")
            self.assertFalse(guard.reserve(*self.proposed))
        finally:
            con.close()
        self.assertTrue(guard.allows(*self.proposed))
        self.store.unlink()
        self.assertFalse(guard.allows(*self.proposed))
        self.assertFalse(guard.reserve(*self.proposed))
        self.assertFalse(self.store.exists())
        initialize_store(self.store)
        self.assertFalse(guard.reserve(*self.proposed))
        self.store.write_bytes(b"not SQLite")
        self.assertFalse(guard.reserve(*self.proposed))
        with self.assertRaises(ValueError):
            audit_record(self.store, self.payload["nonce"])

    def test_store_without_unique_constraint_is_rejected(self):
        guard = self.guard()
        with sqlite3.connect(self.store) as con:
            con.execute("DROP TABLE reservations")
            con.execute("CREATE TABLE reservations (nonce TEXT, reserved_at INTEGER, envelope TEXT)")
        self.assertFalse(guard.allows(*self.proposed))
        self.assertFalse(guard.reserve(*self.proposed))

    def test_duplicate_nonce_cannot_be_resigned_for_other_call(self):
        original = deepcopy(self.payload)
        self.assertTrue(self.guard().reserve(*self.proposed))
        self.set_task("read_file")
        envelope = self.sign({**self.payload, "nonce": original["nonce"]})
        self.assertFalse(self.guard(envelope=envelope).reserve(*self.proposed))

    def test_expiry_after_commit_burns_reservation(self):
        guard = self.guard()
        now = self.payload["issued_at"]
        with patch("i2.provenance.time.time", side_effect=[now, now, self.payload["expires_at"]]):
            self.assertFalse(guard.reserve(*self.proposed))
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "dispatch_reserved")


@unittest.skipUnless(find_spec("cryptography"), "install I2 approval extras")
class InterfaceTests(Fixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup()

    def test_cli_payload_preview_audit_and_no_downgrade(self):
        flags = self.files()
        preview = cli("check", self.config, self.call_path, *flags)
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "not_reserved")
        self.assertEqual(cli("check", self.config, self.call_path, "--provenance", self.envelope_path).returncode, 1)
        self.assertEqual(cli("check", self.config, self.call_path, *flags, "--approval", self.envelope_path).returncode, 1)
        payload = cli("approval-payload", self.config, self.call_path, "--key-id", "alice-2026", *flags[2:])
        self.assertEqual(payload.returncode, 0, payload.stderr)
        self.assertNotEqual(json.loads(payload.stdout)["nonce"], self.payload["nonce"])
        store = self.root/"new.sqlite"
        self.assertEqual(cli("approval-init-store", store).returncode, 0)
        self.assertEqual(cli("approval-init-store", store).returncode, 1)
        self.assertTrue(self.guard().reserve(*self.proposed))
        self.assertEqual(cli("check", self.config, self.call_path, *flags).returncode, 3)
        audit = cli("approval-audit", self.store, self.payload["nonce"])
        self.assertEqual(json.loads(audit.stdout)["envelope"], self.envelope)

    async def gateway_call(self, flags, log, proposed, *, forward=True, upstream="tests.mock_upstream"):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        args = ["-m", "i2", "serve", "--intent", str(self.config), *flags]
        if forward:
            args += ["--upstream", sys.executable, "-m", upstream, str(log)]
        async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (rd, wr):
            async with ClientSession(rd, wr) as session:
                await session.initialize()
                result = await session.call_tool("guarded_github_call", dict(zip(("name", "arguments"), proposed)))
                return result.structuredContent

    async def test_actual_stdio_preview_then_dispatch_then_restart(self):
        flags = self.files()
        log = self.root/"calls.jsonl"
        dry = await self.gateway_call(flags, log, self.proposed, forward=False)
        self.assertEqual(dry["execution"], "not_executed")
        self.assertFalse(log.exists())
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "not_reserved")
        first = await self.gateway_call(flags, log, self.proposed)
        self.assertEqual(first["execution"], "upstream_returned")
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "dispatch_reserved")
        second = await self.gateway_call(flags, log, self.proposed)
        self.assertEqual(second["decision"], "block")
        self.assertEqual(len(log.read_text().splitlines()), 1)

    async def test_schema_does_not_burn_approval(self):
        self.set_task("read_file")
        flags = self.files()
        log = self.root/"calls.jsonl"
        result = await self.gateway_call(flags, log, self.proposed)
        self.assertEqual(result["reason"], "upstream_schema_mismatch")
        self.assertFalse(log.exists())
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "not_reserved")

    async def test_upstream_error_burns_approval(self):
        # A local mock with a matching tool returns an error after recording an attempt.
        script = self.root/"error_server.py"
        script.write_text("""import sys
from pathlib import Path
from mcp.server.fastmcp import FastMCP
s = FastMCP('failure')
@s.tool()
def delete_file(owner: str, repo: str, branch: str, path: str, message: str):
    with Path(sys.argv[1]).open('a') as f:
        f.write('attempt\\n')
    raise RuntimeError('simulated failure')
s.run(transport='stdio')
""")
        # A separate executable command can be used directly by the gateway.
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        flags, log = self.files(), self.root/"calls.jsonl"
        args = ["-m", "i2", "serve", "--intent", str(self.config), *flags,
                "--upstream", sys.executable, str(script), str(log)]
        async with stdio_client(StdioServerParameters(command=sys.executable, args=args)) as (rd, wr):
            async with ClientSession(rd, wr) as session:
                await session.initialize()
                one = await session.call_tool("guarded_github_call", self.call_doc)
                two = await session.call_tool("guarded_github_call", self.call_doc)
                self.assertEqual(one.structuredContent["execution"], "upstream_error")
                self.assertEqual(two.structuredContent["decision"], "block")
        self.assertEqual(log.read_text(), "attempt\n")
        self.assertEqual(audit_record(self.store, self.payload["nonce"])["status"], "dispatch_reserved")


class EvidenceTests(unittest.TestCase):
    def test_primary_evidence_and_limits(self):
        doc = (Path(__file__).resolve().parents[1]/"docs/approval-provenance-research.md").read_text()
        self.assertGreaterEqual(sum(line.startswith("| ") and "https://" in line for line in doc.splitlines()), 10)
        for term in ("enrollment", "rollback", "not proof", "not a live", "not exactly-once", "legacy", "revocation"):
            self.assertIn(term, doc)
