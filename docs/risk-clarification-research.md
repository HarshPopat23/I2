# Risk-based clarification: evidence, behavior and boundaries

I2 already sorts missing dimension questions by severity (PR #1/#4),
models direct and possible effects (PR #5), emits conditional fact and
confirmation questions (PR #6), and locates scope disagreements (PR #7).
PR #8 adds an offline **question planner** on top of these reports. It
does not modify contracts, existing analyzers, solver, approval or MCP
execution, or introduce another approval framework.

## Primary evidence and design decisions

| Organization / project | Primary source | Implication for I2 |
| --- | --- | --- |
| Amazon Web Services | [Bedrock user confirmation](https://docs.aws.amazon.com/bedrock/latest/userguide/agents-userconfirmation.html) | Distinguish confirmation of a specific action from eliciting missing information; use existing approvals rather than inventing execution control. |
| OpenAI | [Agents SDK human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/) | Interruptions and approval/rejection/resumption already exist; I2 emits advisory questions, not a run-state manager. |
| LangChain | [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | Human review can happen before execution. I2 does not create an interrupt or resume API. |
| Google | [Decision forests: information gain](https://developers.google.com/machine-learning/glossary/df) and [agentic system patterns](https://docs.cloud.google.com/architecture/choose-design-pattern-agentic-ai-system) | Partition alternatives to measure question usefulness, but avoid entropy or expected gain without justified probabilities. |
| Microsoft | [Agent Framework tool approval](https://learn.microsoft.com/en-us/agent-framework/agents/tools/tool-approval) | Consequential tools can require approval and the host collects decisions; I2 separates planning from the host's approval authority. |
| NIST | [AI RMF 1.0](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf) | Prioritize context-dependent high-consequence risks; severity alone is not likelihood or calibrated risk. |
| OWASP | [Excessive Agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/) | Ambiguous model outputs can drive unwanted actions, so a clarification result cannot replace least privilege or native checks. |
| Anthropic | [Claude Code permissions](https://code.claude.com/docs/en/permissions) | Fine-grained allow/ask/deny rules already exist; do not reopen vetoes or turn questions into permissions. |
| GitHub | [Protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) | Branch protection can alter permitted operations; ask for facts rather than assume repository settings. |
| Pydantic | [Deferred tools](https://ai.pydantic.dev/deferred-tools/) | External execution and approval deferral are established; no new agent orchestrator is needed. |
| Model Context Protocol | [Elicitation specification](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation) | Explicit decline and cancel/unknown are important. This CLI emits structured advisory questions; it does not implement MCP elicitation or solicit sensitive values. |

Closely related work: [SAGE-Agent / ClarifyBench](https://arxiv.org/abs/2511.08798)
models clarification of tool parameters with expected value of information
and aspect costs; [Uncertainty-Aware Clarification](https://proceedings.mlr.press/v306/deng26l.html)
trains clarification using information gain in a Bayesian task environment.
Therefore question ranking and information gain are **not new research**.
I2's narrow contribution is deterministic risk-first prioritization using
its existing GitHub effect/conditional coverage contracts and concrete
symbolic permission witnesses. No comparative performance claim is made.

## Exact-call question planning

`i2 clarify INTENT [--call CALL] [--context CONTEXT]` uses the current
strict JSON parser. It does not accept caller-supplied scores or reports.
Invalid/denied intent, unsupported calls, task mismatches and invalid,
stale or denied conditional contexts stop planning. Base scope questions
come first; write approval is listed in deferred_dimensions until all other
base questions are resolved. An incomplete intent never obtains conditional
questions about a proposed call. Only a covered intent and a matching native
exact-call check can enter the conditional phase. Native scope comparison
is flagged separately from runtime authorization; no approval or runtime
guard is bypassed or invoked.

A shared unknown fact is asked only once. For each fact, evaluate both
Boolean answers through PR #6 on copies of the call-bound context. Count
previously unknown applicable requirements whose applicability becomes
known, by critical/high/medium/low severity (whether true or false). The
report also shows newly required confirmations and remaining missing and
unknown counts. A third, unknown answer leaves all counts unchanged.
Resolving applicability is NOT resolving approval: a yes answer can reveal
a new requirement to approve a consequence.

Each question has ordinal risk = highest affected severity. Within a
severity tier, compare the lexicographically worst of the two Boolean
resolution vectors, then their componentwise sum, maximizing both
lexicographically in severity order. Prefer facts on an exact score tie,
then stable question ID. A direct intent or confirmation question is one
constraint decision under a decisive valid answer and its sum is twice
that unit; these are ranking conventions, not two actual observed outcomes.
The score assumes decisive valid answers: unknown, decline or invalid
input does not confer approval or guarantee progress. No numeric probability,
time-cost model, optimal decision tree or learned scoring is claimed.

For example, on a merge, the fact target_is_default_branch contributes
both to protection and linked-issue closure; no duplicate question is
needed. A negative answer can resolve linked-issue applicability while
a positive answer can resolve protected/default branch applicability.
Re-run after the operator updates their trusted context. No answer is
applied by I2, and a stale context is rejected using the existing digest.

## Symbolic scope question planning

`i2 clarify-scopes CANDIDATES` invokes PR #7 directly. It accepts the
same strict hypothetical schema, not a user-provided analysis report.
Deduplicate witnesses by exact call digest. Derive the highest possible
risk and highest known-applicable risk from PR #6; unknown conditional
effects remain potentially consequential. Among witnesses of equal possible
severity, prefer known applicable higher severity, then maximize
min(number permitting, number prohibiting) and the product of those counts.
These are the minimum number of candidate interpretations eliminated by a
decisive binary answer (assuming the true interpretation is among the
supplied candidates) and number of separated unordered pairs. They are not
a probability, exhaustive pair matrix, or proof that a user accepts the
remaining candidates. Neither/unknown is an explicit option and rules out
nothing. Solver unknowns remain in the report's complete and query_counts
fields, even when some questions are available.

Target resource identifiers are shown; free-text arguments are omitted.
The digest is an identifier, not confidentiality protection or authentication.
Review exact witness arguments locally via the original candidates and
`i2 ambiguity` before answering; a fresh solver run may choose a different
witness, so compare digests and never approve a mismatched example. The
scope output is diagnostic, not an approval form. It is not sufficient
to review omitted text on its own. No free-text payload is echoed by the
clarification planner; resource identifiers still may be sensitive.

## Boundaries

No natural-language intent extraction, discovery of previously unmodeled
constraints, calibrated likelihoods, automatic user answers, identity
authentication, persistent approval, actual GitHub state or execution.
Scores are only as good as modeled effects and supplied facts. The symbolic
fragment and solver timeouts remain exactly those of PR #7. Existing
`analyze`, `conditional`, `ambiguity`, `check` and `serve` are unchanged.
