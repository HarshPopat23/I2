# I2 — Intent Coverage Analyzer

I2 is a GitHub-only MVP for detecting missing user-intent constraints before an AI agent calls a tool. It uses independently authored task contracts instead of trusting a model to enumerate all interpretations of a request.

A request like "clean my repository" does not specify what may be deleted or what must be preserved. An agent might infer a cleanup action without asking. I2 compares **confirmed** fields against a contract, reports missing dimensions, ranks clarification questions by risk, and blocks tool calls outside the exact confirmed scope.

## Quick start

Requires Python 3.11+.

```sh
python -m pip install -e .
i2 tasks
i2 schema clean_repository
i2 parse examples/cleanup-incomplete.json
i2 validate examples/cleanup-incomplete.json
i2 analyze examples/cleanup-incomplete.json
i2 analyze examples/cleanup-confirmed.json
i2 check examples/cleanup-confirmed.json examples/delete-cache-call.json
i2 check examples/cleanup-confirmed.json examples/delete-source-call.json
```

The incomplete example returns `clarify`, including missing deletion scope, protected paths and authorization. Agent suggestions are never counted as confirmed. The approved cache deletion returns `allow`; deleting the source file returns `block`. None of these commands executes a GitHub operation.

| Command | Exit codes |
| --- | --- |
| parse | 0 valid JSON syntax and limits, 1 parse/input error |
| validate | 0 structurally valid, 1 invalid, 2 incomplete |
| analyze | 0 covered, 1 invalid, 2 clarification required, 3 denied |
| check | 0 modeled scope matched, 3 blocked, 1 malformed input |
| effects | 0 modeled call, 1 invalid input, 2 unsupported variant/tool |
| conditional | 0 modeled conditions covered, 1 invalid, 2 clarify/unsupported, 3 denied |
| conditional-context / conditional-schema | 0 success, 1 invalid/unsupported input |
| ambiguity | 0 equivalent in modeled domain, 1 invalid/unsupported input, 2 ambiguity found, 3 inconclusive |
| ambiguity-schema | 0 success |
| tasks / schema | 0 success |
| normalize / intent-schema | 0 success, 1 invalid input |
| compile / compare | 0 completed (including differences), 1 invalid scope or unavailable solver |

## Ten contracts

Every contract requires an explicit repository owner and name. Write contracts require explicit affirmative approval. The independently inspectable [contract catalog](i2/contracts/github.json) contains Draft 2020-12 JSON Schemas for confirmed intent, risk tags, questions and allowed MCP argument mappings.

| Task | GitHub MCP tool | Additional modeled dimensions |
| --- | --- | --- |
| Read path | get_file_contents | path, branch ref |
| Review PR (read diff only) | pull_request_read | PR number |
| Create issue | issue_write | title, body, approval |
| Comment on issue/PR | add_issue_comment | number, exact body, approval |
| Close issue | issue_write | number, state reason, approval |
| Create branch | create_branch | exact branch, base branch, approval |
| Update existing file | create_or_update_file | branch, path, existing blob SHA, exact content, message, approval |
| Delete file | delete_file | branch, path, message, approval |
| Merge PR | merge_pull_request | PR number, strategy, expected head SHA, approval |
| Clean remote repository | delete_file | branch, exact allowed paths, protected paths, message, approval |

I2's cleanup scope is **committed remote files**, not local git worktrees. Local untracked files, uncommitted changes, and unpublished branches are intentionally outside this MVP. Paths are literal, not globs. If allowed and protected paths overlap, the entire cleanup is denied.

## GitHub tool-effect preview

```sh
i2 effects examples/delete-cache-call.json
```

The offline analyzer accepts the existing `{"name": "...", "arguments": {...}}`
call envelope without requiring an intent document. It covers nine exact
operation variants across all ten existing tasks (cleanup shares deletion).
Each report contains direct effects on operation success, conditional effects
with prerequisites and phases, unknown state, resource selectors and evidence
IDs. A deletion, for example, may create Git tree/commit objects before a
failed branch update; a merge may trigger a deployment or close linked issues.
A path under `.github/workflows/` ending in YAML is flagged when updated or
removed. Text payloads (contents, messages, titles, bodies) are not echoed.

The existing `check` CLI and `guarded_github_call` MCP result include the same
prospective report under `effects`, even for denied calls. No authorization
decision or forwarding behavior changes. A modeled report is not proof of
authorization, execution, or safety; unknown or unsupported effects are not
treated as absent. No repository or external system is queried. Source
versions and downstream settings are not verified at runtime.

