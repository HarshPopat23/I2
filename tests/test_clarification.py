"""Risk planner regressions, using the existing analyzers as real oracles."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from i2.clarification import plan_clarifications, plan_scope_clarifications
from i2.conditional import analyze_conditional, context_template
from i2.engine import check_call
from i2.integrations import guarded_check
from i2.intent import normalize_intent
from tests.test_ambiguity import candidate, document, pair, rule
from tests.test_engine import TASKS, call, intent

ROOT = Path(__file__).resolve().parents[1]


def proposal(task):
    name, arguments = call(task)
    return {"name": name, "arguments": arguments}


def context(task):
    return context_template(*call(task))


def by_id(report, id_):
    return next(q for q in report["questions"] if q["id"] == id_)


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=25)


class PlannerTests(unittest.TestCase):
    def test_scope_before_base_write_consent(self):
        doc = intent("clean_repository")
        del doc["confirmed"]["protected_paths"]
        del doc["confirmed"]["approve_write"]
        report = plan_clarifications(doc)
        self.assertEqual(report["status"], "clarify")
        self.assertEqual(report["deferred_dimensions"], ["approve_write"])
        self.assertEqual([q["dimension"] for q in report["questions"]], ["protected_paths"])
        doc["confirmed"]["protected_paths"] = ["src"]
        report = plan_clarifications(doc)
        self.assertEqual([q["dimension"] for q in report["questions"]], ["approve_write"])
        self.assertFalse(check_call(doc, *call("clean_repository"))["decision"] == "allow")

    def test_conflicting_canonical_constraint_preserved(self):
        doc = json.loads((ROOT/"examples/review-conflicting.json").read_text())
        q = by_id(plan_clarifications(doc), "intent:pullNumber")
        self.assertEqual(q["reason"], "conflicting")

    def test_shared_fact_once_and_counterfactual_counts(self):
        doc, proposed, ctx = intent("merge_pr"), proposal("merge_pr"), context("merge_pr")
        report = plan_clarifications(doc, proposed, context=ctx)
        questions = report["questions"]
        self.assertEqual(len({q["id"] for q in questions}), len(questions))
        q = by_id(report, "fact:target_is_default_branch")
        self.assertEqual(q["affected_dimensions"],
                         ["linked_issue_closure", "protected_or_default_branch_write"])
        self.assertEqual(q["outcomes"]["yes"]["resolved_applicability"], ["protected_or_default_branch_write"])
        self.assertEqual(q["outcomes"]["yes"]["new_confirmation_needed"], ["protected_or_default_branch_write"])
        self.assertEqual(q["outcomes"]["no"]["resolved_applicability"], ["linked_issue_closure"])
        self.assertEqual(q["outcomes"]["no"]["new_confirmation_needed"], [])
        self.assertEqual(q["guaranteed_resolution"]["high"], 1)
        self.assertEqual(q["guaranteed_resolution"]["critical"], 0)
        self.assertEqual(q["total_branch_resolution"]["critical"], 1)
        self.assertEqual(q["outcomes"]["unknown"]["resolved_applicability"], [])
        self.assertLess(questions.index(q),
                        questions.index(by_id(report, "fact:target_is_protected_branch")))

    def test_every_counterfactual_matches_native_report(self):
        for task in TASKS:
            with self.subTest(task=task):
                doc, p, ctx = intent(task), proposal(task), context(task)
                initial = analyze_conditional(*call(task), ctx)
                initial_unknown = {r["dimension"] for r in initial["requirements"] if r["state"] == "unknown"}
                report = plan_clarifications(doc, p, context=ctx)
                for q in report["questions"]:
                    if q["kind"] != "fact":
                        continue
                    for label, value in (("yes", True), ("no", False), ("unknown", None)):
                        changed = deepcopy(ctx)
                        changed["facts"][q["fact"]] = value
                        native = analyze_conditional(*call(task), changed)
                        actual = q["outcomes"][label]
                        self.assertEqual(actual["remaining_unknown"], native["coverage"]["unknown"])
                        self.assertEqual(actual["remaining_missing"], native["coverage"]["missing"])
                        self.assertEqual(actual["hypothetical_status"], native["status"])
                        self.assertEqual(actual["resolved_applicability"],
                                         sorted(r["dimension"] for r in native["requirements"]
                                                if r["dimension"] in initial_unknown and r["applicability"] != "unknown"))

    def test_rerank_after_fact_no_approval_inferred(self):
        doc, p, ctx = intent("merge_pr"), proposal("merge_pr"), context("merge_pr")
        ctx["facts"]["target_is_default_branch"] = True
        report = plan_clarifications(doc, p, context=ctx)
        self.assertNotIn("fact:target_is_default_branch", [q["id"] for q in report["questions"]])
        q = by_id(report, "confirmation:protected_or_default_branch_write")
        self.assertEqual(q["answer_options"], ["confirmed", "denied", "unknown"])
        self.assertIsNone(ctx["decisions"]["protected_or_default_branch_write"])
        ctx["decisions"]["protected_or_default_branch_write"] = "confirmed"
        self.assertNotIn(q["id"], [x["id"] for x in plan_clarifications(doc, p, context=ctx)["questions"]])

    def test_complete_context_no_questions(self):
        ctx = context("read_file")
        ctx["facts"] = dict.fromkeys(ctx["facts"], False)
        report = plan_clarifications(intent("read_file"), proposal("read_file"), context=ctx)
        self.assertEqual((report["status"], report["questions"]), ("covered", []))
        self.assertTrue(report["native_scope_checked"])


class ScopeTests(unittest.TestCase):
    def test_workflow_witness_higher_than_ordinary_path(self):
        doc = json.loads((ROOT/"examples/ambiguity-cleanup.json").read_text())
        report = plan_scope_clarifications(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        self.assertEqual(len(report["questions"]), 2)
        first, second = report["questions"]
        self.assertEqual(first["partition"], "workflow_definition")
        self.assertEqual(first["known_applicable_risk"], "critical")
        self.assertEqual(second["partition"], "other_path")
        self.assertEqual(first["separated_candidate_pairs"], 1)
        self.assertEqual(first["guaranteed_candidate_elimination_if_binary_answer"], 1)
        self.assertIn("neither_or_unknown", first["answer_options"])

    def test_balanced_partition_preferred_at_equal_risk(self):
        a = rule("review_pr", pullNumber={"eq": 1})
        b = rule("review_pr", pullNumber={"eq": 2})
        doc = document(candidate("a", [a]), candidate("b", [a]),
                       candidate("c", [b]), candidate("d"))
        report = plan_scope_clarifications(doc)
        first = report["questions"][0]
        self.assertEqual(first["target"]["pullNumber"], 1)
        self.assertEqual(first["separated_candidate_pairs"], 4)
        self.assertEqual(first["guaranteed_candidate_elimination_if_binary_answer"], 2)
        self.assertEqual(len({q["id"] for q in report["questions"]}), len(report["questions"]))
        self.assertTrue(any(q["separated_candidate_pairs"] == 3 for q in report["questions"]))

    def test_equivalent_and_inconclusive_distinguished(self):
        doc = pair([rule("review_pr")], [rule("review_pr")])
        report = plan_scope_clarifications(doc)
        self.assertEqual((report["status"], report["questions"]), ("equivalent", []))
        with patch("i2.ambiguity._solve", return_value=("unknown", None)):
            report = plan_scope_clarifications(doc)
        self.assertEqual((report["status"], report["complete"], report["questions"]),
                         ("inconclusive", False, []))

    def test_partial_solver_unknown_visible(self):
        from i2.ambiguity import _solve
        doc = pair([rule("review_pr"), rule("read_file")], [])
        def partial(symbolic, condition, deadline):
            return ("unknown", None) if symbolic.operation == "read_file" else _solve(symbolic, condition, deadline)
        with patch("i2.ambiguity._solve", side_effect=partial):
            report = plan_scope_clarifications(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertFalse(report["complete"])
        self.assertGreater(report["query_counts"]["unknown"], 0)
        self.assertTrue(report["questions"])

    def test_scope_payload_not_echoed_and_alternatives_unchanged(self):
        doc = pair([rule("create_issue", title={"eq": "secret-marker-title"},
                         body={"eq": "secret-marker-body"})], [])
        before = deepcopy(doc)
        report = plan_scope_clarifications(doc)
        self.assertEqual(doc, before)
        self.assertNotIn("secret-marker", json.dumps(report))
        self.assertTrue(report["questions"][0]["payload_omitted"])
        self.assertFalse(report["authorization_evaluated"])
        self.assertFalse(report["state_verified"])


class SafetyTests(unittest.TestCase):
    def test_denial_invalid_unsupported_and_mismatch_halt(self):
        task = "clean_repository"
        doc, p = intent(task), proposal(task)
        denied = deepcopy(doc)
        denied["confirmed"]["approve_write"] = False
        denied_overlap = deepcopy(doc)
        denied_overlap["confirmed"]["protected_paths"] = ["cache.tmp"]
        wrong_path = deepcopy(p)
        wrong_path["arguments"]["path"] = "src"
        unsupported = {"name": "unknown", "arguments": {}}
        cases = [(denied, p, "denied"), (denied_overlap, p, "denied"),
                 ({"task":"unknown"}, p, "invalid"), (doc, unsupported, "unsupported"),
                 (doc, proposal("merge_pr"), "blocked"), (doc, wrong_path, "blocked"),
                 (doc, None, "invalid")]
        for i, c, status in cases:
            with self.subTest(status=status):
                r = plan_clarifications(i, c)
                self.assertEqual(r["status"], status)
                self.assertEqual(r["questions"], [])

    def test_stale_invalid_and_denied_context_halt(self):
        doc, p, ctx = intent("merge_pr"), proposal("merge_pr"), context("merge_pr")
        stale = deepcopy(ctx)
        stale["call_digest"] = "0"*64
        denied = deepcopy(ctx)
        denied["decisions"]["production_deployment"] = "denied"
        for c, status in ((stale, "invalid"), (None, "invalid"), (denied, "denied")):
            r = plan_clarifications(doc, p, context=c)
            self.assertEqual((r["status"], r["questions"]), (status, []))
        self.assertEqual(plan_clarifications(doc, context=ctx)["status"], "invalid")

    def test_suggested_values_not_confirmed_or_echoed(self):
        doc = intent("create_issue")
        del doc["confirmed"]["body"]
        doc["suggested"] = {"body": "secret-marker-body"}
        before = deepcopy(doc)
        report = plan_clarifications(doc, proposal("create_issue"))
        self.assertEqual(doc, before)
        self.assertEqual(report["phase"], "intent")
        self.assertNotIn("secret-marker", json.dumps(report))
        self.assertEqual(by_id(report, "intent:body")["reason"], "unconfirmed_suggestion")
        self.assertFalse(report["native_scope_checked"])

    def test_planning_does_not_modify_inputs_or_grant_guarded_call(self):
        doc, p, ctx = intent("merge_pr"), proposal("merge_pr"), context("merge_pr")
        before = deepcopy((doc, p, ctx))
        r = plan_clarifications(doc, p, context=ctx)
        self.assertEqual((doc, p, ctx), before)
        self.assertFalse(r["authorization_evaluated"])
        self.assertEqual(guarded_check(doc, *call("merge_pr"), [], conditional_context=ctx)["decision"], "block")

    def test_all_modeled_tasks_and_canonical_input(self):
        for task in TASKS:
            with self.subTest(task=task):
                legacy = intent(task)
                canonical = normalize_intent(legacy)
                a = plan_clarifications(legacy, proposal(task))
                b = plan_clarifications(canonical, proposal(task))
                self.assertEqual(a, b)
                self.assertTrue(a["questions"])
                self.assertTrue(a["native_scope_checked"])


class InterfaceTests(unittest.TestCase):
    def test_cli_examples_and_exit_status(self):
        incomplete = run("clarify", ROOT/"examples/cleanup-incomplete.json")
        self.assertEqual(incomplete.returncode, 2, incomplete.stderr)
        self.assertEqual(json.loads(incomplete.stdout)["deferred_dimensions"], ["approve_write"])
        matching = run("clarify", ROOT/"examples/cleanup-confirmed.json",
                       "--call", ROOT/"examples/delete-cache-call.json")
        self.assertEqual(matching.returncode, 2, matching.stderr)
        self.assertEqual(json.loads(matching.stdout)["phase"], "conditional")
        mismatch = run("clarify", ROOT/"examples/cleanup-confirmed.json",
                       "--call", ROOT/"examples/delete-source-call.json")
        self.assertEqual(mismatch.returncode, 3, mismatch.stderr)
        self.assertEqual(json.loads(mismatch.stdout)["questions"], [])
        symbolic = run("clarify-scopes", ROOT/"examples/ambiguity-cleanup.json")
        self.assertEqual(symbolic.returncode, 2, symbolic.stderr)
        self.assertEqual(json.loads(symbolic.stdout)["questions"][0]["partition"], "workflow_definition")

    def test_cli_bad_json_and_context(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp)/"bad.json"
            file.write_text('{"x":1,"x":2}')
            self.assertEqual(run("clarify", file).returncode, 1)
            self.assertEqual(run("clarify-scopes", file).returncode, 1)
            file.write_text("null")
            r = run("clarify", ROOT/"examples/cleanup-confirmed.json", "--context", file)
            self.assertEqual(r.returncode, 1)


class EvidenceTests(unittest.TestCase):
    def test_primary_sources_and_limits(self):
        text = (ROOT/"docs/risk-clarification-research.md").read_text()
        rows = re.findall(r"^\| ([^|]+) \| .*https://", text, re.M)
        self.assertGreaterEqual(len(set(rows)), 10)
        for keyword in ("SAGE-Agent", "ClarifyBench", "not new research", "not a probability", "No natural-language"):
            self.assertIn(keyword, " ".join(text.split()))
