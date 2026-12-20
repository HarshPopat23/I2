"""Offline, prospective effects of I2's exact GitHub MCP call variants.

Effects describe possible upstream behavior, never authorization or observation.
The catalog is deliberately independent of the intent coverage metadata.
"""
from dataclasses import dataclass

from referencing import Registry

from .parser import ParseError, check_json_value
from .validator import CONTRACTS, StrictValidator


@dataclass(frozen=True)
class Model:
    tool: str
    tasks: tuple
    fields: tuple
    fixed: tuple
    targets: tuple
    mode: str
    direct: tuple
    conditional: tuple
    unknowns: tuple
    sources: tuple


# Conditional entries are (effect, phase, prerequisite). No assertion that the
# prerequisite holds; phases refer to the operation, not the MCP response.
PUSH = (
    ("github_actions_workflow", "on_success", "A matching push workflow is enabled and the initiating credential permits triggering it."),
    ("external_automation_or_deployment", "on_success", "A connected integration reacts to the branch update under its configured filters."),
)
def _event(activity):
    return (f"github_actions_{activity}_workflow", "on_success",
            f"The {activity} event/activity occurs, a matching workflow is enabled, and triggering is permitted.")

EXTERNAL = ("external_automation", "on_success",
            "A connected integration subscribes to the emitted event and its configured filters match.")
NOTIFY = ("notifications", "on_success", "GitHub subscriptions, mentions and notification settings select recipients.")
COMMON_UNKNOWN = ("upstream_version_and_behavior", "credentials_and_repository_rules",
                  "downstream_effects")
WRITE_UNKNOWN = ("workflow_and_integration_configuration", "event_delivery_and_recipients")
REPO = ("owner", "repo")


def _model(tool, tasks, fields, fixed, targets, mode, direct, conditional, unknowns, sources):
    return Model(tool, tasks, REPO + fields, fixed, REPO + targets, mode,
                 direct, conditional, unknowns, sources)


MODELS = {
    "read_file": _model("get_file_contents", ("read_file",), ("path", "ref"), (),
        ("path", "ref"), "read", ("repository_path_data_returned",),
        (("source_or_directory_metadata_disclosed", "on_success",
          "The resolved resource contains source or directory metadata returned to the caller."),),
        ("resolved_commit", "resource_kind_and_contents", "data_sensitivity"),
        ("github-mcp-repositories", "github-contents")),
    "review_pr": _model("pull_request_read", ("review_pr",), ("pullNumber",),
        (("method", "get_diff"),), ("pullNumber",), "read", ("pull_request_diff_returned",),
        (("source_code_disclosed", "on_success", "The diff contains source code returned to the caller."),),
        ("base_and_head_refs_and_commits", "diff_contents_and_sensitivity"),
        ("github-mcp-pulls", "github-pulls")),
    "create_issue": _model("issue_write", ("create_issue",), ("title", "body"),
        (("method", "create"),), (), "write", ("issue_created", "issue_text_published"),
        (NOTIFY, _event("issues_opened"), EXTERNAL), ("new_issue_number", "repository_visibility"),
        ("github-mcp-issues", "github-issues", "github-events")),
    "comment_issue": _model("add_issue_comment", ("comment_issue",), ("issue_number", "body"),
        (), ("issue_number",), "write", ("issue_or_pr_comment_created", "comment_text_published"),
        (NOTIFY, _event("issue_comment_created"), EXTERNAL), ("issue_or_pull_request", "repository_visibility"),
        ("github-mcp-issues", "github-comments", "github-events", "microsoft")),
    "close_issue": _model("issue_write", ("close_issue",), ("issue_number", "state_reason"),
        (("method", "update"), ("state", "closed")), ("issue_number", "state_reason"),
        "write", ("issue_state_set_closed",),
        (NOTIFY, _event("issues_closed"), EXTERNAL), ("target_issue_exists", "previous_state", "repository_visibility"),
        ("github-mcp-issues", "github-issues", "github-events")),
    "create_branch": _model("create_branch", ("create_branch",), ("branch", "from_branch"),
        (), ("branch", "from_branch"), "write", ("branch_ref_created",),
        (_event("create"), EXTERNAL), ("source_commit", "branch_existence"),
        ("github-mcp-repositories", "github-refs", "github-events")),
    "update_file": _model("create_or_update_file", ("update_file",),
        ("branch", "path", "sha", "content", "message"), (), ("branch", "path", "sha"),
        "write", ("file_content_written", "git_commit_created", "branch_ref_advanced"), PUSH,
        ("current_blob_and_branch_head", "path_resource_kind", "content_semantics"),
        ("github-mcp-repositories", "github-contents", "github-events", "deployment-integrations")),
    "delete_file": _model("delete_file", ("delete_file", "clean_repository"),
        ("branch", "path", "message"), (), ("branch", "path"), "write",
        ("repository_path_removed", "git_commit_created", "branch_ref_advanced"),
        (("git_tree_or_commit_created_before_ref_update", "during_attempt",
          "Git object creation succeeds before branch ref update; a later failure can leave those objects."),
         *PUSH),
        ("current_blob_and_branch_head", "path_resource_kind"),
        ("github-mcp-repositories", "github-refs", "github-events", "deployment-integrations")),
    "merge_pr": _model("merge_pull_request", ("merge_pr",),
        ("pullNumber", "merge_method", "expectedHeadSha"), (),
        ("pullNumber", "merge_method", "expectedHeadSha"), "write",
        ("pull_request_merged", "base_branch_ref_advanced"),
        (*PUSH,
         ("github_actions_pull_request_closed_workflow", "on_success",
          "A matching pull_request closed workflow is enabled and triggering is permitted."),
         ("head_branch_deleted", "on_success", "Automatic head branch deletion is enabled and applicable."),
         ("linked_issues_closed", "on_success", "The merge targets the default branch and linked issue closing conditions hold.")),
        ("base_and_head_branch_names", "base_commit", "changed_paths_and_contents",
         "linked_issues", "head_branch_deletion_setting"),
        ("github-mcp-pulls", "github-pulls", "github-events", "github-linked-issues",
         "github-auto-delete", "deployment-integrations")),
}