See [primary-source evidence and limitations](docs/tool-effect-research.md).

## Conditional intent coverage

The effect preview identifies possible consequences. Conditional coverage
determines which **additional intent decisions** are relevant for a specific
proposal given an operator-provided repository/context snapshot. It is a
separate, optional layer over existing intent coverage, not a replacement.

```sh
i2 conditional examples/delete-cache-call.json
i2 conditional-schema
i2 conditional-context examples/delete-cache-call.json > conditional-context.json
i2 conditional examples/delete-cache-call.json --context conditional-context.json
```

The generated context is bound to the exact call (including payload) and has
only null facts and null decisions. A trusted operator must establish each
relevant fact and record the user's confirmation or veto. Facts are boolean
or null (unknown); absent facts are also unknown. Decisions are
`"confirmed"`, `"denied"`, or null. Never populate false merely because a
repository setting could not be retrieved, and never mark a decision confirmed
on the agent's suggestion. For instance, a deletion on a protected branch
requires a separate branch-write confirmation; a workflow-file deletion also
requires explicit workflow-change confirmation even when no state is supplied.

| Requirement state | Meaning |
| --- | --- |
| covered | Known applicable and explicitly confirmed |
| missing | Known applicable and no confirmation |
| unknown | Applicability unresolved, even if confirmed |
| denied | Explicit veto of known or possibly applicable consequence |
| not_applicable | Condition evaluated false |

Report counts describe modeled dimensions, not a confidence score. All
relevant requirements are collected, including multiple requirements for the
same effect. Compound conditions use three-valued AND/OR; a decisive known
false/true can resolve the predicate without guessing other facts.

After the operator resolves the template, opt in to enforcement:

```sh
i2 check examples/cleanup-confirmed.json examples/delete-cache-call.json --conditional-context conditional-context.json
i2 serve --intent examples/cleanup-confirmed.json --conditional-context conditional-context.json
```

In this mode `check` and `guarded_github_call` include
`conditional_coverage` and block unless it is covered **and** all existing
authorization gates pass. Without this flag, behavior is unchanged.
The server snapshots the operator context on startup; call arguments cannot
override it. A template is for one exact call, so a different cleanup path
requires its own context/session. Keep context files in trusted storage; the
digest binds call input, not human identity, repository state, or freshness.
No live GitHub state or downstream configuration is fetched, and facts may
be stale. This is not a substitute for upstream protections and trusted
review. See [research, decision table, and limits](docs/conditional-coverage-research.md).

## Symbolic ambiguity detection

The existing `compare` command compares finite **confirmed** call scopes.
The new offline `ambiguity` command compares two to four **hypothetical**
candidate interpretations over non-enumerated GitHub argument domains:

```sh
python -m pip install -e ".[solver]"
i2 ambiguity-schema
i2 ambiguity examples/ambiguity-cleanup.json
```

For example, one interpretation of cleanup may permit only the `cache`
subtree; another may permit any path except `src`. Z3 searches for a concrete
call one candidate permits and another denies. The report attaches the
existing prospective GitHub effects and separately searches workflow YAML
paths so ordinary file differences cannot hide a workflow-specific one.

Candidate scopes are versioned documents with named `allow` and `deny`
clause lists. Each clause names a modeled operation and explicitly specifies
every non-fixed argument with `eq`, `one_of`, `any`, `prefix`,
`subtree` (path root or descendant), or `range`, as appropriate to its
type. Deny overrides allow. Free-text payloads must be exact literals or
literal lists. Fixed GitHub tool variants are never user-overridable.

The profile supports resource strings up to 256 ASCII characters, I2's
parser-bounded positive integers, and supplied text literals up to 4096 UTF-8
bytes. It is symbolic, not a list of enumerated calls or an unrestricted
proof of all GitHub requests. A solver timeout or invalid witness is
inconclusive, not equivalence; an ambiguity report may have incomplete
queries. The analyzer does not fetch resources, determine human intent,
authorize or execute any request. Witnesses can include supplied sensitive
payloads, so treat output as trusted data.

See [symbolic analysis research, grammar and limitations](docs/symbolic-ambiguity-research.md).

## Intent format and trust boundary

```json
{
  "task": "review_pr",
  "confirmed": {"owner": "example", "repo": "demo", "pullNumber": 7},
  "suggested": {"merge": true}
}
```

