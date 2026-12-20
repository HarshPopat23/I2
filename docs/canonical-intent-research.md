# Canonical intent representation: research and design evidence

Reviewed 2026-12-21. These primary sources describe related mechanisms, not
identical human-intent coverage systems. I2 is not claiming that claim
representation, conflict detection, approval metadata or fail-closed policy
composition is novel. The implementation is intentionally specific to I2's
existing ten GitHub contracts.

| Organization | Primary source | Verified mechanism | I2 consequence |
| --- | --- | --- | --- |
| Amazon Web Services | [IAM explicit and implicit denies](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_evaluation-logic_AccessPolicyLanguage_Interplay.html) | Explicit denial differs from lack of permission and overrides an allow. | Distinguish a veto from missing information; do not let a confirmation cancel a veto. |
| Google Cloud | [IAM policy types](https://docs.cloud.google.com/iam/docs/policy-types) | Allow, deny and boundary policies are evaluated together. | Preserve multiple claims rather than overwriting earlier evidence. |
| Microsoft | [Azure RBAC deny assignments](https://learn.microsoft.com/en-us/azure/role-based-access-control/deny-assignments) | Deny assignments restrict actions despite granted roles. | A denial is not a proposed value and cannot grant authority. |
| GitHub | [Ruleset layering](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets) | Overlapping repository rules aggregate; the strictest version prevails. | No last-write-wins for conflicting confirmations. This is not a GitHub ruleset evaluator. |
| GitLab | [Protection rules](https://docs.gitlab.com/user/project/repository/branches/protection_rules/) | Most branch rule conflicts are resolved permissively; code-owner approval is an exception. | Conflict semantics must be explicit rather than assuming all products share a combining rule. |
| HashiCorp | [Vault policies](https://developer.hashicorp.com/vault/docs/concepts/policies) | Deny capability takes precedence over other capabilities at an applicable path. | A dimension veto blocks native authorization; scope evaluation stays separate. |
| Red Hat | [Keycloak permission strategies](https://docs.redhat.com/en/documentation/red_hat_build_of_keycloak/26.0/html/authorization_services_guide/permission_overview) | Permissions use a configured decision strategy for associated policy results. | Define an explicit conservative resolution strategy; do not invent source priority. |
| Open Policy Agent (CNCF) | [Rego default keyword](https://www.openpolicyagent.org/docs/policy-reference/keywords/default) | Undefined results can be distinguished and defaults can make decisions total. | Missing and suggested values remain unresolved; execution is blocked by existing gate. |
| W3C | [PROV-DM attribution and agents](https://www.w3.org/TR/prov-dm/) | Provenance can associate entities with agents and activities. | Retain source category and optional reference on each claim; no identity authentication implied. |
| OASIS | [XACML 3.0 core specification](https://docs.oasis-open.org/xacml/3.0/xacml-3.0-core-spec-os-en.pdf) | Policy decisions distinguish permit, deny, indeterminate and not-applicable. | Distinguish unknown, denied and conflicting rather than collapsing them into booleans. I2 does not implement XACML. |
| NIST | [SP 800-162 ABAC](https://csrc.nist.gov/pubs/sp/800/162/upd2/final) | Authorization depends on subject, object, operation and sometimes environment attributes. | Reuse typed task dimensions and leave repository-state conditions for later work. |
| OpenAI | [Agents SDK human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/) | Pending tool approvals can pause execution until a decision. | Suggestions and unknowns do not count as confirmations; a clarification does not authorize a call. |
| Authzed | [SpiceDB caveats](https://authzed.com/docs/spicedb/concepts/caveats) | Relationships can be conditional on contextual information. | Represent unresolved information explicitly; do not infer missing state or add a new policy engine. |

Related research also narrows the contribution: [AutoCedar](https://arxiv.org/abs/2607.03656)
uses reviewable intent atoms and verifier-guided policy synthesis;
[Progent](https://arxiv.org/abs/2504.11703) checks symbolic privileges over tool
names and arguments; [SAGE-Agent](https://arxiv.org/abs/2511.08798) models
uncertainty over tool parameter domains to guide clarification. I2's v1 claims
are a local representation and deterministic resolution layer, not an
implementation of these systems or a claim to solve human intent.

## Existing I2 work and boundaries

- PR #1 introduced ten task contracts and the exact native MCP gate.
- PR #2 introduced strict parsing and shared JSON Schema validation.
- PR #3 introduced bounded Z3 scope comparison, Cedar, ACS and signed approval.
- This change reuses all of those boundaries. It adds a versioned envelope and
  canonical claim projection, retains legacy inputs and signatures, and does
  not introduce a new parser, policy engine, tool, or effect catalog.
- Cross-dimension semantic conflicts, list/subset reasoning, state-dependent
  constraints, unmodeled dimensions, clarification optimization, authenticated
  approval history and signature migration are out of scope.
- Provenance is supplied by the trusted operator. A source label, even
  "operator" or "legacy", is not proof of identity. The agent must never have
  write access to the trusted intent document.