def _compatible(model):
    """Reject structural catalog drift rather than silently broadening a model."""
    for task in model.tasks:
        contract = CONTRACTS.get(task)
        if not contract:
            return False
        bindings = {field: field for field in model.fields}
        if task == "clean_repository":
            bindings.pop("path")
            # Cleanup selects a path from the same literal path domain.
            if (contract["schema"]["properties"]["allowed_paths"]["items"] !=
                    CONTRACTS["delete_file"]["schema"]["properties"]["path"]):
                return False
        if (contract["tool"] != model.tool or contract["bindings"] != bindings
                or contract["fixed"] != dict(model.fixed)
                or ("approval" in contract) != (model.mode == "write")):
            return False
    return True


def _unmodeled(status, reason):
    return {"status": status, "reason": reason, "prospective": True,
            "authorization_evaluated": False, "operation": None, "tasks": [],
            "mode": None, "target": {}, "direct": [], "conditional": [],
            "unknowns": ["unmodeled_operation_effects"], "sources": []}


def analyze_effects(name, arguments):
    """Describe modeled effects without consulting state, credentials or intent."""
    if type(name) is not str or type(arguments) is not dict:
        return _unmodeled("invalid", "invalid_call_shape")
    try:
        check_json_value({"name": name, "arguments": arguments})
    except ParseError:
        return _unmodeled("invalid", "invalid_json_arguments")
    candidates = [(operation, model) for operation, model in MODELS.items() if model.tool == name]
    if not candidates:
        return _unmodeled("unsupported", "unmodeled_tool")
    matches = [(operation, model) for operation, model in candidates
               if all(type(arguments.get(key)) is type(value) and arguments[key] == value
                      for key, value in model.fixed)]
    if len(matches) != 1:
        return _unmodeled("unsupported", "unmodeled_operation_variant")
    operation, model = matches[0]
    if not _compatible(model):
        return _unmodeled("unsupported", "effect_contract_drift")
    if set(arguments) != set(model.fields) | dict(model.fixed).keys():
        return _unmodeled("invalid", "argument_shape_mismatch")
    properties = CONTRACTS[model.tasks[0]]["schema"]["properties"]
    if any(not StrictValidator(properties[key], registry=Registry()).is_valid(arguments[key])
           for key in model.fields):
        return _unmodeled("invalid", "argument_schema_mismatch")

    conditional = [{"kind": kind, "phase": phase, "condition": condition}
                   for kind, phase, condition in model.conditional]
    unknowns = [*model.unknowns, *COMMON_UNKNOWN]
    if model.mode == "write":
        unknowns.extend(WRITE_UNKNOWN)
    if operation in ("update_file", "delete_file"):
        path = arguments["path"]
        # GitHub workflow files live directly under .github/workflows.
        prefix = ".github/workflows/"
        filename = path.removeprefix(prefix)
        if path.startswith(prefix) and "/" not in filename and filename.endswith((".yml", ".yaml")):
            conditional.append({"kind": "workflow_definition_changed" if operation == "update_file"
                                else "workflow_definition_removed", "phase": "on_success",
                                "condition": "The targeted path is a GitHub Actions workflow definition."})
            unknowns.append("workflow_definition_semantics")
    return {"status": "modeled", "prospective": True, "authorization_evaluated": False,
            "operation": operation, "tasks": list(model.tasks), "mode": model.mode,
            "target": {key: arguments[key] for key in model.targets},
            "direct": [{"kind": kind, "phase": "on_success"} for kind in model.direct],
            "conditional": conditional, "unknowns": unknowns, "sources": list(model.sources)}
