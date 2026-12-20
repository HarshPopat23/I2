"""Conditional coverage regressions for all modeled GitHub tasks."""
from copy import deepcopy
import itertools
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from i2.conditional import (CONTEXT_SCHEMA, FACTS, RULES, analyze_conditional,
                            context_template, validate_context)
from i2.effects import analyze_effects
from i2.integrations import guarded_check
from i2.intent import normalize_intent
from i2.validator import StrictValidator
from tests.test_engine import TASKS, call, intent

ROOT = Path(__file__).resolve().parents[1]


def complete_context(tool, arguments, *, fact=False):
    context = context_template(tool, arguments)
    context["facts"] = dict.fromkeys(context["facts"], fact)
    context["decisions"] = dict.fromkeys(context["decisions"], "confirmed")
    return context


def requirement(report, dimension):
    return next(item for item in report["requirements"] if item["dimension"] == dimension)


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=20)


class ContextTests(unittest.TestCase):
    def test_context_schema_and_template_inventory(self):
        StrictValidator.check_schema(CONTEXT_SCHEMA)
        self.assertEqual(set(FACTS), {fact for rule in RULES for fact in rule.facts})
        self.assertEqual(len(RULES), len({rule.dimension for rule in RULES}))
        self.assertTrue(all(rule.combine in ("all", "any") for rule in RULES))
        for task in TASKS:
            with self.subTest(task=task):
                tool, args = call(task)
                template = context_template(tool, args)
                validate_context(template)
                self.assertEqual(len(template["call_digest"]), 64)
                self.assertTrue(template["facts"])
                self.assertTrue(all(v is None for v in template["facts"].values()))
                self.assertTrue(all(v is None for v in template["decisions"].values()))
                self.assertEqual(template, context_template(tool, dict(reversed(list(args.items())))))
                self.assertEqual(analyze_conditional(tool, args, template)["status"], "clarify")

    def test_strict_context_types_and_unknown_keys(self):
        tool, args = call("merge_pr")
        template = context_template(tool, args)
        mutations = [
            None, [], {**template, "version": True}, {**template, "version": 1.0},
            {**template, "version": 2}, {**template, "call_digest": "bad"},
            {**template, "call_digest": "a"*64+"\n"}, {**template, "extra": True},
            {**template, "facts": {"production_deployment_possible": 1}},
            {**template, "facts": {"production_deployment_possible": "false"}},
            {**template, "facts": {"invented": False}}, {**template, "decisions": {"invented": "confirmed"}},
            {**template, "decisions": {"production_deployment": True}},
            {**template, "decisions": {"production_deployment": "suggested"}},
            {**template, "facts": []}, {**template, "decisions": None},
            {k: v for k, v in template.items() if k != "call_digest"},
        ]
        cycle = deepcopy(template)
        cycle["facts"]["cycle"] = cycle
        mutations.append(cycle)
        for candidate in mutations:
            with self.subTest(candidate_type=type(candidate)):
                with self.assertRaisesRegex(ValueError, "invalid_conditional_context"):
                    validate_context(candidate)
                report = analyze_conditional(tool, args, candidate)
                self.assertEqual(report["status"], "invalid")
                self.assertEqual(report["requirements"], [])

    def test_exact_call_binding_including_payload_and_repository(self):
        tool, args = call("update_file")
        template = complete_context(tool, args)
        for changed in ({"content": "other"}, {"message": "different"}, {"owner": "other"},
                        {"repo": "different"}, {"branch": "other"}, {"path": "different.md"}):
            report = analyze_conditional(tool, {**args, **changed}, template)
            self.assertEqual(report["reason"], "conditional_context_call_mismatch")
            self.assertEqual(report["status"], "invalid")
        self.assertEqual(analyze_conditional(tool, dict(reversed(list(args.items()))), template)["status"], "covered")
        self.assertNotIn(args["content"], json.dumps(analyze_conditional(tool, args, template)))
        other_tool, other_args = call("delete_file")
        self.assertEqual(analyze_conditional(other_tool, other_args, template)["status"], "invalid")

    def test_irrelevant_facts_and_decisions_rejected(self):
        tool, args = call("read_file")
        template = complete_context(tool, args)
        for section, key, value in (("facts", "target_is_default_branch", False),
                                    ("decisions", "head_branch_deletion", "confirmed")):
            changed = deepcopy(template)
            changed[section][key] = value
            validate_context(changed)
            self.assertEqual(analyze_conditional(tool, args, changed)["reason"], "irrelevant_conditional_context")


