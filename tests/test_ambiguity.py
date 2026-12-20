"""Symbolic scope analysis: soundness checks and negative controls."""
from copy import deepcopy
from pathlib import Path
import json
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from i2.ambiguity import (AMBIGUITY_SCHEMA, MAX_CANDIDATES, MAX_RESOURCE_LENGTH,
                          MAX_PAYLOAD_BYTES, MAX_RULES, _fields, _regex, _solve,
                          analyze_ambiguity, evaluate_candidates, validate_ambiguity)
from i2.effects import MODELS, analyze_effects
from i2.engine import check_call
from i2.parser import MAX_INTEGER
from i2.policy import compare_scopes, compile_scope, MAX_CALLS
from i2.validator import CONTRACTS, StrictValidator
from tests.test_engine import call, intent

ROOT = Path(__file__).resolve().parents[1]


def rule(operation, **overrides):
    _, arguments = call(operation)
    where = {key: {"eq": arguments[key]} for key in MODELS[operation].fields}
    return {"operation": operation, "where": {**where, **overrides}}


def candidate(id_, allow=(), deny=()):
    return {"id": id_, "allow": list(allow), "deny": list(deny)}


def document(*candidates):
    return {"version": 1, "candidates": list(candidates)}


def pair(left, right, *, left_deny=(), right_deny=()):
    return document(candidate("a", left, left_deny), candidate("b", right, right_deny))


def witnesses(report):
    return [q for q in report["queries"] if q["status"] == "different"]


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=30)


