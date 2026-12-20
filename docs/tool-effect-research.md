# GitHub tool effects: evidence and scope

This is a source-backed, offline effect *preview*, not an upstream dry run,
event observer, permission check, deployment predictor, or proof of human
intent. I2 uses its ten existing task contracts as input boundaries; the nine
operation variants below describe their semantics independently. Cleanup and
single-file deletion share one remote operation. No other tools are modeled.

## External evidence and design decisions

The following primary documentation was reviewed for this change. Products
are examples of possible effects, not integrations installed by I2. A
repository may use none, one, or several of these services.

| Organization | Primary evidence | Implication for I2 |
| --- | --- | --- |
| GitHub | [Actions triggers](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), [REST contents](https://docs.github.com/en/rest/repos/contents), [MCP implementation](https://github.com/github/github-mcp-server/tree/df181e566bda578db905b26aeac2d43dd87a5061/pkg/github) | Model exact tool variants, not merely read/write labels; separate repository changes from event-triggered automation. |
| Vercel | [Git deployments](https://vercel.com/docs/git) | Commits and merges can produce preview or production deployments depending on project configuration; never infer environment from branch name alone. |
| Cloudflare | [Pages Git integration](https://developers.cloudflare.com/pages/configuration/git-integration/) | Connected branches may deploy automatically; branch settings are unknown. |
| CircleCI | [GitHub trigger event options](https://circleci.com/docs/guides/orchestrate/github-trigger-event-options/) | Push and PR activity can trigger configured pipelines; do not assume a merge merely changes Git. |
| Netlify | [Build configuration](https://docs.netlify.com/build/configure-builds/overview/) | Git-connected changes can trigger builds/deploys; report a conditional external effect. |
| Jenkins project | [GitHub plugin](https://plugins.jenkins.io/github/) | A configured job can receive GitHub push webhooks; unknown subscriber configuration prevents a complete effect prediction. |
| Amazon Web Services | [CodePipeline trigger filters](https://docs.aws.amazon.com/codepipeline/latest/userguide/pipelines-trigger-add.html) | Branch, tag, path and PR filters determine pipeline triggering; do not infer actual delivery. |
| Microsoft | [Azure Pipelines triggers](https://learn.microsoft.com/en-us/azure/devops/pipelines/build/triggers?view=azure-devops) | GitHub PR comments can trigger pipelines; comments aren't necessarily mere text publication. |
| CNCF / Argo CD | [Webhook configuration](https://argo-cd.readthedocs.io/en/release-3.4/operator-manual/webhook/) | Git webhooks can refresh applications; deployment or cluster mutation depends on further configuration and is not asserted. |
| HashiCorp | [Terraform plan modification](https://developer.hashicorp.com/terraform/plugin/framework/resources/plan-modification) | Explicit unknowns are useful in prospective plans; do not fill missing state with guesses. |
| Kubernetes project | [API dry-run semantics](https://v1-34.docs.kubernetes.io/docs/reference/using-api/api-concepts/) | Actual server-side dry-run has different guarantees; I2 performs no server request and must not call this a dry run of GitHub. |
| GitLab | [CI/CD for external repositories](https://docs.gitlab.com/ci/ci_cd_for_external_repos/) | GitHub changes may trigger CI outside GitHub; external effects require independent configuration evidence. |
| MCP project | [Python SDK ToolAnnotations](https://py.sdk.modelcontextprotocol.io/api/mcp_types/) | Tool hints are not an authority or proof of effects; do not accept caller-provided annotations. |

## Model source identifiers

The source IDs returned by the API resolve to the following documentation and
a specific upstream GitHub MCP source snapshot. The snapshot is evidence,
not a runtime pin; I2 has not verified a deployed binary against it.

- `github-mcp-repositories`: [repository tools, upstream snapshot](https://github.com/github/github-mcp-server/blob/df181e566bda578db905b26aeac2d43dd87a5061/pkg/github/repositories.go) (CreateOrUpdateFile at line 452, GetFileContents at 985, DeleteFile at 1337, CreateBranch at 1533).
- `github-mcp-issues`: [issue tools, upstream snapshot](https://github.com/github/github-mcp-server/blob/df181e566bda578db905b26aeac2d43dd87a5061/pkg/github/issues.go) (AddIssueComment at line 1418, IssueWrite at 2713).
- `github-mcp-pulls`: [PR tools, upstream snapshot](https://github.com/github/github-mcp-server/blob/df181e566bda578db905b26aeac2d43dd87a5061/pkg/github/pullrequests.go) (PullRequestRead at line 28, diff at 260, MergePullRequest at 1679).
- `github-contents`: [REST repository contents](https://docs.github.com/en/rest/repos/contents).
- `github-refs`: [REST Git references](https://docs.github.com/en/rest/git/refs), [Git trees](https://docs.github.com/en/rest/git/trees), [Git commits](https://docs.github.com/en/rest/git/commits).
- `github-pulls`: [REST pull requests](https://docs.github.com/en/rest/pulls/pulls).
- `github-issues`: [REST issues](https://docs.github.com/en/rest/issues/issues).
- `github-comments`: [REST issue comments](https://docs.github.com/en/rest/issues/comments).
- `github-events`: [Actions events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), [trigger restrictions](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow), [workflow file syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).
- `github-linked-issues`: [linked issues](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue).
- `github-auto-delete`: [automatic head branch deletion](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-the-automatic-deletion-of-branches).
- `microsoft`: Azure Pipelines source in the table.
- `deployment-integrations`: Vercel, Cloudflare, CircleCI, Netlify, Jenkins, AWS, Argo CD and GitLab sources in the table.

## Operation-specific analysis

| Operation | Direct effect on operation success | Conditional or unknown effects |
| --- | --- | --- |
| get_file_contents | Returns repository path data | File vs directory, symlink resolution, moving branch ref, data sensitivity; not a file-type or confidentiality guarantee. |
| pull_request_read / get_diff | Returns PR diff | Diff may disclose source; base/head and diff contents remain unknown. |
| issue_write / create | Creates an issue and publishes text | Notifications, issues opened event, subscribed automation. |
| add_issue_comment | Creates comment and publishes text | Target may be issue or PR; notifications, issue_comment event, comment-triggered automation. |
| issue_write / update / closed | Sets issue state closed | Inspected implementation first patches the issue then resolves an issue ID via GraphQL and calls closeIssue; a PR number is not proof of an actual issue. Closed event conditional on transition; no PR closure or merge asserted. |
| create_branch | Creates a Git ref | Source branch resolved at runtime; create event subscribers may react. |
| create_or_update_file | Writes content, creates commit and advances branch | Existing blob SHA does not pin branch head; push subscribers, workflow file path, actual content semantics unknown. |
| delete_file (also cleanup) | Removes path, commits and advances branch | Upstream uses Git tree, commit, then ref update; tree/commit creation can precede failed ref update. No expected blob or branch head argument. Push subscribers may react. |
| merge_pull_request | Merges PR, advances base ref | Merge method is known, base/head names and base SHA are not; head SHA alone is not a base lock. PR closed and push workflows, automatic branch deletion, linked issue closure and connected deployments depend on settings. |

File content detail: the inspected MCP CreateOrUpdateFile handler uses literal
text bytes and then lets the request encoding handle base64. The I2 existing
contract only requires a string; it does not promise base64 decoding. The
existing test's base64-looking fixture is not evidence of a schema mismatch.
This PR does not reinterpret, transform or echo the payload.

## Boundaries and non-overlap

The independent catalog describes effects on successful operations, plus
conditional effects including an explicit partial-failure case for deletion.
An MCP success response is not proof of operation success (for example a merge
response can report that the merge did not happen). No claim about actual
events or effects is made after the gateway forwards a call, either.
Conditional effects describe possibilities; unknowns are not false, safe or
permission to proceed. Event delivery can be suppressed, including by token
type and configuration. Reads may incur logging or other server-side behavior
not modeled here. Repository contents, source versions, rules, credentials,
workflow bodies, event handlers and external state are not retrieved.

This is not an exhaustive effect graph: branch deletion can in turn affect
other PRs and automation, and automation can cause further actions. I2
does not inspect those transitive effects. Workflow definition detection is
lexical for direct YAML paths; other configuration files and workflow content
are not semantically analyzed. Repository selectors in reports may themselves
be sensitive; only text payloads and unexpected arguments are excluded.

The existing strict parser and schema validator handle input types. The existing
native authorization checks, Cedar, ACS, signed approval, canonical intent
representation and Z3 scope comparison remain unchanged. The catalog checks
the mapped tool/argument names and fixed variants against the current contract
metadata, not equivalence of arbitrary schema versions or upstream code.
MCP annotations and API contract diff tools do not replace the effect preview.
Terraform plans and Kubernetes dry-run APIs are related approaches to
prospective behavior but have different execution/state boundaries.
No universal novelty or absence of competing research is claimed.

Future conditional coverage can consume these reports to ask about unresolved
effects; this PR intentionally does not introduce new required dimensions,
policy enforcement, new MCP tools, state-dependent authorization or a
benchmark. A modeled effect report does not grant permission even when the
gateway blocks the same call.