class CoverageTests(unittest.TestCase):
    def test_all_modeled_tasks_with_false_and_true_facts(self):
        all_effects = set()
        for task in TASKS:
            tool, args = call(task)
            with self.subTest(task=task):
                for value in (False, True):
                    context = complete_context(tool, args, fact=value)
                    report = analyze_conditional(tool, args, context)
                    self.assertEqual(report["status"], "covered")
                    self.assertTrue(report["requirements"])
                    self.assertEqual(sum(report["coverage"].values()), len(report["requirements"]))
                    self.assertFalse(report["authorization_evaluated"])
                    self.assertFalse(report["state_verified"])
                    self.assertFalse(report["clarifications"])
                    effects = analyze_effects(tool, args)
                    modeled = {e["kind"] for e in effects["conditional"]}
                    self.assertLessEqual(modeled, {e for req in report["requirements"] for e in req["effects"]})
                    all_effects.update(modeled)
        self.assertIn("head_branch_deleted", all_effects)
        self.assertIn("git_tree_or_commit_created_before_ref_update", all_effects)

    def test_unknown_is_not_false_or_confirmed(self):
        tool, args = call("merge_pr")
        context = context_template(tool, args)
        context["decisions"] = dict.fromkeys(context["decisions"], "confirmed")
        report = analyze_conditional(tool, args, context)
        self.assertEqual(report["status"], "clarify")
        self.assertGreater(report["coverage"]["unknown"], 0)
        self.assertEqual(requirement(report, "production_deployment")["state"], "unknown")
        self.assertTrue(all(c["reason"] == "unknown_applicability" for c in report["clarifications"]))
        # Absent key and explicit null describe the same unknown observation.
        context["facts"].clear()
        self.assertEqual(report, analyze_conditional(tool, args, context))

    def test_truth_tables_and_missing_confirmation(self):
        tool, args = call("merge_pr")
        # Independently specify expected three-valued truth tables.
        any_matrix = [[False, True, None], [True, True, True], [None, True, None]]
        all_matrix = [[False, False, False], [False, True, None], [False, None, None]]
        values = [False, True, None]
        labels = {True: "true", False: "false", None: "unknown"}
        states = {True: "missing", False: "not_applicable", None: "unknown"}
        for i, j in itertools.product(range(3), repeat=2):
            context = complete_context(tool, args)
            context["facts"].update(target_is_default_branch=values[i],
                                    target_is_protected_branch=values[j],
                                    closing_issue_links_present=values[j])
            context["decisions"].pop("protected_or_default_branch_write")
            context["decisions"].pop("linked_issue_closure")
            report = analyze_conditional(tool, args, context)
            for dimension, expected in [("protected_or_default_branch_write", any_matrix[i][j]),
                                        ("linked_issue_closure", all_matrix[i][j])]:
                item = requirement(report, dimension)
                self.assertEqual(item["applicability"], labels[expected])
                self.assertEqual(item["state"], states[expected])
                if expected is not None:
                    self.assertEqual(item["unresolved_facts"], [])

    def test_denial_precedence_and_inapplicable_denial(self):
        tool, args = call("merge_pr")
        context = complete_context(tool, args)
        context["decisions"]["production_deployment"] = "denied"
        self.assertEqual(analyze_conditional(tool, args, context)["status"], "covered")
        for value in (True, None):
            context["facts"]["production_deployment_possible"] = value
            report = analyze_conditional(tool, args, context)
            self.assertEqual(report["status"], "denied")
            self.assertEqual(requirement(report, "production_deployment")["state"], "denied")
            self.assertNotIn("production_deployment", [c["dimension"] for c in report["clarifications"]])

    def test_workflow_path_and_partial_failure_always_require_decision(self):
        for task in ("update_file", "delete_file"):
            tool, args = call(task)
            normal = complete_context(tool, args)
            self.assertNotIn("workflow_file_change", normal["decisions"])
            for path in (".github/workflows/ci.yml", ".github/workflows/deploy.yaml"):
                proposed = {**args, "path": path}
                context = complete_context(tool, proposed)
                context["decisions"].pop("workflow_file_change")
                report = analyze_conditional(tool, proposed, context)
                self.assertEqual(requirement(report, "workflow_file_change")["state"], "missing")
                self.assertEqual(report["status"], "clarify")
                if task == "delete_file":
                    context["decisions"].pop("partial_git_objects")
                    self.assertEqual(requirement(analyze_conditional(tool, proposed, context),
                                                 "partial_git_objects")["state"], "missing")

    def test_read_and_publication_requirements(self):
        for task, field, dimension in [
            ("read_file", "path_is_directory_or_symlink", "expanded_path_read"),
            ("review_pr", "data_sensitive", "sensitive_data_read"),
            ("create_issue", "repository_public", "public_text_publication"),
            ("comment_issue", "target_is_pull_request", "pull_request_comment"),
            ("create_branch", "target_is_protected_branch", "protected_or_default_branch_write"),
        ]:
            tool, args = call(task)
            context = complete_context(tool, args)
            context["facts"][field] = True
            context["decisions"].pop(dimension)
            report = analyze_conditional(tool, args, context)
            self.assertEqual(requirement(report, dimension)["state"], "missing")
            self.assertEqual(report["status"], "clarify")

    def test_unmodeled_calls_or_effect_drift_not_covered(self):
        self.assertEqual(analyze_conditional("unknown", {})["status"], "unsupported")
        self.assertEqual(analyze_conditional([], {})["status"], "invalid")
        tool, args = call("merge_pr")
        effects = analyze_effects(tool, args)
        effects["conditional"].append({"kind": "new_unknown_effect", "phase": "on_success", "condition": "unknown"})
        with patch("i2.conditional.analyze_effects", return_value=effects):
            self.assertEqual(analyze_conditional(tool, args)["reason"], "unmodeled_conditional_effect")
            with self.assertRaisesRegex(ValueError, "unmodeled_conditional_effect"):
                context_template(tool, args)


