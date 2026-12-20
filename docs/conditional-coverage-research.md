# Conditional intent coverage — evidence, rules and boundaries

PR #5 models prospective effects without asserting that they occur. This
change asks a different question: given a specific proposal, its modeled
effects, and an operator-supplied snapshot of relevant facts, which additional
intent decisions are needed? The result is not a proof of real repository
state or the completeness of human intent.

## Primary evidence and design implications

These sources show established techniques and genuine state-sensitive behavior.
They are not claims that I2 is the first conditional policy or coverage system.
No listed service is needed at runtime.

| Organization / project | Primary evidence | Design decision |
| --- | --- | --- |
| JSON Schema | [Conditional validation](https://json-schema.org/understanding-json-schema/reference/conditionals) | Reuse Draft 2020-12 for the context's structural validation; conditional applicability is a distinct semantic question. |
| OASIS | [XACML missing attributes and decisions](https://docs.oasis-open.org/xacml/1.0/oasis-xacml-1.0.pdf#page=76) | Distinguish indeterminate conditions from not-applicable conditions; missing state is not false. |
| NIST | [SP 800-162 ABAC](https://csrc.nist.gov/pubs/sp/800/162/upd2/final) | Separate request attributes and environmental conditions from intent decisions; trust the attribute provider, not agent claims. |
| Open Policy Agent (CNCF) | [Undefined decisions and failure modes](https://www.openpolicyagent.org/docs/operations), [default keyword](https://www.openpolicyagent.org/docs/policy-reference/keywords/default) | An undefined policy result is not an allow. Explicitly block incomplete conditional coverage when opted in. |
| Amazon Web Services | [IAM condition operators](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_elements_condition_operators.html) | Conditions have explicit missing-key semantics; do not rely on a permissive missing-key default. |
| Google Cloud | [IAM Conditions](https://docs.cloud.google.com/iam/docs/conditions-overview) | Evaluate predicates against contextual attributes, with boolean composition; I2 adds explicit unknown as an analytical state. |
| Microsoft | [Azure Policy rule structure](https://learn.microsoft.com/en-gb/azure/governance/policy/concepts/definition-structure-policy-rule) | Keep condition predicates separate from consequences and collect relevant requirements. |
| GitHub | [Protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches), [deployment environments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments), [linked issues](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue) | Branch protections, deployment configuration and default-branch issue closure depend on repository state, not a branch name guessed by a model. |
| HashiCorp | [Terraform and Sentinel](https://developer.hashicorp.com/sentinel/docs/terraform) | Separate prospective checks from execution; unlike Terraform planning, I2 does not fetch infrastructure state or calculate a deployment plan. |
| Kubernetes | [ValidatingAdmissionPolicy](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/) | Separate match conditions from validations and define failure behavior explicitly. I2 does not implement CEL or Kubernetes admission. |
| Kyverno | [Policy preconditions](https://release-1-18-0.kyverno.io/docs/policy-types/cluster-policy/preconditions/) | Context and additional preconditions can narrow rule applicability beyond an operation type. I2 does not implement dynamic API lookup or policy mutation. |
| GitLab | [Protected environments](https://docs.gitlab.com/ci/environments/protected_environments/) | Deployment authorization can depend on project/environment configuration external to a GitHub action. Do not infer production from the branch name. |
| Camunda | [DMN decision table hit policies](https://docs.camunda.io/docs/8.8/components/modeler/dmn/decision-table-hit-policy/) | Collect all applicable requirements rather than choosing a first matching rule. I2 is not a generic DMN engine. |
| W3C | [SHACL logical constraint components](https://www.w3.org/TR/shacl/#LogicalConstraintComponents) | Conjunction/disjunction must not depend on input order; validate outcomes rather than executing user-defined predicate code. |

Cedar's [attribute presence operator](https://docs.cedarpolicy.com/policies/syntax-operators.html)
also illustrates the need to handle missing data explicitly. I2 already
integrates Cedar for authorization; no new Cedar compiler is added.

## Decision table

Inputs are the effect IDs emitted by the existing `i2.effects` implementation,
plus a fixed vocabulary of boolean observations. The rules are finite,
independently authored and keyed by consequence rather than intent task alone.

| Requirement ID | Relevant operation/effect and condition | Rationale |
| --- | --- | --- |
| `sensitive_data_read` | Read path or PR diff; data is sensitive | Reading is not necessarily harmless; exact return contents depend on resource state. |
| `expanded_path_read` | Path resolves to directory or symlink | [Contents API](https://docs.github.com/en/rest/repos/contents) describes multiple resource kinds; a literal path is not a file-type assertion. |
| `github_actions_execution` | Matching Actions workflow may run | [Workflow triggers](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow) depend on event and credential conditions. |
| `external_automation` | Matching connected integration may run | Existing effect research documents external CI and deployment subscribers. |
| `production_deployment` | Production deployment may occur through configured automation | Environment is a separate fact, not inferred from `main` or other branch strings. |
| `protected_or_default_branch_write` | Branch ref creation/write; default **OR** protected target | [Branch protection API](https://docs.github.com/en/rest/branches/branch-protection) and [rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets) can cover creation as well as updates; repository state requires actual evidence. |
| `head_branch_deletion` | Merge can automatically delete head branch | [Automatic branch deletion](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-the-automatic-deletion-of-branches) depends on settings, permissions and rules, including the fork. |
| `linked_issue_closure` | Merge targets default branch **AND** qualifying closing links exist | GitHub's linked-issue semantics distinguish target branches and link types. |
| `workflow_file_change` | Exact update/delete path flagged by PR #5 as workflow YAML | Requires explicit decision without waiting for a separate fact (the path is known). |
| `merge_workflow_change` | Merge changes workflow definitions | Changed paths are not known from the PR number or expected head SHA alone. |
| `partial_git_objects` | Delete operation can create Git objects before ref update | The pinned MCP source in PR #5 shows a tree/commit/ref sequence; this risk needs acknowledgement even if the eventual outcome is failure. |
| `notifications` | Operation may notify other users | [Issue comments API](https://docs.github.com/en/rest/issues/comments) documents notification side effects. |
| `public_text_publication` | Issue/comment text is published and repository public | Visibility changes the audience; explicit public publication decision is separate from approving the exact text. |
| `pull_request_comment` | Comment target is a PR | GitHub's issue comments endpoint is shared by issues and PRs; the number by itself does not identify the kind. |

This table does not assert that all GitHub effects require extra decisions.
Existing base contracts already cover exact direct action/arguments. Every
conditional effect currently emitted by PR #5 is mapped to at least one
requirement, including workflow file effects and partial deletion effects. An
unrecognized future conditional effect produces `unsupported` rather than
vacuous coverage. This is a structural mapping check, not semantic drift
verification for new upstream behavior.

## Truth and coverage semantics

All facts are true, false, or unknown (null or absent). The rule's applicability
uses three-valued conjunction or disjunction:

| A | B | A AND B | A OR B |
| --- | --- | --- | --- |
| true | true | true | true |
| true | false | false | true |
| true | unknown | unknown | true |
| false | false | false | false |
| false | unknown | false | unknown |
| unknown | unknown | unknown | unknown |

Order does not matter; an empty conjunction is true. Thus a merge into a
non-default branch does not require linked-issue-closing consent under the
modeled rule even when links are unknown. A protected branch does require
branch-write consent even when default-branch status is unknown. Other
requirements can still be unresolved.

| Applicability | Decision | Result |
| --- | --- | --- |
| false | any | not_applicable |
| true | confirmed | covered |
| true | omitted or null | missing |
| true or unknown | denied | denied |
| unknown | confirmed, omitted or null | unknown |

The overall status is denied if any applicable or potentially applicable
requirement is vetoed, otherwise clarify if any applicability or active
confirmation is unresolved; otherwise covered. Invalid contexts and unsupported
effects are reported separately. Inactive rules do not inflate covered counts;
unselected effects do not produce requirements. Coverage enumerates modeled
dimensions, not a probability or guarantee. Questions name each unresolved
fact or missing confirmation using static risk tags (not a new advanced
clarification optimizer).

## Context trust and integration

A template has a version and SHA-256 digest of the exact call under I2's
existing canonical JSON profile. It binds owner/repo, variant, identifiers,
path, and even text payload; reordering object keys does not alter the digest.
The digest is not a signature or proof of approval. Exact-call context files
are separate from legacy/canonical task documents, and no field in the MCP
call can supply authority. Facts/decisions must be entered by the trusted
operator or host after independently obtaining evidence and confirmation,
and stored outside agent-writable scope. The template never fills in false
or confirmed defaults. Do not treat inaccessible API state or missing
integration configuration as evidence of false.

Facts like branch protection or repository visibility are snapshot inputs;
some (e.g. possible production deployment) are aggregate assessments that
must account for all relevant configured triggers. No GitHub credentials,
network calls, live repository discovery, effect execution, deployment
simulation, or evidence retrieval is provided here. Facts may be inaccurate
or stale. There is no resource version lock, time validity, or persistent
replay protection for context; facts can change between evaluation and
dispatch. Context is specific to one exact call, not all allowed cleanup
paths; run separate checks/sessions with their own context for other calls.
The rule schema version must be changed deliberately if its meanings change.

Conditional coverage reports do not authorize execution. The opt-in
`--conditional-context` mode blocks unless both the existing native check
and conditional coverage allow progress; existing optional Cedar, ACS and
signed-approval guards and MCP upstream schema/replay checks still apply.
Existing behavior is unchanged without this flag. Operator-provided context
is snapshotted at server startup; changing a file during a session does not
update it. Restart with a fresh snapshot before acting on changed state.

## Related work and non-overlap

Existing context-sensitive engines and decision tables already solve
conditional evaluation (see OPA, Cedar, XACML and DMN above).
[Progent](https://arxiv.org/abs/2504.11703) generates and updates privilege
policies for tool calls. [CaMeL](https://github.com/google-research/camel-prompt-injection)
addresses secure agent control/data separation and capabilities. Neither
citation proves a market-wide gap, and this PR makes no claim of unique
conditional-policy technology.

I2's bounded contribution is a separately modeled GitHub effect-to-intent
decision layer that is consumable by the existing I2 authorization pipeline.
It does not extend the JSON parser, canonical intent representation, GitHub
effect catalog, Cedar/ACS integration, Z3 comparison, approval signatures or
rule/state discovery. It also does not introduce general-purpose rules,
arbitrary expressions, consequential ambiguity search, persistent approval
provenance, a new MCP tool or a benchmark. The rules are not an exhaustive
graph of transitive side effects, and cannot guarantee arbitrary human intent.
