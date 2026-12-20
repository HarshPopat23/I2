"""Opt-in, exact-call approval provenance and durable dispatch reservation.

Trust configuration and the SQLite database belong to the operator, not agents.
A verified enrolled key is not proof of a human's physical presence.
"""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from .conditional import analyze_conditional, validate_context
from .engine import CONTRACTS
from .parser import check_json_value, read_json
from .policy import canonical, compile_scope, digest

MAX_TTL = 300
PURPOSE = "i2-exact-call-approval-v2"
FIELDS = {"purpose", "audience", "store_id", "nonce", "issued_at", "expires_at",
          "principal", "key_id", "key_digest", "intent_digest", "contract_digest",
          "call_digest", "context_digest", "conditional_digest", "resource_version"}
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX128 = re.compile(r"[0-9a-f]{128}")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,199}")
METADATA_SQL = "CREATE TABLE metadata (version INTEGER PRIMARY KEY CHECK(version=1), store_id TEXT NOT NULL)"
RESERVATION_SQL = ("CREATE TABLE reservations (nonce TEXT PRIMARY KEY NOT NULL, "
                   "reserved_at INTEGER NOT NULL, envelope TEXT NOT NULL)")


def _identifier(value):
    return type(value) is str and IDENTIFIER.fullmatch(value) is not None


def _hex(value, pattern=HEX64):
    return type(value) is str and pattern.fullmatch(value) is not None


def _exact(value, fields):
    return type(value) is dict and set(value) == fields


def _trust(path):
    data = read_json(path)
    if not _exact(data, {"version", "audience", "keys"}) or type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("Invalid approval trust registry")
    keys = data["keys"]
    if not _identifier(data["audience"]) or type(keys) is not list or not 1 <= len(keys) <= 256:
        raise ValueError("Invalid approval trust registry")
    ids, public = set(), set()
    for key in keys:
        if not _exact(key, {"key_id", "principal", "public_key", "tasks", "repositories"}):
            raise ValueError("Invalid approval trust key")
        if not _identifier(key["key_id"]) or not _identifier(key["principal"]) or not _hex(key["public_key"]):
            raise ValueError("Invalid approval trust key")
        if key["key_id"] in ids or key["public_key"] in public:
            raise ValueError("Duplicate approval key")
        ids.add(key["key_id"])
        public.add(key["public_key"])
        for field, valid in (("tasks", lambda v: type(v) is str and v in CONTRACTS),
                             ("repositories", lambda v: _identifier(v) and v.count("/") == 1
                              and all(_identifier(part) for part in v.split("/")))):
            values = key[field]
            if (type(values) is not list or not 1 <= len(values) <= 256
                    or not all(valid(v) for v in values) or len(set(values)) != len(values)):
                raise ValueError("Invalid approval key scope")
    return data


def _connect(path, mode="rw"):
    # mode=rw/ro never silently creates a replacement ledger.
    uri = Path(path).absolute().as_uri() + "?mode=" + mode
    con = sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)
    try:
        con.execute("PRAGMA trusted_schema=OFF")
        if mode == "rw":
            con.execute("PRAGMA synchronous=FULL")
            # Store initialization uses rollback journal. Do not accept a database
            # reconfigured with unsafe journaling settings.
            if con.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise ValueError("Invalid approval store journal mode")
        return con
    except BaseException:
        con.close()
        raise


def _store_id(con):
    # Reject a malformed or migrated schema that could silently lose the
    # uniqueness constraint (including a trigger or view replacing the table).
    actual = dict(con.execute("SELECT name, sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"))
    if actual != {"metadata": METADATA_SQL, "reservations": RESERVATION_SQL}:
        raise ValueError("Invalid approval store schema")
    rows = con.execute("SELECT store_id FROM metadata WHERE version=1").fetchall()
    if len(rows) != 1 or not _hex(rows[0][0]):
        raise ValueError("Invalid approval store identity")
    return rows[0][0]


def initialize_store(path):
    """Explicit, exclusive creation. Never truncate an existing ledger."""
    store_id = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    try:
        with closing(_connect(path)) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(METADATA_SQL)
            con.execute("INSERT INTO metadata VALUES (1, ?)", (store_id,))
            con.execute(RESERVATION_SQL)
            con.commit()
    except (sqlite3.Error, ValueError):
        # Do not auto-delete/recreate even on initialization failure.
        raise ValueError("Approval store initialization failed") from None
    return {"store_id": store_id}


def _identity(path):
    try:
        with closing(_connect(path, "ro")) as con:
            return _store_id(con)
    except (sqlite3.Error, OSError, ValueError):
        raise ValueError("Approval store unavailable") from None


def audit_record(path, nonce):
    """Return the stored signed proof of reservation, not of upstream success."""
    if not _hex(nonce):
        raise ValueError("Invalid approval nonce")
    try:
        with closing(_connect(path, "ro")) as con:
            store_id = _store_id(con)
            row = con.execute("SELECT reserved_at, envelope FROM reservations WHERE nonce=?", (nonce,)).fetchone()
            return {"store_id": store_id, "nonce": nonce, "status": "dispatch_reserved" if row else "not_reserved",
                    **({"reserved_at": row[0], "envelope": json.loads(row[1])} if row else {})}
    except (sqlite3.Error, OSError, ValueError):
        raise ValueError("Approval store unavailable") from None


