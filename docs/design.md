# Research and design

## Problem and scope

Ambiguity detection based solely on candidate interpretations can miss a dimension shared by every candidate. I2 takes a deliberately different input: a small independently maintained domain contract and operator-confirmed answers. This does not establish complete interpretation coverage for arbitrary requests. It makes an omission measurable within the contract.

Examples:
- Reviewing a PR is mapped to reading a diff, not publishing comments or merging.
- Cleaning a repository requires an explicit deletion allowlist, protected paths, branch and approval; proposed paths do not become authorized merely because an agent suggested them.
- Merging requires both an approved strategy and the exact reviewed PR head SHA.

## Related work and technical basis

| Source | Relevant point | I2's scope |
| --- | --- | --- |
| [ClarifyGPT](https://arxiv.org/abs/2310.10996) | Detects ambiguous code requirements via code consistency checks and asks targeted questions. | Contract-based missing GitHub authorization dimensions; does not generate programs or infer intent. |
| [MuddleBench](https://arxiv.org/abs/2612.05041) | Separates surface ambiguity and information incompleteness for agent instructions. | A small executable, independently authored GitHub contract catalog; not a general ambiguity benchmark. |
| [Progent](https://arxiv.org/abs/2504.11703) | Fine-grained privilege control for language-model agents. | I2 focuses upstream on explicit missing scope dimensions; does not replace a general policy engine. |
| [GitHub MCP Server](https://github.com/github/github-mcp-server) | Provides repository operations including multifunctional tools such as issue_write and pull_request_read. | Uses exact method and argument constraints rather than assuming permission to a tool authorizes every method. |
| [MCP tool specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) | Describes tool discovery, input schemas, calls and security considerations. | Uses the official SDK and validates actual upstream input schemas before forwarding. |
| [JSON Schema](https://json-schema.org/draft/2020-12) | Structural validation of JSON instances. | Used for type/shape checking; separate trusted intent and exact argument comparison are needed for authorization. |

The GitHub mappings were cross-checked against the upstream public README and end-to-end examples. No live server/version conformance was established. Compatibility is checked conservatively at runtime. The related-work review is not evidence of worldwide novelty or production adoption.

## Flow

1. Trusted host selects a task contract and records confirmed fields separately from suggestions.
2. Coverage engine independently enumerates required dimensions, classifies missing/invalid ones, and sorts question templates by risk.
3. If the contract is fully covered and not explicitly denied, check the exact tool name and complete argument set including fixed method values.
4. In MCP mode, optionally forward through the trusted upstream after checking its advertised input schema. Default is dry-run.
5. Treat downstream output as data, not new authority.

A valid JSON Schema checks structure, not permission. A fully covered intent is necessary but not sufficient: the upstream could behave differently, a repository could change after approval, an operator could misunderstand the user, or an agent could bypass the gateway. The MVP has no multi-agent delegation, stateful workflow verification, durable approvals/replay protection, natural-language extraction or policy completeness guarantee.