The trusted operator or host provides the file after obtaining user confirmation; an agent may supply suggestions, but they are not authority. I2 does not authenticate a human or extract structured intent from natural language. A caller who controls the confirmed file or bypasses the gateway controls the authorization boundary.

Coverage is a count of valid confirmed contract dimensions over required dimensions, **not a probability of understanding the human's intent**. Unknown tasks, unexpected confirmed dimensions, missing fields, invalid values, false write approvals, unmodeled tools, extra tool arguments and argument mismatches block execution. Questions are generated from contract metadata in descending risk order.

### Versioned canonical claims

Legacy `confirmed` / `suggested` documents remain accepted. The optional
version 1 format represents each modeled dimension as a list of typed claims:

```json
{
  "version": 1,
  "task": "review_pr",
  "constraints": {
    "pullNumber": [
      {"state": "confirmed", "value": 7, "provenance": {"source": "operator", "reference": "request-1"}},
      {"state": "confirmed", "value": 9, "provenance": {"source": "operator", "reference": "request-2"}}
    ]
  }
}
```

| Resolved state | Meaning |
| --- | --- |
| confirmed | Exactly one distinct confirmed JSON value and no veto. |
| denied | Explicit dimension veto (or a confirmed false write approval). |
| suggested | Only proposals are available; never authority. |
| unknown | No confirmed value, veto or proposal. |
| conflicting | Distinct confirmed values or a confirmation and veto coexist. No winner is selected. |

Input claims use `confirmed` and `suggested` with a value, or `denied` and
`unknown` without a value. Every claim has a `provenance.source` (operator,
agent, legacy, unspecified) and optional bounded reference. Only operator or
legacy-labelled claims can provide confirmations or vetoes; these labels
are metadata, not authentication. Distinct references are retained.
A veto blocks the dimension as a whole: it does not subtract a value or list
element. A suggestion or unknown observation cannot override a confirmation.
Unlike a conflict, a veto is not a request for clarification.

All confirmed values are checked against their existing task dimension schema,
including values in conflicts; the resolved projection is checked against the
whole task schema. Wrong types, malformed claims and unexpected authoritative
dimensions are invalid (a malformed confirmed value reports the derived
state `invalid`). Claim errors use input JSON Pointers; whole-object errors
use a `/projection` prefix. Extra suggestion-only dimensions are reported but
cannot contribute to coverage. A conflict is derived, never a claim state.
For canonical input, `validate` and `analyze` report resolved states without
echoing claim values or source references. An incomplete or conflicting
intent cannot compile or execute.

```sh
i2 intent-schema
i2 normalize examples/cleanup-confirmed.json
i2 analyze examples/review-conflicting.json
```

`normalize` emits a deterministic, round-trippable JSON document, filling
missing dimensions with unknown claims and retaining distinct provenance
records. Legacy claims use source `legacy` rather than fabricated identity.
Exact duplicate records are collapsed; order of claims and object keys does
not decide authorization. Array value order remains significant.
The envelope schema describes claim structure; the task schemas and validator
enforce task-specific values and authority constraints.

Keep the original signed intent file unchanged; normalization changes the
document digest even if its authorized scope is equivalent. New signed
canonical documents work with existing approval verification. Normalized
documents may contain sensitive arguments and references; store them in
trusted configuration. No authorization is inferred from natural language.

[Research evidence and remaining limitations](docs/canonical-intent-research.md).

## Parser and schema validator

The parser accepts one UTF-8 JSON document, rejects duplicate keys at every
depth (including escaped spellings), malformed/trailing JSON, invalid Unicode,
nonfinite or excessively large numbers, and resource-limit violations. Files
are bounded at 4 MiB, nesting at 64 containers, decoded nodes at 100,000, and
integer magnitude at 128 decimal digits. It performs no automatic correction,
coercion or intent extraction.

The shared validator checks the intent envelope and the whole task schema.
It returns `valid`, `incomplete` (missing confirmed dimensions), or `invalid`
(including wrong types or unknown confirmed fields), plus JSON Pointer error
locations and codes. Unlike the JSON Schema integer type, I2 requires integer
tokens for GitHub identifiers; `7.0`, `"7"` and `true` are not accepted.
Suggestions never satisfy confirmed fields. A valid schema does not authorize
execution: explicit denial, coverage and exact tool-call checks remain separate.

