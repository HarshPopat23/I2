# Exact-call approval provenance (v2)

## Research and design decisions

Primary evidence reviewed 2026-12-21. This work extends I2's existing Ed25519
approval integration rather than implementing a new signature algorithm, identity
provider, generic policy engine, or GitHub state oracle.

| Organization / project | Primary evidence | I2 decision |
| --- | --- | --- |
| NIST | [SP 800-63B-4 authenticator guidance](https://pages.nist.gov/800-63-4/sp800-63b/syncable/) separates authentication intent, replay resistance and verifier binding. | A key signature proves possession, not human presence; use externally verified enrollment. |
| OWASP | [Transaction authorization](https://cheatsheetseries.owasp.org/cheatsheets/Transaction_Authorization_Cheat_Sheet.html) distinguishes authentication from per-operation approval and final execution checks. | One exact call per signature; reserve before dispatch. |
| IETF | [RFC 7519](https://www.rfc-editor.org/rfc/rfc7519.html) defines audience, expiration, issue time and unique token IDs. | Bind audience, bounded time and random nonce; custom envelope is not a JWT. |
| SQLite | [Atomic commit](https://www.sqlite.org/atomiccommit.html) describes transactional durability and underlying filesystem assumptions. | Use a unique nonce constraint, immediate transaction and FULL synchronous rollback journaling. |
| Python Software Foundation | [sqlite3 URI mode](https://docs.python.org/3/library/sqlite3.html#how-to-work-with-sqlite-uris) distinguishes opening an existing database from creating one. | Never create a ledger on verification; explicit exclusive initialization. |
| PyCA | [Ed25519 cryptography API](https://cryptography.io/en/44.0.0/hazmat/primitives/asymmetric/ed25519/) provides signature verification. | Reuse the already installed approval extra; no new crypto dependency. |
| GitHub | [Pull request API](https://docs.github.com/en/rest/pulls/pulls?apiVersion=latest) documents PR state and merge behavior. | Bind the exact modeled arguments, including expected head SHA where available; a state assertion alone cannot verify the GitHub base. |
| AWS | [IAM source identity](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_temp_control-access_monitor.html) binds identity information to activity. | Preserve enrolled principal and key ID in each reservation. |
| Google Cloud | [Service account key guidance](https://docs.cloud.google.com/iam/docs/best-practices-for-managing-service-account-keys) treats private keys as sensitive credentials. | Keep keys outside the gateway and agent; no private key CLI option. |
| Microsoft | [Entra linkable identifiers](https://learn.microsoft.com/en-us/entra/identity/authentication/how-to-authentication-track-linkable-identifiers) distinguishes stable identity, tenant and token identifiers. | Use an enrollment-managed principal ID, not a self-asserted display name. |
| Sigstore | [Security model](https://docs.sigstore.dev/about/security/) documents identity binding with OIDC and short-lived certificates. | External authentication/enrollment is required; keyless OIDC signing is not implemented here. |
| Model Context Protocol | [Authorization specification](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization) emphasizes audience binding and short-lived credentials. | Do not treat an approval as an MCP OAuth token; restrict it to an operator-defined deployment audience. |

These sources justify known engineering controls, not a claim that approval
provenance or its integration is unprecedented.

## Threat model and protocol

The gateway is trusted, with private operator-controlled storage and configuration.
The agent can propose arbitrary calls but cannot write the trust registry, intent,
context, upstream command, resource-version assertion, signing keys or replay
ledger, restart with weaker options, or bypass the gateway with raw credentials.
The operator authenticates approvers through an independent enrollment process
(e.g. enterprise IdP + proof of key possession), then associates each unique
public key with a stable principal identifier. I2 authenticates the enrolled
key's signature and checks its exact task and repository allowlists. It is
**not proof** of live human identity, approval UI integrity or user presence;
I2 does not implement IdP login, MFA, enrollment ceremonies or hardware signing.

A trust registry has exactly version, audience and keys. Each key entry has
key_id, principal, public_key (raw 32-byte Ed25519 key as lowercase hexadecimal),
tasks and repositories. No wildcards, duplicate key IDs or shared public keys.
A principal can have multiple independently enrolled keys. Registry updates
are read again at preview and dispatch, so removed keys or changed permissions
fail verification (revocation is not retroactive to already reserved/dispatched
calls). Deploy registry updates atomically; do not reuse a deployment audience
or ledger across independent trust domains.

An approval is an envelope with exactly payload and signature. The payload
contains purpose, audience, random store ID, random 256-bit nonce, issue and
expiry times, principal, key ID, public-key digest, original intent digest,
current task contract digest, exact call digest, conditional context and
coverage-result digests, and an operator-supplied resource version assertion.
All values are signed with the existing I2 canonical JSON profile (sorted
keys, compact separators, ASCII escapes, no nonfinite values), not RFC 8785.
Signature is lowercase hex, Ed25519 only. Lifetime is at most 300 seconds;
no clock-skew leeway. A changed call, task, signed context, current contract,
audience, ledger identity, principal, key or version assertion is rejected.
The approver must independently review the original intent, call and context
and recompute their digests before signing; an unsigned payload by itself
is not an approval. The system does not generate or accept agent-supplied
signing keys.

### Runtime boundary

1. Native intent, conditional and optional Cedar/ACS checks run as before.
2. Preview verifies enrollment, signature, bindings, lifetime and unused nonce.
   Preview does not reserve, including CLI check and MCP without upstream.
3. After upstream tool discovery and argument schema validation, an immediate
   SQLite write transaction rereads the trust configuration, validates the
   signature and time, and inserts the nonce with its signed proof. A primary
   key rejects duplicate reservations even in different processes.
4. Commit is required before dispatch; check expiration again after commit.
   If the commit crosses expiry, burn the nonce but do not dispatch. Any
   reservation or store failure blocks. A dispatched call, upstream error,
   crash after commit, or uncertain outcome never refunds the nonce.
5. The audit command returns the signed envelope and reservation timestamp.
   It records permission consumption, not proof that GitHub executed the call
   or succeeded. Verify the retained signature against archived enrolled keys
   for historical provenance; the ledger itself is not tamper-evident.

This is at-most-one **gateway dispatch attempt per nonce**, not exactly-once
external effects or deduplication across newly signed approvals. Agent retries
require a new independent approval. Keep the database on a trustworthy local
filesystem across restarts, use a single shared database for accepting processes,
and retain all rows. It must not be copied or restored to an older snapshot:
rollback can resurrect consumed nonces. Missing, mismatched or malformed
stores fail closed; a new store has a new ID so prior signatures cannot be used.
A database copied with the same ID, deleted rows, rollback, compromised gateway
or administrator, and untrusted clocks are outside the guarantee. Need a
replicated transactional backend for distributed hosts, backup/restore policy,
monitoring, external audit retention, and operational security review before
claiming production deployment readiness. No database pruning is automatic.

## Operator workflow

Install the existing approval extra. In a protected directory run:

```sh
i2 approval-init-store /trusted/approval.sqlite
i2 conditional-context /trusted/call.json
```

Save a context with independently confirmed facts and decisions for that call.
The following trust registry is illustrative; replace the public key placeholder
with the real enrolled key's raw hex, choose a deployment-unique audience, and
use exact task and repository scopes:

```json
{
  "version": 1,
  "audience": "github-production-gateway",
  "keys": [{
    "key_id": "alice-2026",
    "principal": "corp:alice",
    "public_key": "REPLACE_WITH_64_LOWERCASE_HEX_CHARACTERS",
    "tasks": ["delete_file"],
    "repositories": ["example/demo"]
  }]
}
```

Prepare the signing payload shortly before execution; review the source
documents independently of the agent:

```sh
i2 approval-payload /trusted/intent.json /trusted/call.json \
  --conditional-context /trusted/context.json \
  --approval-trust /trusted/trust.json --approval-store /trusted/approval.sqlite \
  --key-id alice-2026 --resource-version reviewed-commit:abc123 --ttl 300 \
  > /trusted/payload.json
```

For an isolated signer using an already enrolled Ed25519 PEM key, the following
illustrates the format **after** human review and independent digest
verification; it is not an automatic signing service:

```python
import json
from pathlib import Path
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from i2.policy import canonical

payload = json.loads(Path("payload.json").read_text())
# Load the private key only within the trusted signer environment.
key = load_pem_private_key(Path("approver.pem").read_bytes(), password=None)
envelope = {"payload": payload, "signature": key.sign(canonical(payload)).hex()}
Path("approval.json").write_text(json.dumps(envelope))
```

Use encrypted keys or hardware-backed signing in a deployment. The unencrypted
PEM example is a format demonstration only; do not copy private material to the
gateway. Keep the final signed envelope in protected operator configuration.

```sh
i2 check /trusted/intent.json /trusted/call.json \
  --conditional-context /trusted/context.json --provenance /trusted/approval.json \
  --approval-trust /trusted/trust.json --approval-store /trusted/approval.sqlite \
  --resource-version reviewed-commit:abc123

i2 serve --intent /trusted/intent.json \
  --conditional-context /trusted/context.json --provenance /trusted/approval.json \
  --approval-trust /trusted/trust.json --approval-store /trusted/approval.sqlite \
  --resource-version reviewed-commit:abc123 --upstream /trusted/github-mcp-server stdio

i2 approval-audit /trusted/approval.sqlite NONCE_FROM_PAYLOAD
```

The resource version is an explicit operator assertion, **not a live state
check**, not a Git object lookup, and not an atomic GitHub precondition.
Trusted upstream credentials, destination isolation, live version acquisition
and server-side compare-and-swap enforcement remain deployment requirements.
I2 binds whatever exact version preconditions are already present in modeled
call arguments; it does not add unsupported parameters. In particular this
does not close PR #10's three synthetic read-ref, merge-base and delete-blob
coverage misses.

The legacy --approval/--approval-key mode remains compatible but has its
previous limitations; it cannot be combined with v2 flags. Partial v2
configuration is rejected; the gateway must be launched with the complete
trusted configuration to require v2. No signature or mode is required by
default for backward compatibility. Migration requires explicitly enabling
v2 in trusted deployment configuration and removing all unguarded paths.
