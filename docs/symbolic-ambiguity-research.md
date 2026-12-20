# Symbolic consequential ambiguity — research and design

A finite exact-call comparison already exists in I2 (`i2 compare`):
it compiles covered intent to at most 256 requests, compares membership of
those enumerated requests via Z3, and rechecks witnesses with native
authorization. This PR does not modify that engine. It analyzes a separate
hypothetical-scope language over the existing GitHub MCP operation variants.
The user or host must supply alternatives; it does not infer them from
natural language or grant any permissions.

## Primary evidence and non-overlap

| Organization / project | Primary evidence | Implication for I2 |
| --- | --- | --- |
| Amazon Web Services | [IAM Access Analyzer CheckNoNewAccess](https://docs.aws.amazon.com/access-analyzer/latest/APIReference/API_CheckNoNewAccess.html) | Comparative permission analysis already exists for IAM. A single additional permitted request is sufficient to witness expansion. I2 does not analyze IAM policies. |
| Cedar project | [Symbolic Cedar Compiler](https://github.com/cedar-policy/cedar/blob/main/cedar-policy-symcc/README.md) | SymCC already checks implication, disjointness and equivalence and can produce counterexamples. I2's native Cedar digest-list policy stays untouched; this PR adapts symbolic analysis to hypothetical GitHub tool arguments, not a replacement compiler. |
| Microsoft Research | [Z3 regular-expression theory](https://microsoft.github.io/z3guide/docs/theories/Regular%20Expressions/) | Reuse the existing pinned SMT solver for string languages, prefix conditions and integers instead of implementing a solver. |
| SMT-LIB initiative | [String and regex theory](https://smt-lib.org/theories-UnicodeStrings.shtml) | Keep the modeled predicates in an explicit string/integer fragment; do not claim a generic JSON Schema or unrestricted logic translator. |
| cvc5 project | [String rewrite verification](https://cvc5.github.io/blog/2026/10/14/isabelle-rewrite-string-verification.html) | String theory and solver correctness are distinct from policy encoding. I2 independently validates concrete witnesses; it does not independently prove UNSAT certificates or integrate cvc5. |
| IBM Research | [jsonsubschema](https://github.com/IBM/jsonsubschema) | Schema containment is existing work. I2 uses the current operation domains and compares proposed permission predicates, not arbitrary evolving schemas. |
| NIST | [SP 800-192: verification and test methods for access control](https://csrc.nist.gov/pubs/sp/800/192/final) | Test conformance between policy specification and implementation; use a separate concrete interpreter and native contract validation for SAT witnesses. |
| Google Cloud | [IAM Policy Simulator](https://docs.cloud.google.com/policy-intelligence/docs/iam-simulator-overview) | Observed access-log simulation and symbolic scope checking differ: a policy difference can concern an unobserved request. I2 uses no log replay or live state. |
| Open Policy Agent (CNCF) | [Partial evaluation](https://www.openpolicyagent.org/blog/partial-evaluation-162750eaf422) | Unknown request inputs can remain symbolic; do not need to enumerate actual requests before studying a policy. I2 does not interpret Rego. |
| Alloy project | [Analyzer vs theorem provers](https://alloytools.org/faq/how_does_the_alloy_analyzer_differ_from_theorem_provers.html) | Be explicit about scope and bounded guarantees; a counterexample is concrete evidence, not a claim that every possible system behavior was explored. |
| JSON Schema project | [Numeric types](https://json-schema.org/understanding-json-schema/reference/numeric), [string constraints](https://json-schema.org/understanding-json-schema/reference/string) | Reuse the existing strict validator (I2 deliberately rejects floating representations for integer IDs) and reject unsupported field schema translations. |
| OASIS | [XACML 3.0 deny-overrides combining](https://docs.oasis-open.org/xacml/3.0/xacml-3.0-core-spec-en.pdf#page=144) | Explicit deny exceptions override matching permits; I2's simple two-valued predicate combination is not XACML with its indeterminate/obligation semantics. |
| GitHub | [Repository contents API](https://docs.github.com/en/rest/repos/contents), [Workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax) | Path-specific operations have distinct consequences; analyze direct workflow YAML paths separately from other paths so a generic file counterexample cannot hide a workflow difference. |
| OpenFGA project | [Dynamic conditions](https://openfga.dev/blog/dynamic-abac-expressions-announcement) | Resource-sensitive tool authorization and contextual conditions are already researched/implemented; I2's diagnostic hypothetical scopes are not a new runtime permission model or CEL implementation. |

[Progent](https://arxiv.org/abs/2504.11703) already describes fine-grained
privilege policies over agent tool calls, including dynamically generated and
updated policies. [Casbin's policy effects](https://casbin.org/docs/syntax-for-models/)
and Cedar already implement rule-combination semantics. These related systems
are not gaps that I2 should recreate. The bounded contribution here is
comparing multiple *explicit candidate scopes* for I2's own nine existing MCP
operation variants, emitting concrete effect-linked disagreement witnesses.
No universal novelty, formal verification of the I2 encoding, or complete
coverage of the literature is claimed.

## Modeled semantics

A version-1 document contains two to four uniquely identified candidates.
Each has an `allow` union and a `deny` union of up to sixteen clauses each.
A clause names one operation (the PR #5 effect catalog ID) and describes all
its non-fixed fields. Fixed method/state arguments are determined by the
operation, not supplied as predicates. Cleanup and single-file deletion share
`delete_file`; no separate local Git or cleanup operation is introduced.
Missing fields are invalid, not implicit wildcards. Empty allow is empty
permission, and deny alone never grants anything.

| Predicate | Meaning |
| --- | --- |
| `{"eq": value}` | Exact typed value |
| `{"one_of": [values]}` | Nonempty union of up to sixteen exact typed literals |
| `{"any": true}` | Explicit whole modeled field domain, except payloads |
| `{"prefix": "feature/"}` | Literal case-sensitive string prefix; no glob/regex interpretation |
| `{"subtree": "cache"}` | Path exactly equal to `cache` or starting with `cache/`; does not include `cache2` |
| `{"range": {"min": 1, "max": 100}}` | Inclusive integer interval; either endpoint may be omitted within the numeric profile |

Prefix accepts ASCII path/identifier characters; impossible prefixes can
denote an empty set and are not interpreted as policy errors. Subtree roots
must be valid paths in the existing contract. Deny-overrides within a candidate:

```text
P_i(x) = (OR allow clauses_i(x)) AND NOT (OR deny clauses_i(x))
```

For every operation with an allow clause, for each candidate containing an
allow clause for that operation, query:

```text
D_operation(x) AND partition(x)
AND P_i(x) AND (OR over j != i: NOT P_j(x))
```

The solver operates over field variables, not indexes of enumerated MCP
requests. The string domains use manually translated, explicitly recognized
existing identifier, branch, ref, path, and SHA patterns, with a maximum
resource string length of 256 ASCII characters. Paths are slash-separated
nonempty segments excluding dot and dot-dot; this is I2's lexical contract,
not symlink resolution or Git's complete validity rules. Integers range from
1 through I2's parser maximum (128 decimal digits), not just known PR IDs.
Enums are explicit finite values. Existing strict validators reject invalid
literals and booleans/floats in numeric fields; a new or changed unsupported
field schema fails validation rather than being translated approximately.

Free-text fields (title, body, content, commit message) must use exact literals
or exact literal lists, each at most 4096 UTF-8 bytes. They are represented by
finite indexes of supplied literals, preserving Unicode/escape sequences
exactly; all other payloads are denied by every candidate for that operation.
The symbolic profile is deliberately a **bounded but non-enumerated**
fragment, so we do not claim to compare arbitrary-length strings, all GitHub
IDs accepted by the service, arbitrary glob/regex programs, arbitrary JSON
Schema or every I2 contract-valid request longer than the profile limits.
The existing parser also enforces its input size, depth, node and numeric
limits. There is no new network dependency.

Delete and update are partitioned into workflow definition paths (direct
`.github/workflows/*.yml` / `*.yaml` using the existing lexical definition)
and all other modeled paths. Other operations use one partition. This yields
separate witnesses when supported path domains admit both types. A candidate
with no allow clause for an operation cannot witness that direction; operations
omitted from all allow clauses are denied by all candidates.

## Result and verification semantics

- `ambiguous`: at least one SAT witness was decoded, checked by the independent
  Python predicate interpreter and independently accepted by PR #5's strict
  effect analyzer. The witness includes membership for every candidate and an
  existing prospective effect report, not new risk scoring or execution.
- `equivalent`: every relevant disagreement query was UNSAT (or no candidate
  grants any operation). This is equivalence **only in the declared symbolic
  fragment** and assumes the encoding and solver are correct.
- `inconclusive`: no valid disagreement was found and at least one query was
  unknown (e.g. solver timeout, exhausted budget or failed model validation).
  When a valid witness and unknown queries coexist, status is ambiguous with
  `complete: false`; known disagreements are not discarded.

The engine returns one witness for each satisfiable candidate/operation/
partition direction, not every possible action, minimal witness, or full
pairwise matrix for three or four alternatives. A witness's other candidate
memberships are evaluated concretely. It need not name the most realistic
path or a currently existing resource. Workflow detection is lexical and
may miss configuration changes elsewhere; merge changed paths remain unknown
as in PR #5. No state, branches, issue existence, current permissions, actual
deployment behavior or service semantics are verified. No workflow or request
is executed.

Queries have a 2.5-second solver timeout and a 15-second shared solver budget;
the latter does not bound all Python validation/compilation/reporting time.
Do not equate a timeout with equivalence. Model validation detects SAT
translation/decoding errors it encounters, but does not independently prove all
UNSAT answers. Tests cross-check sample regex domains against the existing
validator and exercise equivalence, differences, negative controls, Unicode
payloads, workflow partitions, budget exhaustion and malformed input.

## Trust boundary and scope

Hypothetical scope files are **not** canonical or legacy intent documents,
approval evidence, signed authorization policies, or additional MCP tools.
Nothing in this PR can widen the native confirmed intent. The existing
`compile_scope`, `compare_scopes`, policy compiler, conditional coverage,
effect analysis, MCP runtime and approval guards remain unchanged.
I2 does not automatically send concrete witnesses to tools. Witness JSON may
contain supplied exact text payloads or repository selectors; protect it as
sensitive configuration. This analysis doesn't bind facts, authenticate human
decisions, guess unstated interpretations, discover missing dimensions, or
prove arbitrary human-intent alignment. It is a foundation for future
clarification and discovery work, not those features.