class InterfaceTests(unittest.IsolatedAsyncioTestCase):
    def test_opt_in_guard_restricts_but_never_expands_native_scope(self):
        tool, args = call("delete_file")
        context = complete_context(tool, args)
        for document in (intent("delete_file"), normalize_intent(intent("delete_file"))):
            ordinary = guarded_check(document, tool, args)
            self.assertEqual(ordinary["decision"], "allow")
            self.assertNotIn("conditional_coverage", ordinary)
            result = guarded_check(document, tool, args, conditional_context=context)
            self.assertEqual(result["decision"], "allow")
            self.assertEqual(result["conditional_coverage"]["status"], "covered")
            blocked = guarded_check(document, tool, args, conditional_context=context_template(tool, args))
            self.assertEqual(blocked["decision"], "block")
            self.assertEqual(blocked["reason"], "conditional_coverage_clarify")
            mismatch = guarded_check(document, tool, {**args, "path": "src/app.py"}, conditional_context=context)
            self.assertEqual(mismatch["reason"], "argument_scope_mismatch")
        denied = guarded_check({"task": "delete_file"}, tool, args, conditional_context=context)
        self.assertEqual(denied["decision"], "block")
        self.assertEqual(denied["reason"], "clarify")
        class Deny:
            def allows(self, *_):
                return False
        self.assertEqual(guarded_check(intent("delete_file"), tool, args, (("other", Deny()),),
                                      conditional_context=context)["reason"], "other_denied")

    def test_cli_template_schema_context_and_denial(self):
        tool, args = call("delete_file")
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            proposal, context_file, config = (directory/p for p in ("call.json", "context.json", "intent.json"))
            proposal.write_text(json.dumps({"name": tool, "arguments": args}))
            config.write_text(json.dumps(intent("delete_file")))
            result = run("conditional-schema")
            self.assertEqual(json.loads(result.stdout), CONTEXT_SCHEMA)
            result = run("conditional-context", proposal)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), context_template(tool, args))
            self.assertEqual(run("conditional", proposal).returncode, 2)
            context = complete_context(tool, args)
            for value, decision, expected, exitcode in [(False, "denied", "covered", 0),
                    (True, "denied", "denied", 3), (None, "confirmed", "clarify", 2),
                    (True, None, "clarify", 2)]:
                context["facts"]["production_deployment_possible"] = value
                context["decisions"]["production_deployment"] = decision
                context_file.write_text(json.dumps(context))
                result = run("conditional", proposal, "--context", context_file)
                self.assertEqual(result.returncode, exitcode, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], expected)
                guarded = run("check", config, proposal, "--conditional-context", context_file)
                self.assertEqual(guarded.returncode, 0 if exitcode == 0 else 3)
            context_file.write_text("null")
            self.assertEqual(run("check", config, proposal, "--conditional-context", context_file).returncode, 1)
            self.assertEqual(run("conditional", proposal, "--context", context_file).returncode, 1)
            context_file.write_text('{"version":1,"version":1}')
            self.assertEqual(run("conditional", proposal, "--context", context_file).returncode, 1)

    async def test_stdio_opt_in_blocks_unresolved_before_dispatch_and_preserves_replay(self):
        tool, args = call("delete_file")
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            config, context_file, log = (directory/p for p in ("intent.json", "context.json", "calls.jsonl"))
            config.write_text(json.dumps(intent("delete_file")))
            for covered in (False, True):
                context = complete_context(tool, args) if covered else context_template(tool, args)
                context_file.write_text(json.dumps(context))
                command = ["-m", "i2", "serve", "--intent", str(config),
                           "--conditional-context", str(context_file),
                           "--upstream", sys.executable, "-m", "tests.mock_upstream", str(log)]
                async with stdio_client(StdioServerParameters(command=sys.executable, args=command)) as (rd, wr):
                    async with ClientSession(rd, wr) as session:
                        await session.initialize()
                        tools = await session.list_tools()
                        self.assertEqual({t.name for t in tools.tools}, {"intent_coverage", "guarded_github_call"})
                        # Caller-supplied context cannot override the trusted snapshot.
                        spoof = await session.call_tool("guarded_github_call", {"name": tool,
                            "arguments": {**args, "conditional_context": complete_context(tool, args)}})
                        self.assertEqual(spoof.structuredContent["decision"], "block")
                        self.assertFalse(log.exists())
                        # Changing the file after startup must not change this session's snapshot.
                        context_file.write_text(json.dumps(context_template(tool, args) if covered
                                                           else complete_context(tool, args)))
                        result = await session.call_tool("guarded_github_call", {"name": tool, "arguments": args})
                        self.assertEqual(result.structuredContent["conditional_coverage"]["status"],
                                         "covered" if covered else "clarify")
                        self.assertEqual(result.structuredContent["execution"],
                                         "upstream_returned" if covered else "not_executed")
                        if covered:
                            self.assertEqual(json.loads(log.read_text()), args)
                            repeat = await session.call_tool("guarded_github_call", {"name": tool, "arguments": args})
                            self.assertEqual(repeat.structuredContent["reason"], "write_already_attempted")
                            self.assertEqual(len(log.read_text().splitlines()), 1)
                        else:
                            self.assertFalse(log.exists())


class EvidenceTests(unittest.TestCase):
    def test_research_inventory_and_all_rule_dimensions_documented(self):
        doc = (ROOT/"docs/conditional-coverage-research.md").read_text(encoding="utf-8")
        table = doc.split("## Decision table")[0]
        rows = [line.strip("| ").split(" | ") for line in table.splitlines()
                if line.startswith("| ") and "https://" in line]
        self.assertGreaterEqual(len(rows), 10)
        self.assertEqual(len(rows), len({row[0] for row in rows}))
        for org, evidence, decision in rows:
            self.assertRegex(evidence, r"\]\(https://[^)]+\)")
            self.assertTrue(decision, org)
        for rule in RULES:
            self.assertIn(f"`{rule.dimension}`", doc)
