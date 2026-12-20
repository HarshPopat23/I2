"""Conditional intent coverage over modeled effects and operator-supplied facts.

This is not a repository-state oracle. Missing facts stay unknown. The context
document is separate from legacy/canonical task intent and confers no native
authorization.
"""
from dataclasses import dataclass

from referencing import Registry

from .effects import analyze_effects
from .engine import RISK
from .parser import ParseError, check_json_value
from .policy import digest
from .validator import StrictValidator


@dataclass(frozen=True)
class Rule:
    dimension: str
    effects: tuple[str, ...]
    facts: tuple[str, ...]
    combine: str
    risk: str
    question: str


ACTIONS = ("github_actions_workflow", "github_actions_issues_opened_workflow",
           "github_actions_issue_comment_created_workflow", "github_actions_issues_closed_workflow",
           "github_actions_create_workflow", "github_actions_pull_request_closed_workflow")
EXTERNAL = ("external_automation", "external_automation_or_deployment")
READ = ("source_or_directory_metadata_disclosed", "source_code_disclosed")
BRANCH_WRITE = ("branch_ref_created", "branch_ref_advanced", "base_branch_ref_advanced")

# Explicit finite decision table. Several rules can apply to a single effect,
# and every modeled conditional effect must be accounted for.
RULES = (
    Rule("sensitive_data_read", READ, ("data_sensitive",), "all", "high",
         "Do you approve reading sensitive repository data for this exact call?"),
    Rule("expanded_path_read", ("source_or_directory_metadata_disclosed",),
         ("path_is_directory_or_symlink",), "all", "high",
         "Do you approve reading a directory or symlink-resolved resource instead of one file?"),
    Rule("github_actions_execution", ACTIONS, ("github_actions_possible",), "all", "high",
         "Do you approve possible matching GitHub Actions workflows triggered by this call?"),
    Rule("external_automation", EXTERNAL, ("external_automation_possible",), "all", "high",
         "Do you approve possible connected external automation triggered by this call?"),
    Rule("production_deployment", ACTIONS + EXTERNAL, ("production_deployment_possible",), "all", "critical",
         "Do you approve a possible production deployment triggered by this call?"),
    Rule("protected_or_default_branch_write", BRANCH_WRITE,
         ("target_is_default_branch", "target_is_protected_branch"), "any", "critical",
         "Do you approve creating or modifying the default or protected target branch?"),
    Rule("head_branch_deletion", ("head_branch_deleted",), ("auto_delete_head_branch_possible",),
         "all", "high", "Do you approve possible automatic deletion of the merged PR head branch?"),
    Rule("linked_issue_closure", ("linked_issues_closed",),
         ("target_is_default_branch", "closing_issue_links_present"), "all", "high",
         "Do you approve automatically closing linked issues on this merge?"),
    Rule("workflow_file_change", ("workflow_definition_changed", "workflow_definition_removed"),
         (), "all", "critical", "Do you approve changing or removing this GitHub Actions workflow definition?"),
    Rule("merge_workflow_change", ("pull_request_merged",), ("merge_changes_workflow",), "all", "critical",
         "Do you approve merging changes to GitHub Actions workflow definitions?"),
    Rule("partial_git_objects", ("git_tree_or_commit_created_before_ref_update",), (),
         "all", "high", "Do you accept that a failed deletion can leave Git tree or commit objects?"),
    Rule("notifications", ("notifications",), ("notifications_possible",), "all", "medium",
         "Do you approve possible notification delivery to other users?"),
    Rule("public_text_publication", ("issue_text_published", "comment_text_published"),
         ("repository_public",), "all", "high",
         "Do you approve publishing this exact text in a public repository?"),
    Rule("pull_request_comment", ("issue_or_pr_comment_created",), ("target_is_pull_request",),
         "all", "medium", "Do you approve commenting on a pull request rather than an issue?"),
)

FACTS = {
    "data_sensitive": "Does the resolved read disclose sensitive data?",
    "path_is_directory_or_symlink": "Does the requested path resolve to a directory or symlink?",
    "github_actions_possible": "Can any matching GitHub Actions workflow run for this exact call, given events, settings and credentials?",
    "external_automation_possible": "Can a connected external integration react to this exact call?",
    "production_deployment_possible": "Can this call trigger a production deployment through configured automation?",
    "target_is_default_branch": "Is the target branch created or modified by this call (the base branch for a merge) the default branch?",
    "target_is_protected_branch": "Is the target branch created or modified by this call protected by branch protection or applicable rulesets?",
    "auto_delete_head_branch_possible": "Can the PR head branch be automatically deleted under the applicable repository settings and rules?",
    "closing_issue_links_present": "Does the PR have qualifying issue-closing links?",
    "merge_changes_workflow": "Does the PR change a GitHub Actions workflow definition?",
    "notifications_possible": "Can this call notify other users under subscriptions and settings?",
    "repository_public": "Is the target repository public?",
    "target_is_pull_request": "Does the comment target number identify a pull request?",
}

