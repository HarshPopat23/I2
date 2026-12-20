# Reusable integrations: evidence and scope

Reviewed 2026-12-21. I2 retains its strict parser, JSON Schema validator, ten
GitHub task contracts, and Python MCP gateway. Optional engines are additional
restrictions; the native gate remains necessary. None of the engines below can
prove that a confirmed intent captures every unstated user expectation.

| Component | Primary evidence | Decision and limit |
| --- | --- | --- |
| JSON parser | [Python json](https://docs.python.org/3/library/json.html) | Already reused; no second parser or Jiter/simdjson dependency. |
| Parser security | [Prior research matrix](parser-validator-research.md) | Existing duplicate-key, byte, depth and node limits retained. |
| Schema validator | [JSON Schema 2020-12](https://json-schema.org/draft/2020-12), [python-jsonschema](https://python-jsonschema.readthedocs.io/) | Already reused; no duplicate validator. |
| Intent representation | [AutoCedar](https://arxiv.org/abs/2607.03656), [Progent](https://arxiv.org/abs/2504.11703) | Research on policy synthesis and privileges; existing confirmed/suggested syntax retained. Full provenance/conflicts model deferred. |
| Domain specifications | [GIST-CMTF](https://arxiv.org/abs/2606.16813), [GitHub MCP server](https://github.com/github/github-mcp-server) | Existing I2 catalog retained. Goal inference is not an independently verified GitHub effect catalog. |
| Conditional coverage | [JSON Schema conditionals](https://json-schema.org/understanding-json-schema/reference/conditionals) | Existing library supports conditional schemas; state-dependent coverage rules are I2-specific and not introduced here. |
| Tool effects | [MCP annotations](https://modelcontextprotocol.io/specification/2025-11-25/schema), [CaMeL](https://github.com/google-research/camel-prompt-injection), [ActGov](https://arxiv.org/abs/2609.24446) | Hints are not trusted effect guarantees; CaMeL explicitly describes its interpreter as research. No dependency or automatic effects claim. |
| Consequential ambiguity | [GIST-CMTF](https://arxiv.org/abs/2606.16813), [SAGE-Agent](https://arxiv.org/abs/2511.08798) | Compare two complete candidate scopes now, not infer candidates or discover missing dimensions. |
| Counterexamples | [Z3 Python guide](https://microsoft.github.io/z3guide/programming/Z3%20Python%20-%20Readonly/Introduction/), [Cedar SymCC](https://github.com/cedar-policy/cedar/tree/main/cedar-policy-symcc) | Real Z3 4.13.3 solver over bounded exact call membership; SymCC handles broader Cedar properties but is not integrated. |
| Authorization compilation | [Cedar](https://github.com/cedar-policy/cedar), [cedarpy](https://github.com/k9securityio/cedar-py), [Cedar for Agents](https://github.com/cedar-policy/cedar-for-agents) | Compile exact confirmed call digests; evaluate in cedarpy 4.12.2. Not a general natural language policy generator. Cedar for Agents maps tool schemas; I2 uses its own contracts. |
| Runtime authorization | [Microsoft AGT ACS docs](https://github.com/microsoft/agent-governance-toolkit/blob/main/docs/packages/agent-control-specification.md), [ACS runtime](https://github.com/responsibleai/agent-control-spec), [AWS AgentCore policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html), [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | Real upstream ACS 0.4.0b2 (prerelease) and agent-hooks 0.1.0b3 pre-tool adapter, optional operator policy. No AWS deployed service or full AGT SDK. |
| Approval provenance | [Ed25519 cryptography API](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/), [RFC 8032](https://www.rfc-editor.org/rfc/rfc8032) | Use real Ed25519 signature verification of versioned scope, intent and contract hashes plus expiry. No identity provider, durable replay protection or comprehensive resource-version binding. |
| Unmodeled dimension discovery | [GIST-CMTF](https://arxiv.org/abs/2606.16813), [UserToolBench](https://arxiv.org/abs/2608.10042) | Research; not implemented. |
| Coverage benchmark | [ClarifyBench](https://arxiv.org/abs/2511.08798), [MuddleBench](https://arxiv.org/abs/2612.05041) | Research benchmarks with different evaluation objectives; I2 adds programmatic boundary regressions, not a validated benchmark corpus. |

The cited papers are evidence of related approaches, not evidence that their code
is a drop-in package or that I2 is novel. No code from them is copied. The
ActGov link was identifiable from search metadata, but its full primary content
was not retrievable during this review; no technical integration relies on it.

## Operational limits

- Scope compilation refuses incomplete, denied or invalid intent. It supports
  at most 256 calls / 8 MiB of canonical call data. Z3 compares this finite
  domain, not all possible GitHub operations or all interpretations. Unknown
  solver results are errors, never treated as equivalent.
- Cedar policies match SHA-256 digests of canonical tool names and typed JSON
  arguments produced by the trusted gateway. The principal and resource labels
  are local constants, not authenticated principals or GitHub resources.
  This is a digest-based allowlist, not a formal proof of semantic effects.
  The exported policy is meaningful only with the same trusted digest mapping.
- ACS requires an operator-controlled manifest and policy files (not writable by
  the agent). ACS warnings, transforms, errors, and approval-required denies
  block rather than mutate or automatically approve calls. I2 intercepts only
  pre-tool calls; it is not a full lifecycle Agent Hooks host. ACS is prerelease;
  the exact version is pinned. The sample policy is a local Rego example.
- Optional approval verifies an externally signed payload against an operator
  configured public key, not a claim supplied by the agent. The signer must
  independently review the intent. The expiry is checked on each accepted
  request and again before dispatch. It cannot prevent a remote operation
  continuing after expiry or replay across gateway restarts. It binds resource
  versions only where current contracts include them (e.g. merge head SHA,
  update blob SHA); branch refs and file deletion can still change before use.
- Native intent checks, trusted upstream schema validation and process-local
  write replay handling remain in effect. No live GitHub write or cloud service
  is required for verification. No paid API is introduced.