`i2 parse` checks syntax and limits only, `i2 validate` checks structure,
and `i2 analyze` adds intent coverage and authorization constraints.
All three share the parser; validation, analysis and guarded calls share the
validator. The MCP
SDK may already have decoded wire messages; duplicate keys removed elsewhere
cannot be detected retroactively. See [research evidence and design choices](docs/parser-validator-research.md).

## Optional policy and solver integrations

Install the tested local engines (no cloud account required):

```sh
python -m pip install -e ".[integrations]"
i2 compile examples/cleanup-confirmed.json
i2 compare examples/cleanup-confirmed.json examples/cleanup-confirmed.json
i2 check examples/cleanup-confirmed.json examples/delete-cache-call.json --cedar
i2 serve --intent examples/cleanup-confirmed.json --cedar
```

`compile` exports a Cedar policy and its exact authorized calls. `compare`
uses Z3 to return one added and one removed request witness when they exist.
It compares two **covered** intents, not all plausible human interpretations.
The `--cedar` flag requires the real Cedar authorizer in addition to I2's native
gate. `--acs-manifest /trusted/policy.yaml` adds a trusted ACS decision policy
to either `check` or `serve`; see the [local Rego example](examples/acs/repository-policy.yaml).
The sample restricts deletion to the example/demo feature branch (so it blocks
the maintenance-branch cleanup example). Only an unqualified allow is accepted;
I2 does not apply transformations. The compiled export contains the original
call arguments, which may be sensitive; treat it as trusted configuration.
Use separate extras `[solver]`, `[cedar]`, `[acs]`, or `[approval]` if needed.

### Optional signed approval

An external trusted signer may sign the canonical versioned payload with an
Ed25519 key. For a local demonstration only, generate a key outside the agent's
workspace, then sign the exact reviewed intent. The following example creates
an ephemeral demonstration key and expiry; real deployments must provision and
protect their own keys.

```python
import json
import time
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from i2.integrations import approval_payload
from i2.parser import read_json
from i2.policy import canonical

intent = read_json("examples/cleanup-confirmed.json")
key = Ed25519PrivateKey.generate()
expiry = int(time.time()) + 300
# Write these files into an operator-controlled directory in real use.
Path("approval-key.json").write_text(json.dumps(key.public_key().public_bytes_raw().hex()))
Path("approval.json").write_text(json.dumps({
    "expires_at": expiry,
    "signature": key.sign(canonical(approval_payload(intent, expiry))).hex(),
}))
```

```sh
i2 check examples/cleanup-confirmed.json examples/delete-cache-call.json --approval approval.json --approval-key approval-key.json
```

If approval mode is configured, missing/invalid signatures and expired
approvals fail closed. This is local cryptographic verification, not
authenticated human approval, durable replay prevention or a resource-state
oracle. Do not expose trusted intent, keys or manifests to agent writes.

See [integration evidence and limitations](docs/integration-evidence.md).
Run `python -m unittest discover -v` with all integration extras to exercise
the real engines; without extras, optional engine tests are skipped.

## MCP integration

I2 uses the official Python MCP SDK to expose two stdio tools:

- `intent_coverage`: return coverage and clarification questions for the operator's intent snapshot.
- `guarded_github_call`: accept a proposed GitHub tool name and arguments, validate against the snapshot, and optionally forward to a trusted upstream stdio server.

By default the gateway **does not forward any calls**:

```sh
i2 serve --intent examples/cleanup-confirmed.json
```

For a real integration, copy a confirmed intent file outside the agent's writable scope and configure a trusted local GitHub MCP server binary. Example MCP host configuration (adjust absolute paths):

```json
{
  "mcpServers": {
    "i2": {
      "command": "i2",
      "args": ["serve", "--intent", "/trusted/intent.json",
               "--upstream", "/trusted/github-mcp-server", "stdio"]
    }
  }
}
```

Configure the upstream credentials in the trusted environment; do not embed a token in intent files. The gateway forwards only the GitHub-specific environment variables `GITHUB_PERSONAL_ACCESS_TOKEN` and `GITHUB_HOST` in addition to the SDK's default environment. The configured upstream executable is trusted and receives those credentials. Do not expose the raw GitHub server or other write paths to the agent. No live mutation is attempted by the regression tests.

The gateway checks the actual upstream tool input schema before dispatch; schema mismatch or unknown tool blocks. It returns an explicit execution status separate from the authorization decision. A dispatched write is never automatically retried and the same exact write is blocked for the remainder of that gateway process. Restarting it resets the in-memory replay guard. Upstream errors may occur after a side effect; inspect the repository before retrying.