CONTEXT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "version": {"type": "integer", "const": 1},
        "call_digest": {"type": "string", "pattern": "^[0-9a-f]{64}(?![\\s\\S])"},
        "facts": {
            "type": "object",
            "properties": {key: {"type": ["boolean", "null"]} for key in FACTS},
            "additionalProperties": False,
        },
        "decisions": {
            "type": "object",
            "properties": {rule.dimension: {"enum": ["confirmed", "denied", None]} for rule in RULES},
            "additionalProperties": False,
        },
    },
    "required": ["version", "call_digest", "facts", "decisions"],
    "additionalProperties": False,
}

_ABSENT = object()


def validate_context(context):
    """Validate the separate operator document; never echo its values."""
    try:
        check_json_value(context)
    except ParseError:
        raise ValueError("invalid_conditional_context") from None
    if not StrictValidator(CONTEXT_SCHEMA, registry=Registry()).is_valid(context):
        raise ValueError("invalid_conditional_context")


def _applicable_rules(effects):
    kinds = {item["kind"] for section in ("direct", "conditional") for item in effects[section]}
    candidates = [(rule, sorted(kinds.intersection(rule.effects))) for rule in RULES
                  if kinds.intersection(rule.effects)]
    covered_kinds = {kind for _, matches in candidates for kind in matches}
    # A future unrecognized conditional effect cannot silently become no risk.
    if not {item["kind"] for item in effects["conditional"]} <= covered_kinds or not candidates:
        raise ValueError("unmodeled_conditional_effect")
    return candidates


def _binding(name, arguments):
    return digest({"name": name, "arguments": arguments})


def context_template(name, arguments):
    """Build a blank, call-bound template; all observations/decisions unknown."""
    effects = analyze_effects(name, arguments)
    if effects["status"] != "modeled":
        raise ValueError("conditional_call_not_modeled")
    rules = _applicable_rules(effects)
    return {"version": 1, "call_digest": _binding(name, arguments),
            "facts": {key: None for key in sorted({f for r, _ in rules for f in r.facts})},
            "decisions": {r.dimension: None for r, _ in rules}}


def _evaluate(rule, facts):
    """Strong three-valued conjunction/disjunction; no Python truth coercion."""
    values = [facts.get(key) for key in rule.facts]
    if rule.combine == "all":
        if any(value is False for value in values):
            return False
        return None if any(value is None for value in values) else True
    if rule.combine == "any":
        if any(value is True for value in values):
            return True
        return None if any(value is None for value in values) else False
    raise ValueError("invalid_conditional_rule_operator")


def analyze_conditional(name, arguments, context=_ABSENT):
    """Report conditional coverage of this proposal, independently of base intent.

    A context is trusted only by the caller choosing its source, not by its
    contents. Unknown applicability never becomes covered by confirmation.
    """
    result = {"status": "invalid", "operation": None, "authorization_evaluated": False,
              "state_verified": False, "requirements": [], "clarifications": [],
              "coverage": {"covered": 0, "missing": 0, "denied": 0, "unknown": 0,
                           "not_applicable": 0}}
    effects = analyze_effects(name, arguments)
    if effects["status"] != "modeled":
        result.update(status=effects["status"], reason=effects["reason"])
        return result
    result["operation"] = effects["operation"]
    try:
        rules = _applicable_rules(effects)
    except ValueError as exc:
        result.update(status="unsupported", reason=str(exc))
        return result
    if context is _ABSENT:
        facts, decisions = {}, {}
    else:
        try:
            validate_context(context)
        except ValueError:
            result["reason"] = "invalid_conditional_context"
            return result
        if context["call_digest"] != _binding(name, arguments):
            result["reason"] = "conditional_context_call_mismatch"
            return result
        facts, decisions = context["facts"], context["decisions"]
        if (set(facts) - {f for rule, _ in rules for f in rule.facts}
                or set(decisions) - {rule.dimension for rule, _ in rules}):
            result["reason"] = "irrelevant_conditional_context"
            return result
    for rule, matched in rules:
        condition = _evaluate(rule, facts)
        decision = decisions.get(rule.dimension)
        unresolved = [key for key in rule.facts if facts.get(key) is None] if condition is None else []
        if condition is False:
            state = "not_applicable"
        elif decision == "denied":
            state = "denied"
        elif condition is None:
            state = "unknown"
        elif decision == "confirmed":
            state = "covered"
        else:
            state = "missing"
        result["requirements"].append({
            "dimension": rule.dimension, "effects": matched,
            "applicability": {True: "true", False: "false", None: "unknown"}[condition],
            "condition": {"operator": rule.combine, "facts": {key: facts.get(key) for key in rule.facts}},
            "unresolved_facts": unresolved, "state": state, "risk": rule.risk,
        })
        result["coverage"][state] += 1
        if state == "unknown":
            for key in unresolved:
                result["clarifications"].append({"dimension": rule.dimension, "fact": key,
                    "risk": rule.risk, "reason": "unknown_applicability", "question": FACTS[key]})
        elif state == "missing":
            result["clarifications"].append({"dimension": rule.dimension, "risk": rule.risk,
                "reason": "missing_confirmation", "question": rule.question})
    result["clarifications"].sort(key=lambda item: (RISK[item["risk"]], item["dimension"], item.get("fact", "")))
    counts = result["coverage"]
    result["status"] = ("denied" if counts["denied"] else
                        "clarify" if counts["missing"] or counts["unknown"] else "covered")
    return result
