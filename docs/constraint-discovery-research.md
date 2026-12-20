# Previously unmodeled constraint discovery: evidence and semantics

I2's earlier releases examine known dimensions, prospective tool effects,
conditional requirements, supplied candidate scopes and clarification ranking.
They cannot infer a dimension that is absent from the contract. PR #9 is a
bounded, offline **candidate discovery** experiment from independently
described, intent-labeled observations; it does not introduce a new runtime
guard, mutate schemas, or claim automatic discovery of facts not supplied.

## Evidence and relation to existing work

| Organization / project | Primary source | Implication for I2 |
| --- | --- | --- |
| GitHub | [Pull request REST API](https://docs.github.com/en/rest/pulls/pulls), [keeping a PR in sync](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/keeping-your-pull-request-in-sync-with-the-base-branch) | The merge SHA parameter checks the PR head; the base can change. A separate reviewed-base constraint may matter to a user's intention. |
| University of Washington (Daikon) | [Dynamic invariant detector](https://plse.cs.washington.edu/daikon/) | Observation-based specification mining already exists. Treat sampled relationships as hypotheses, not universal invariants. |
| NIST | [SP 800-192](https://csrc.nist.gov/pubs/sp/800/192/final) | Incomplete access control models need conformance testing; distinguish model adequacy from successful policy enforcement. |
| AWS | [IAM Access Analyzer policy generation](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-policy-generation.html) | Historical activity can inform proposals but has known observation coverage limitations; do not install learned permissions. |
| OpenAI | [Evaluate agent workflows](https://developers.openai.com/api/docs/guides/agent-evals) | Failure traces and repeatable evaluations are useful evidence; compare matched calls rather than only final answers. |
| LangChain | [LangSmith online evaluation](https://docs.langchain.com/langsmith/online-evaluations-llm-as-judge) | Production trace feedback and judgments are established; I2 consumes externally labeled observations, not a new grader. |
| Microsoft | [Workload threat analysis](https://learn.microsoft.com/en-us/power-platform/well-architected/security/threat-model) | Independently identify security requirements and validate mitigations; keep the evidence vocabulary separate from the contract. |
| OWASP | [Excessive agency](https://genai.owasp.org/llm2026/llm032026-excessive-agency/) | Ambiguity and excessive authority can result in undesired actions despite valid tool calls; distinguish acceptability from tool success. |
| Model Context Protocol | [Tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) | Tool metadata and human control are useful, not guarantees of tool semantics; do not trust tool output as an authorization label. |
| JSON Schema | [Additional properties](https://tour.json-schema.org/content/03-Objects/02-Additional-Properties) | Validate a closed evidence envelope with bounded open feature vocabulary; do not loosen the existing intent schemas. |
| Google Cloud | [Gen AI evaluation](https://docs.cloud.google.com/gemini/platform/models/evaluation) | External evaluation data and metrics are useful but a label is not a proof; local evidence only, no hosted dependency. |
| Anthropic | [Define success and develop tests](https://platform.claude.com/docs/en/test-and-evaluate/develop-tests) | Define success criteria and negative cases before claiming behavior is acceptable; synthetic tests remain synthetic. |
| pytest project | [Parametrization](https://docs.pytest.org/en/stable/how-to/parametrize.html) | Vary inputs systematically and compare controlled cases; reuse I2's existing unittest suite rather than add a framework. |

The closest overlap is [ActGov](https://arxiv.org/abs/2609.24446), which
describes constructing and refining policies from tool specifications,
benign tasks and failure traces with SMT-based checking. Daikon already
mines likely invariants from observations, and [GIST-CMTF](https://arxiv.org/abs/2606.16813)
addresses ambiguity in predicted symbolic goals. [UserToolBench](https://arxiv.org/abs/2608.10042)
evaluates missing-constraint inference and personalization under incomplete
information. This PR does not claim these general problems are unexplored
or implement those systems. Its narrow contribution is a contrastive
diagnostic against I2's independently maintained GitHub contracts and
conditional model, with conservative output and no policy installation.

## Example: the reviewed base commit

GitHub's merge endpoint accepts a head SHA condition. I2 already requires
expectedHeadSha and can model default/protected branches, workflow changes,
automation and other consequences. It does not require a particular reviewed
base commit. A user may intend to merge only against the base they reviewed.
The exact same tool arguments and modeled facts may be acceptable before
the base moves, but unacceptable afterward, even with the same head SHA.
This is a hypothetical user requirement; branch protections or merge queues
may impose further constraints in a real repo. No GitHub vulnerability,
incident, actual merge, or claim about every user's intent is asserted.

The fixture `examples/discovery-merge-base.json` contains two **synthetic**
observations labeled acceptable/unacceptable with the same exact call, same
native conditional facts and decisions, and varying
base_matches_reviewed_commit. The algorithm has no special case for this
name: the fixture supplies the independent Boolean feature, and discovery
finds the contrasting relation. The output points to both observation IDs
and their evidence kind/reference for review. A maintainer must formally
define, validate, and integrate any actual new constraint.

## Evidence format and matching

`i2 discovery-schema` prints the versioned JSON Schema. `i2 discover FILE`
uses I2's strict JSON parser. Supply one structured intent, one exact MCP
call, and 2–64 uniquely identified observations. Each observation records
a labeled outcome (acceptable, unacceptable, unknown), evidence kind
(synthetic, operator_labeled, recorded_trace) and a short opaque reference,
an exact-call conditional context, and 1–32 named Boolean or null features.
The union of feature names is bounded to 32. References are local labels,
not URLs or authenticated provenance. They should not contain secrets.
The labels mean acceptability relative to the **same** independently
specified user intention, not success/failure of an API. All labels,
facts, and independent features are supplied on trust; I2 fetches no data.

Known identifier inventory is the union of existing task dimensions,
conditional dimensions and facts, including names used in other tasks.
Optional aliases map feature identifiers to existing names; invalid aliases
are rejected. Names alone cannot decide semantic equivalence: synonymous
concepts without declared aliases may be reported as candidates, and a
name used elsewhere may be conservatively suppressed. Effect signals and
explicit effect unknowns are annotated separately when named exactly;
they are not necessarily enforced constraints.

The native exact-call check must allow the supplied intent/call in the
modeled contract. Each eligible observation must have covered conditional
intent, all applicable modeled facts explicitly true or false, consistent
same-named/aliased modeled fact values, a non-unknown outcome and a complete
independent feature vector. Absent conditional decisions normalize to null.
Exclude other observations with reasons (including stale context);
no excluded observation can support or refute a finding. Counts of
contrasts refer to unique normalized (context, vector, outcome) records,
not independent trials: duplicates retain a representative and are listed.
Opposite outcomes for the same vector are NOT deduplicated.

For each pair of eligible observations with opposing labels:

- Different native conditional contexts: context_mismatch, no inference.
- Same context, no independent feature differs: indistinguishable, evidence
  that measured features cannot explain the labels.
- Same context, multiple features differ: confounded, no isolated inference.
- Same context, exactly one feature differs: isolated contrast. If that
  feature is already named or mapped by alias, report known_contrasts
  rather than a new finding. Otherwise report the contrasting acceptable
  value and evidence references.

Each candidate direction is checked against all eligible records. An
acceptable record at the opposite value or an unacceptable record at
the proposed value is contrary evidence. Both directions, or any contrary
record, produce mixed_evidence; a rejected record at the proposed value
may simply mean another constraint is required. Only a direction without
contrary eligible records is consistent_in_eligible_sample, not proven
necessary, sufficient, or causal. Counts are exact within the bounded
sample; up to five representative examples per bucket keep output bounded.
Unmeasured variables can confound even a single-feature contrast; equal
recorded contexts do not imply equal real environments.

## Limits and safety

No automatic natural-language extraction, feature invention, causal
inference, calibrated confidence, statistical independence, live state,
authenticated labels, or exhaustive discovery. This method only proposes
relationships among independently supplied features and labels. It is
not a benchmark of real-world discovery accuracy; fixtures are constructed
regression controls. The report never grants authorization, updates intent,
writes a contract, or changes the MCP runtime. It omits call/intent payloads,
context values and raw trace text; feature names and evidence IDs remain
visible and may themselves be sensitive. The call digest identifies the
experiment, not an authorization token or secrecy mechanism.

Exit codes: 0 only named isolated contrasts and no unexplained/excluded
contrasts; 1 malformed input; 2 candidate findings (including mixed
evidence); 3 blocked or inconclusive. No-candidate or inconclusive results
do not prove complete intent coverage. Any excluded records or residual
contrasts remain visible alongside findings.