def _time_valid(issued, expires, now):
    return (type(issued) is int and type(expires) is int and
            0 < issued <= now < expires < 2**63 and 0 < expires-issued <= MAX_TTL)


def _bindings(intent, call, context, resource_version, registry, key_id, store_id):
    check_json_value(call)
    if not _identifier(resource_version):
        raise ValueError("Invalid resource version assertion")
    if not _exact(call, {"name", "arguments"}) or type(call["arguments"]) is not dict:
        raise ValueError("Invalid approval call")
    if digest(call) not in {digest(c) for c in compile_scope(intent)}:
        raise ValueError("Approval call outside confirmed intent")
    validate_context(context)
    conditional = analyze_conditional(call["name"], call["arguments"], context)
    if conditional["status"] != "covered":
        raise ValueError("Approval requires covered conditional context")
    key = next((k for k in registry["keys"] if k["key_id"] == key_id), None)
    args = call["arguments"]
    repo = args["owner"] + "/" + args["repo"]
    if not key or intent["task"] not in key["tasks"] or repo not in key["repositories"]:
        raise ValueError("Approver not enrolled for task and repository")
    return {"purpose": PURPOSE, "audience": registry["audience"], "store_id": store_id,
            "principal": key["principal"], "key_id": key["key_id"], "key_digest": digest(key["public_key"]),
            "intent_digest": digest(intent), "contract_digest": digest(CONTRACTS[intent["task"]]),
            "call_digest": digest(call), "context_digest": digest(context),
            "conditional_digest": digest(conditional), "resource_version": resource_version}, key


def prepare_payload(intent, call, context, *, trust_path, store_path, key_id, resource_version, ttl=MAX_TTL):
    """Create unsigned bytes for independent operator review and signing."""
    if type(ttl) is not int or not 1 <= ttl <= MAX_TTL:
        raise ValueError("Invalid approval lifetime")
    fields, _ = _bindings(intent, call, context, resource_version, _trust(trust_path), key_id, _identity(store_path))
    issued = int(time.time())
    return {**fields, "nonce": secrets.token_hex(32), "issued_at": issued, "expires_at": issued+ttl}


class ProvenanceGuard:
    def __init__(self, intent, envelope, context, *, trust_path, store_path, resource_version):
        if not _exact(envelope, {"payload", "signature"}) or not _hex(envelope["signature"], HEX128):
            raise ValueError("Invalid provenance envelope")
        check_json_value(envelope)
        payload = envelope["payload"]
        if (not _exact(payload, FIELDS) or not _hex(payload["nonce"])
                or not _hex(payload["call_digest"]) or not _identifier(payload["key_id"])):
            raise ValueError("Invalid provenance payload")
        self._intent, self._context = deepcopy(intent), deepcopy(context)
        self._envelope = deepcopy(envelope)
        self._trust_path, self._store_path = Path(trust_path).absolute(), Path(store_path).absolute()
        self._resource_version = resource_version
        calls = compile_scope(self._intent)
        matches = [call for call in calls if digest(call) == payload["call_digest"]]
        if len(matches) != 1:
            raise ValueError("Approval call outside confirmed intent")
        self._verify(matches[0], _identity(self._store_path))

    def _verify(self, call, store_id):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            from cryptography.exceptions import InvalidSignature
        except ImportError:
            raise ValueError("Signing unavailable; install i2-intent-coverage[approval]") from None
        payload = self._envelope["payload"]
        fields, key = _bindings(self._intent, call, self._context, self._resource_version,
                                _trust(self._trust_path), payload["key_id"], store_id)
        if (any(payload[k] != v for k, v in fields.items())
                or not _time_valid(payload["issued_at"], payload["expires_at"], time.time())):
            raise ValueError("Invalid or expired approval binding")
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key["public_key"])).verify(
                bytes.fromhex(self._envelope["signature"]), canonical(payload))
        except (ValueError, InvalidSignature):
            raise ValueError("Invalid provenance signature") from None

    def matches_configuration(self, intent, context):
        return digest(intent) == digest(self._intent) and digest(context) == digest(self._context)

    def allows(self, tool, arguments):
        """Non-consuming preview; still not a dispatch authorization."""
        call = {"name": tool, "arguments": arguments}
        try:
            with closing(_connect(self._store_path, "ro")) as con:
                self._verify(call, _store_id(con))
                return con.execute("SELECT 1 FROM reservations WHERE nonce=?",
                                   (self._envelope["payload"]["nonce"],)).fetchone() is None
        except (ValueError, OSError, sqlite3.Error):
            return False

    def reserve(self, tool, arguments):
        """Verify under the write transaction and durably reserve before dispatch.

        Never refund a reservation, including when upstream outcome is unknown.
        This is at-most-one gateway dispatch attempt, not exactly-once effects.
        """
        call = {"name": tool, "arguments": arguments}
        payload = self._envelope["payload"]
        try:
            with closing(_connect(self._store_path)) as con:
                con.execute("BEGIN IMMEDIATE")
                self._verify(call, _store_id(con))
                con.execute("INSERT INTO reservations VALUES (?, ?, ?)",
                            (payload["nonce"], int(time.time()), canonical(self._envelope).decode("ascii")))
                con.commit()
                # A slow durable commit may cross expiry: burn but do not dispatch.
                return _time_valid(payload["issued_at"], payload["expires_at"], time.time())
        except (ValueError, OSError, sqlite3.Error):
            return False
