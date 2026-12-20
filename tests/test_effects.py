"""Regression tests for prospective effects, independent of authorization."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from i2.effects import MODELS, analyze_effects
from i2.engine import check_call
from i2.integrations import guarded_check
from i2.intent import normalize_intent
from i2.validator import CONTRACTS
from tests.test_engine import TASKS, call, intent

ROOT = Path(__file__).resolve().parents[1]


def kinds(report, section):
    return {effect["kind"] for effect in report[section]}


class CatalogTests(unittest.TestCase):
    def test_all_tasks_map_to_nine_variants(self):
        self.assertEqual(len(MODELS), 9)
        self.assertEqual(set(TASKS), {t for m in MODELS.values() for t in m.tasks})
        self.assertEqual(sum(len(m.tasks) for m in MODELS.values()), 10)
        for task in TASKS:
            with self.subTest(task=task):
                report = analyze_effects(*call(task))
                self.assertEqual(report["status"], "modeled")
                self.assertEqual(report["operation"], "delete_file" if task == "clean_repository" else task)
                self.assertIn(task, report["tasks"])
                self.assertEqual(report["mode"], "write" if "approval" in CONTRACTS[task] else "read")
                self.assertTrue(report["direct"])
                self.assertTrue(report["unknowns"])
                self.assertTrue(report["sources"])

    def test_extra_missing_and_wrong_type_arguments(self):
        for task in TASKS:
            tool, args = call(task)
            mutations = [{**args, "readOnlyHint": True}]
            for key in args:
                mutations.extend([{**args, key: None}, {k: v for k, v in args.items() if k != key}])
            for changed in mutations:
                with self.subTest(task=task, keys=changed.keys()):
                    report = analyze_effects(tool, changed)
                    self.assertNotEqual(report["status"], "modeled")
                    self.assertEqual(report["direct"], [])
                    self.assertEqual(report["conditional"], [])
                    self.assertTrue(report["unknowns"])

    def test_methods_and_type_strictness(self):
        for task, changed in [
            ("review_pr", {"method": "get_files"}), ("close_issue", {"state": "open"}),
            ("create_issue", {"method": "delete"}), ("review_pr", {"pullNumber": 7.0}),
            ("review_pr", {"pullNumber": True}), ("read_file", {"path": "../secret"}),
            ("merge_pr", {"expectedHeadSha": "bad"}), ("delete_file", {"branch": ""}),
        ]:
            tool, args = call(task)
            self.assertNotEqual(analyze_effects(tool, {**args, **changed})["status"], "modeled")
        self.assertEqual(analyze_effects("unmodeled", {})["status"], "unsupported")
        self.assertEqual(analyze_effects([], {})["status"], "invalid")
        self.assertEqual(analyze_effects("delete_file", [])["status"], "invalid")
        cycle = {}
        cycle["cycle"] = cycle
        self.assertEqual(analyze_effects("delete_file", cycle)["status"], "invalid")

    def test_contract_shape_drift_is_explicitly_unknown(self):
        altered = deepcopy(CONTRACTS["delete_file"])
        altered["bindings"]["force"] = "force"
        with patch.dict(CONTRACTS, delete_file=altered):
            report = analyze_effects(*call("delete_file"))
            self.assertEqual(report["reason"], "effect_contract_drift")
            self.assertEqual(report["status"], "unsupported")
        altered = deepcopy(CONTRACTS["clean_repository"])
        altered["schema"]["properties"]["allowed_paths"]["items"] = {"type": "string"}
        with patch.dict(CONTRACTS, clean_repository=altered):
            self.assertEqual(analyze_effects(*call("delete_file"))["reason"], "effect_contract_drift")


class EffectTests(unittest.TestCase):
    def test_merge_effects_are_conditional_not_observed(self):
        report = analyze_effects(*call("merge_pr"))
        self.assertEqual(kinds(report, "direct"), {"pull_request_merged", "base_branch_ref_advanced"})
        self.assertTrue({"head_branch_deleted", "linked_issues_closed", "external_automation_or_deployment",
                         "github_actions_workflow", "github_actions_pull_request_closed_workflow"}
                        <= kinds(report, "conditional"))
        self.assertIn("base_commit", report["unknowns"])
        self.assertIn("changed_paths_and_contents", report["unknowns"])
        self.assertNotIn("base_branch", report["target"])
        self.assertEqual(report["target"]["expectedHeadSha"], "b"*40)
        self.assertTrue(report["prospective"])
        self.assertFalse(report["authorization_evaluated"])
        for item in report["conditional"]:
            self.assertTrue(item["condition"])
            self.assertEqual(item["phase"], "on_success")

    def test_delete_partial_failure_and_cleanup_alias(self):
        report = analyze_effects(*call("delete_file"))
        partial = next(e for e in report["conditional"] if e["phase"] == "during_attempt")
        self.assertEqual(partial["kind"], "git_tree_or_commit_created_before_ref_update")
        self.assertIn("branch_ref_advanced", kinds(report, "direct"))
        self.assertIn("current_blob_and_branch_head", report["unknowns"])
        self.assertEqual(report, analyze_effects(*call("clean_repository")))

    def test_reads_and_issue_variants(self):
        read = analyze_effects(*call("read_file"))
        self.assertIn("resource_kind_and_contents", read["unknowns"])
        self.assertIn("repository_path_data_returned", kinds(read, "direct"))
        diff = analyze_effects(*call("review_pr"))
        self.assertIn("pull_request_diff_returned", kinds(diff, "direct"))
        for task, event in [("create_issue", "issues_opened"), ("comment_issue", "issue_comment_created"),
                            ("close_issue", "issues_closed")]:
            report = analyze_effects(*call(task))
            self.assertIn(f"github_actions_{event}_workflow", kinds(report, "conditional"))
            self.assertIn("notifications", kinds(report, "conditional"))
            self.assertNotIn("branch_ref_advanced", kinds(report, "direct"))
        self.assertIn("target_issue_exists", analyze_effects(*call("close_issue"))["unknowns"])
        self.assertIn("issue_state_set_closed", kinds(analyze_effects(*call("close_issue")), "direct"))
        self.assertIn("source_commit", analyze_effects(*call("create_branch"))["unknowns"])

    def test_workflow_path_exact_match(self):
        for task, kind in [("update_file", "workflow_definition_changed"),
                           ("delete_file", "workflow_definition_removed")]:
            tool, args = call(task)
            for path in (".github/workflows/deploy.yml", ".github/workflows/build.yaml"):
                report = analyze_effects(tool, {**args, "path": path})
                self.assertIn(kind, kinds(report, "conditional"))
                self.assertIn("workflow_definition_semantics", report["unknowns"])
            for path in ("docs/.github/workflows/deploy.yml", ".github/workflows/nested/deploy.yml",
                         ".github/workflows/deploy.txt", ".github/workflows2/deploy.yml"):
                self.assertNotIn(kind, kinds(analyze_effects(tool, {**args, "path": path}), "conditional"))

    def test_payload_not_reflected_and_deterministic(self):
        for task in ("create_issue", "comment_issue", "update_file", "delete_file"):
            tool, args = call(task)
            for key in ("title", "body", "content", "message"):
                if key in args:
                    args[key] = "private-payload-" + key
            report = analyze_effects(tool, args)
            self.assertEqual(report["status"], "modeled")
            self.assertNotIn("private-payload-", json.dumps(report))
            self.assertEqual(report, analyze_effects(tool, dict(reversed(list(args.items())))))
            report["direct"].clear()
            self.assertTrue(analyze_effects(tool, args)["direct"])


class InterfaceTests(unittest.TestCase):
    def test_existing_authorization_decisions_and_canonical_intent(self):
        for task in TASKS:
            tool, args = call(task)
            for document in (intent(task), normalize_intent(intent(task)), {"task": task}):
                for proposal in (args, {**args, "owner": "other"}):
                    expected = check_call(document, tool, proposal)
                    actual = guarded_check(document, tool, proposal)
                    self.assertEqual(actual.pop("effects"), analyze_effects(tool, proposal))
                    self.assertEqual(actual, expected)
        class Deny:
            def allows(self, *_):
                return False
        result = guarded_check(intent("merge_pr"), *call("merge_pr"), (("test", Deny()),))
        self.assertEqual(result["decision"], "block")
        self.assertEqual(result["reason"], "test_denied")
        self.assertEqual(result["effects"]["status"], "modeled")

    def test_cli_effects_exit_codes(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/"call.json"
            tool, args = call("merge_pr")
            for name, arguments, status, code in [
                (tool, args, "modeled", 0), (tool, {**args, "extra": 1}, "invalid", 1),
                ("unknown", args, "unsupported", 2),
            ]:
                file.write_text(json.dumps({"name": name, "arguments": arguments}))
                result = subprocess.run([sys.executable, "-m", "i2", "effects", str(file)],
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], status)
            file.write_text('{"name":"x","name":"y","arguments":{}}')
            result = subprocess.run([sys.executable, "-m", "i2", "effects", str(file)],
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 1)
            self.assertIn("duplicate_key", result.stderr)


class EvidenceTests(unittest.TestCase):
    def test_primary_evidence_inventory_and_model_source_ids(self):
        doc = (ROOT/"docs/tool-effect-research.md").read_text(encoding="utf-8")
        table = doc.split("## Model source identifiers")[0]
        rows = [line.strip("| ").split(" | ") for line in table.splitlines()
                if line.startswith("| ") and "https://" in line]
        self.assertGreaterEqual(len(rows), 10)
        self.assertEqual(len(rows), len({row[0] for row in rows}))
        for org, evidence, decision in rows:
            self.assertRegex(evidence, r"\]\(https://[^)]+\)")
            self.assertTrue(decision, org)
        identifiers = set(re.findall(r"^- `([^\x60]+)`:", doc, re.M))
        self.assertTrue({source for model in MODELS.values() for source in model.sources} <= identifiers)