## Design basis and limitations

See [research and design notes](docs/design.md). This project does not claim to solve arbitrary human intention, verify downstream server semantics, guarantee code safety, prove current GitHub state, or prevent bypass through unrelated credentials. Tool schemas can change without changing meanings, or meanings can change without schemas changing. A live upstream contract mismatch is blocked, not automatically translated. Branch protection, least-privilege credentials, and separate trusted review remain necessary. For example, GitHub's path read tool may return a directory when the approved path resolves to a directory; this MVP does not independently verify the resource type or data-flow boundaries.

## Tests

```sh
python -m unittest discover -v
```

The suite validates all ten schemas, removes each required field individually, challenges every modeled tool with argument mutations, exercises the CLI examples, and connects real MCP SDK clients to local mock servers. It does not require GitHub credentials.

### Advanced risk-based clarification

```sh
i2 clarify examples/cleanup-incomplete.json
i2 clarify examples/cleanup-confirmed.json --call examples/delete-cache-call.json
i2 clarify-scopes examples/ambiguity-cleanup.json
```

The offline planner defers write approval until base scope is specified,
asks each shared conditional fact once, compares yes/no applicability
outcomes, and ranks questions by severity and resolution potential.
With a matching exact call, use `--context` to re-plan from operator-supplied
facts. Unknown answers never count as coverage. Scope questions rank verified
symbolic disagreement witnesses by possible/known severity and candidate
separation; payloads are omitted and must be reviewed locally before
answering. Neither command grants authority or applies answers.

Exit codes for `clarify`: 0 covered, 1 invalid, 2 clarification needed or
unsupported, 3 denied/blocked. For `clarify-scopes`: 0 equivalent, 1 invalid,
2 ambiguous, 3 inconclusive. See [research and ranking semantics](docs/risk-clarification-research.md).

### Previously unmodeled constraint discovery

```sh
i2 discovery-schema
i2 discover examples/discovery-merge-base.json
```

Compare independent, intent-labeled observations of one exact call with
complete modeled conditional facts. Detect isolated changes in open-vocabulary
Boolean features that distinguish acceptable from unacceptable observations.
Existing dimension names and explicit aliases are reported separately;
confounded, indistinguishable, incomplete and mixed evidence is exposed.
The sample is a **synthetic** merge-base scenario, not a live incident.
Findings are advisory only; no constraint is installed and no action or state
is verified. Exit codes: 0 only known contrasts, 1 invalid, 2 findings,
3 blocked/inconclusive. See [research and evidence format](docs/constraint-discovery-research.md).

### Intent coverage benchmark

```sh
i2 benchmark --stratum modeled
i2 benchmark --stratum challenge
i2 benchmark
i2 benchmark-schema
```

The versioned offline corpus covers all ten GitHub tasks with 73 independently
labeled synthetic cases. Reports include exact matches, authorization error
rates, missing-dimension precision/recall/F1, and a deliberately weak
tool-name-only baseline. No live tool is executed. The current implementation
passes 67/67 modeled cases and 3/6 challenge cases; the remaining three expose
unobserved repository-state constraints. The full benchmark therefore exits 2
(mismatch/error), while the modeled stratum exits 0; invalid input exits 1.
Supply a custom JSON corpus as an optional argument.
See [research, methodology and limitations](docs/intent-benchmark-research.md).

### Exact-call approval provenance (opt-in v2)

Use the existing `[approval]` extra. `i2 approval-init-store` explicitly
creates a durable replay ledger; `i2 approval-payload` prepares a short-lived
unsigned exact-call payload for independent review and signing. Configure
`check` or `serve` with `--provenance`, `--approval-trust`,
`--approval-store`, `--resource-version` and `--conditional-context`.
The enrolled approver's key must be permitted for the exact task and repository.
Preview never consumes the nonce; the MCP gateway atomically reserves it
after upstream schema validation and before dispatch, including for reads.
`i2 approval-audit STORE NONCE` returns the signed reservation proof, not
proof of a successful GitHub action. No nonce is refunded after reservation.

This opt-in mode is a production-oriented primitive, not a complete identity
provider or live resource-state oracle. Keep the registry, keys, database
and configuration outside agent control; use the same durable local ledger
across restarts. Legacy approvals remain supported but cannot be mixed with
the v2 configuration. See [research, setup and threat model](docs/approval-provenance-research.md).