class SchemaTests(unittest.TestCase):
    def test_all_operation_schemas_and_exact_variants(self):
        StrictValidator.check_schema(AMBIGUITY_SCHEMA)
        self.assertEqual(len(MODELS), 9)
        self.assertEqual(sum(len(m.tasks) for m in MODELS.values()), 10)
        doc = pair([rule(o) for o in MODELS], [])
        self.assertEqual(set(validate_ambiguity(doc)), set(MODELS))
        for op in MODELS:
            tool, args = call(op)
            self.assertEqual(evaluate_candidates(doc, {"name": tool, "arguments": args}), {"a": True, "b": False})

    def test_malformed_and_overbroad_predicates(self):
        valid = rule("delete_file")
        cases = [None, [], {"version": True, "candidates": []},
                 document(candidate("x"), candidate("x")),
                 document(*(candidate(str(i)) for i in range(MAX_CANDIDATES+1))),
                 pair([valid]*(MAX_RULES+1), []),
                 pair([{**valid, "where": {k:v for k,v in valid["where"].items() if k != "path"}}], []),
                 pair([{**valid, "where": {**valid["where"], "extra": {"eq": "a"}}}], []),
                 pair([rule("read_file", path={"eq": "../secret"})], []),
                 pair([rule("delete_file", path={"subtree": "cache/"})], []),
                 pair([rule("delete_file", path={"eq": "a"*(MAX_RESOURCE_LENGTH+1)})], []),
                 pair([rule("delete_file", path={"prefix": "\\evil"})], []),
                 pair([rule("delete_file", message={"any": True})], []),
                 pair([rule("delete_file", message={"prefix": "clean"})], []),
                 pair([rule("delete_file", message={"eq": "é"*(MAX_PAYLOAD_BYTES//2+1)})], []),
                 pair([rule("delete_file", path={"any": 1})], []),
                 pair([rule("delete_file", path={"eq": "cache", "any": True})], []),
                 pair([rule("review_pr", pullNumber={"eq": 1.0})], []),
                 pair([rule("review_pr", pullNumber={"eq": True})], []),
                 pair([rule("review_pr", pullNumber={"range": {"min": 9, "max": 1}})], []),
                 pair([rule("review_pr", pullNumber={"range": {"max": MAX_INTEGER+1}})], []),
                 pair([rule("review_pr", pullNumber={"prefix": "1"})], []),
                 pair([rule("close_issue", state_reason={"prefix": "com"})], []),
                 pair([rule("review_pr", repo={"subtree": "demo"})], []),
                 pair([rule("review_pr", pullNumber={"one_of": [1,1]})], [])]
        cycle = deepcopy(valid)
        cycle["where"]["path"] = cycle
        cases.append(pair([cycle], []))
        for invalid in cases:
            with self.subTest(kind=type(invalid)):
                with self.assertRaises(ValueError):
                    validate_ambiguity(invalid)

    def test_contract_drift_not_silently_approximated(self):
        doc = pair([rule("read_file")], [])
        changed = deepcopy(CONTRACTS["read_file"])
        changed["schema"]["properties"]["path"]["pattern"] = ".*"
        with patch.dict(CONTRACTS, read_file=changed):
            with self.assertRaisesRegex(ValueError, "unsupported_ambiguity_contract_schema"):
                validate_ambiguity(doc)
        doc = pair([rule("delete_file")], [])
        changed = deepcopy(CONTRACTS["delete_file"])
        changed["bindings"]["new_argument"] = "new_argument"
        with patch.dict(CONTRACTS, delete_file=changed):
            with self.assertRaisesRegex(ValueError, "unsupported_ambiguity_contract_drift"):
                validate_ambiguity(doc)

    def test_regex_translation_against_native_schema(self):
        import z3
        cases = {
            "path": ["cache", "cache/a", "cache2", "a//b", "/a", "a/", ".", "..", "...", "a/../b",
                     "a/./b", ".hidden", "a/...", "a b", "a\n", "a/b/."],
            "owner": ["example", ".", "a-b_", "_", "", "a/b", "a b", "é"],
            "branch": ["main", "feature/a", "a..", "a/", ".a", "/a", "é", "a b"],
            "ref": ["refs/heads/main", "refs/heads/feature/a", "refs/tags/main", "refs/heads/", "main"],
            "sha": ["a"*40, "A"*40, "g"*40, "a"*39, "f"*41],
        }
        operation = {"path": "delete_file", "owner": "delete_file", "branch": "delete_file",
                     "ref": "read_file", "sha": "update_file"}
        for field, values in cases.items():
            kind, schema = _fields(operation[field])[field]
            for value in values:
                with self.subTest(field=field, value=value):
                    solver = z3.Solver()
                    solver.add(z3.InRe(z3.StringVal(value), _regex(z3, kind)))
                    self.assertEqual(solver.check() == z3.sat, StrictValidator(schema).is_valid(value))


class SymbolicTests(unittest.TestCase):
    def test_integer_range_witness_far_beyond_finite_limit(self):
        top = 10**12
        doc = pair([rule("review_pr", pullNumber={"range": {"min": 1, "max": top}})],
                   [rule("review_pr", pullNumber={"range": {"max": top-1}})])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        witness, = witnesses(report)
        self.assertEqual(witness["witness"]["arguments"]["pullNumber"], top)
        self.assertGreater(top, MAX_CALLS)
        self.assertEqual(witness["hypothetical_membership"], {"a": True, "b": False})

    def test_symbolic_sha_enum_and_parser_integer_boundary(self):
        doc = pair([rule("merge_pr", pullNumber={"range": {"min": MAX_INTEGER}},
                         expectedHeadSha={"any": True}, merge_method={"any": True})], [])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        witness, = witnesses(report)
        args = witness["witness"]["arguments"]
        self.assertEqual(args["pullNumber"], MAX_INTEGER)
        self.assertRegex(args["expectedHeadSha"], r"^[0-9a-fA-F]{40}$")
        self.assertIn(args["merge_method"], ("merge", "squash", "rebase"))

    def test_range_union_and_deny_equivalence(self):
        all_ids = rule("review_pr", pullNumber={"range": {"max": 1000000}})
        removed = rule("review_pr", pullNumber={"range": {"min": 51, "max": 100}})
        doc = pair([all_ids], [rule("review_pr", pullNumber={"range": {"max": 50}}),
                                rule("review_pr", pullNumber={"range": {"min": 101, "max": 1000000}})],
                   left_deny=[removed])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "equivalent")
        self.assertTrue(report["complete"])
        self.assertEqual(report["counts"]["different"], 0)
        self.assertEqual(report["counts"]["no_difference"], 2)

    def test_component_subtree_not_lexical_prefix(self):
        doc = pair([rule("delete_file", path={"subtree": "cache"})],
                   [rule("delete_file", path={"prefix": "cache"})])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        witness, = witnesses(report)
        path = witness["witness"]["arguments"]["path"]
        self.assertTrue(path.startswith("cache"))
        self.assertFalse(path == "cache" or path.startswith("cache/"))
        self.assertEqual(witness["hypothetical_membership"], {"a": False, "b": True})

    def test_deny_overrides_and_scope_order_do_not_matter(self):
        allow = rule("delete_file", path={"subtree": "cache"})
        denied = rule("delete_file", path={"subtree": "cache/private"})
        doc = pair([allow, denied], [allow], left_deny=[denied], right_deny=[denied])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "equivalent")
        self.assertTrue(report["complete"])
        tool, args = call("delete_file")
        for path, expected in [("cache/private/a", False), ("cache", True), ("cache/private2/a", True)]:
            self.assertEqual(evaluate_candidates(doc, {"name": tool, "arguments": {**args, "path": path}}),
                             {"a": expected, "b": expected})

    def test_multiple_candidates_and_directions(self):
        doc = document(candidate("a", [rule("review_pr", pullNumber={"eq": 1})]),
                       candidate("b", [rule("review_pr", pullNumber={"eq": 2})]),
                       candidate("c", [rule("review_pr", pullNumber={"one_of": [1,2]})]))
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        self.assertEqual({q["candidate"] for q in witnesses(report)}, {"a", "b", "c"})
        for q in witnesses(report):
            self.assertTrue(q["hypothetical_membership"][q["candidate"]])
            self.assertIn(False, q["hypothetical_membership"].values())

    def test_all_operations_and_unicode_payload_exactness(self):
        rules = [rule(op) for op in MODELS]
        special = "literal \\u{41} é 🧪 \n text"
        rules.append(rule("create_issue", body={"eq": special}))
        doc = pair(rules, [rule("create_issue")])
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"], report["counts"])
        self.assertEqual({q["operation"] for q in witnesses(report)}, set(MODELS))
        create = next(q for q in witnesses(report) if q["operation"] == "create_issue")
        self.assertEqual(create["witness"]["arguments"]["body"], special)
        for q in witnesses(report):
            self.assertEqual(analyze_effects(q["witness"]["name"], q["witness"]["arguments"])["status"], "modeled")

    def test_empty_allow_and_identical_scopes(self):
        self.assertEqual(analyze_ambiguity(pair([], []))["status"], "equivalent")
        same = [rule("read_file", path={"subtree": "docs"})]
        report = analyze_ambiguity(pair(same, deepcopy(same)))
        self.assertEqual(report["status"], "equivalent")
        self.assertTrue(report["complete"])


class SafetyTests(unittest.TestCase):
    def test_workflow_partition_prevents_ordinary_witness_hiding_workflow_difference(self):
        doc = json.loads((ROOT/"examples/ambiguity-cleanup.json").read_text())
        report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertTrue(report["complete"])
        by_partition = {q["partition"]: q for q in witnesses(report)}
        self.assertEqual(set(by_partition), {"workflow_definition", "other_path"})
        workflow = by_partition["workflow_definition"]
        self.assertEqual(workflow["hypothetical_membership"], {"cache_only": False, "all_except_source": True})
        self.assertIn("workflow_definition_removed", {x["kind"] for x in workflow["effects"]["conditional"]})
        self.assertFalse(report["authorization_evaluated"])

    def test_unknown_and_bad_solver_witness_are_not_equivalence(self):
        doc = pair([rule("review_pr")], [])
        with patch("i2.ambiguity._solve", return_value=("unknown", None)):
            report = analyze_ambiguity(doc)
            self.assertEqual(report["status"], "inconclusive")
            self.assertFalse(report["complete"])
        tool, args = call("review_pr")
        wrong = {"name": tool, "arguments": {**args, "pullNumber": args["pullNumber"]+1}}
        with patch("i2.ambiguity._solve", return_value=("different", wrong)):
            report = analyze_ambiguity(doc)
            self.assertEqual(report["status"], "inconclusive")
            self.assertEqual(report["queries"][0]["reason"], "witness_validation_failed")
            self.assertNotIn("witness", report["queries"][0])

    def test_partial_results_preserve_conclusive_difference(self):
        doc = pair([rule("review_pr", pullNumber={"eq": 1})], [rule("review_pr", pullNumber={"eq": 2})])
        def partially_solve(symbolic, condition, deadline):
            if not getattr(partially_solve, "done", False):
                partially_solve.done = True
                return _solve(symbolic, condition, deadline)
            return "unknown", None
        with patch("i2.ambiguity._solve", side_effect=partially_solve):
            report = analyze_ambiguity(doc)
        self.assertEqual(report["status"], "ambiguous")
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["unknown"], 1)
        self.assertEqual(report["counts"]["different"], 1)

    def test_outside_domain_and_no_authority(self):
        doc = pair([rule("delete_file", path={"any": True})], [])
        tool, args = call("delete_file")
        witness = {"name": tool, "arguments": args}
        self.assertTrue(evaluate_candidates(doc, witness)["a"])
        self.assertEqual(check_call(doc, tool, args)["decision"], "block")
        self.assertEqual(check_call(intent("delete_file"), tool, {**args, "path": "other"})["decision"], "block")
        self.assertEqual(check_call(intent("delete_file"), tool, args)["decision"], "allow")
        with self.assertRaisesRegex(ValueError, "outside_ambiguity_domain"):
            evaluate_candidates(doc, {"name": tool, "arguments": {**args, "path": "a"*(MAX_RESOURCE_LENGTH+1)}})
        with patch.dict(sys.modules, {"z3": None}):
            with self.assertRaisesRegex(ValueError, "Z3 unavailable"):
                analyze_ambiguity(doc)

    def test_expired_budget_is_unknown(self):
        with patch("i2.ambiguity.TOTAL_TIMEOUT_MS", 0):
            report = analyze_ambiguity(pair([rule("review_pr")], []))
        self.assertEqual(report["status"], "inconclusive")
        self.assertFalse(report["complete"])


class InterfaceTests(unittest.TestCase):
    def test_cli_schema_and_examples(self):
        result = run("ambiguity-schema")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), AMBIGUITY_SCHEMA)
        result = run("ambiguity", ROOT/"examples/ambiguity-cleanup.json")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "ambiguous")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"scope.json"
            path.write_text(json.dumps(pair([], [])))
            self.assertEqual(run("ambiguity", path).returncode, 0)
            path.write_text('{"version":1,"version":1,"candidates":[]}')
            result = run("ambiguity", path)
            self.assertEqual(result.returncode, 1)
            self.assertIn("duplicate_key", result.stderr)

    def test_legacy_comparison_still_finite_and_unchanged(self):
        result = compare_scopes(intent("delete_file"), intent("delete_file"))
        self.assertEqual(result["domain"], "finite_modeled_requests")
        self.assertEqual(result["status"], "equivalent")
        self.assertEqual(len(compile_scope(intent("delete_file"))), 1)


class EvidenceTests(unittest.TestCase):
    def test_primary_evidence_inventory_and_non_overlap(self):
        doc = (ROOT/"docs/symbolic-ambiguity-research.md").read_text(encoding="utf-8")
        table = doc.split("## Modeled semantics")[0]
        rows = [line.strip("| ").split(" | ") for line in table.splitlines()
                if line.startswith("| ") and "https://" in line]
        self.assertGreaterEqual(len(rows), 10)
        self.assertEqual(len(rows), len({row[0] for row in rows}))
        for organization, evidence, decision in rows:
            self.assertRegex(evidence, r"\]\(https://[^)]+\)")
            self.assertTrue(decision, organization)
        for item in ("Cedar", "CheckNoNewAccess", "jsonsubschema", "Progent", "finite", "unknown"):
            self.assertIn(item, doc)
