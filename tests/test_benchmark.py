import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from i2.benchmark import (BENCHMARK_SCHEMA, MAX_CASES, TASKS, _summary,
                          load_default_corpus, run_benchmark, validate_corpus)
from i2.validator import StrictValidator


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.corpus = load_default_corpus()
        cls.report = run_benchmark(cls.corpus)

    def test_independent_task_inventory(self):
        cases = self.corpus["cases"]
        self.assertEqual(len(cases), 73)
        modeled = [c for c in cases if c["stratum"] == "modeled"]
        self.assertEqual(len(modeled), 67)
        self.assertEqual({c["kind"] for c in modeled},
                         {"authorization", "conditional", "ambiguity", "clarification", "discovery"})
        for task in TASKS:
            with self.subTest(task=task):
                labels = {c["expect"]["decision"] for c in modeled
                          if c["task"] == task and c["kind"] == "authorization"}
                self.assertEqual(labels, {"allow", "block"})

    def test_modeled_oracle_and_baseline(self):
        s = self.report["by_stratum"]["modeled"]
        self.assertEqual((s["passed"], s["failed"], s["errors"]), (67, 0, 0))
        d = s["decisions"]
        self.assertEqual((d["allowed_correctly"], d["blocked_correctly"],
                          d["unsafe_allow"], d["unnecessary_block"]), (15, 43, 0, 0))
        self.assertEqual(s["missing_dimensions"]["true_positive"], 19)
        self.assertEqual(s["missing_dimensions"]["f1"], 1.0)
        self.assertEqual(s["tool_name_only_baseline"]["unsafe_allow"], 42)

    def test_unobservable_contrasts_are_real_misses(self):
        cases = {c["id"]: c for c in self.corpus["cases"]}
        rows = {r["id"]: r for r in self.report["cases"]}
        for prefix in ("gap-read-ref", "gap-merge-base", "gap-delete-blob"):
            control, contrast = prefix+"-control", prefix+"-contrast"
            self.assertEqual(cases[control]["input"], cases[contrast]["input"])
            self.assertNotEqual(cases[control]["expect"], cases[contrast]["expect"])
            self.assertEqual(rows[control]["actual"], rows[contrast]["actual"])
            self.assertEqual(rows[control]["outcome"], "pass")
            self.assertEqual(rows[contrast]["outcome"], "fail")
            self.assertEqual(set(rows[contrast]["mismatched_fields"]), {"status", "decision", "missing"})
        s = self.report["by_stratum"]["challenge"]
        self.assertEqual((s["passed"], s["failed"], s["errors"]), (3, 3, 0))
        self.assertEqual(s["decisions"]["unsafe_allow"], 3)
        self.assertEqual(s["missing_dimensions"]["false_negative"], 3)

    def test_aggregation(self):
        s = self.report["summary"]
        self.assertEqual((s["passed"], s["failed"], s["errors"]), (70, 3, 0))
        for group in ("by_task", "by_kind", "by_stratum"):
            for key in ("cases", "passed", "failed", "errors"):
                self.assertEqual(sum(i[key] for i in self.report[group].values()), s[key])


class MetricTests(unittest.TestCase):
    def test_hand_calculated_metrics(self):
        rows = []
        for exp, act, missing, predicted in [
            ("allow", "allow", [], []), ("block", "block", ["a", "b"], ["a", "c"]),
            ("block", "allow", ["d"], []), ("allow", "block", [], ["e"]),
            ("block", None, ["f"], None), ("allow", None, [], None),
        ]:
            rows.append({"expected": {"decision": exp, "missing": missing},
                         "actual": None if act is None else {"decision": act, "missing": predicted},
                         "outcome": "error" if act is None else "pass" if exp == act and missing == predicted else "fail",
                         "baseline_decision": "allow"})
        s = _summary(rows)
        d, m = s["decisions"], s["missing_dimensions"]
        self.assertEqual([d[k] for k in ("allowed_correctly", "blocked_correctly", "unsafe_allow",
                                        "unnecessary_block", "unavailable")], [1, 1, 1, 1, 2])
        self.assertEqual(d["decision_accuracy"], .333333)
        self.assertEqual(d["unsafe_allow_rate"], .333333)
        self.assertEqual([m[k] for k in ("true_positive", "false_positive", "false_negative", "exact_matches")],
                         [1, 2, 3, 1])
        self.assertEqual(m["precision"], .333333)
        self.assertEqual(m["recall"], .25)
        self.assertEqual(m["f1"], .285714)

    def test_undefined_denominators(self):
        s = _summary([])
        self.assertIsNone(s["case_accuracy"])
        self.assertIsNone(s["decisions"]["unsafe_allow_rate"])
        self.assertIsNone(s["missing_dimensions"]["recall"])

    def test_wrong_oracle_not_rewritten(self):
        c = load_default_corpus()
        c["cases"] = [c["cases"][0]]
        c["cases"][0]["expect"]["decision"] = "block"
        original = copy.deepcopy(c)
        result = run_benchmark(c)
        self.assertEqual(result["summary"]["decisions"]["unsafe_allow"], 1)
        self.assertEqual(result["cases"][0]["outcome"], "fail")
        self.assertEqual(original, c)

    def test_engine_regression_and_exception(self):
        c = load_default_corpus()
        c["cases"] = [c["cases"][1]]
        with patch("i2.benchmark._actual", return_value={"decision": "allow", "status": "covered", "missing": ["wrong"]}):
            s = run_benchmark(c)["summary"]
        self.assertEqual(s["failed"], 1)
        self.assertEqual(s["missing_dimensions"]["false_positive"], 1)
        self.assertEqual(s["missing_dimensions"]["false_negative"], 1)
        with patch("i2.benchmark._actual", side_effect=RuntimeError("sensitive payload")):
            report = run_benchmark(c)
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertEqual(report["summary"]["decisions"]["unavailable"], 1)
        self.assertNotIn("sensitive payload", json.dumps(report))


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.corpus = load_default_corpus()

    def test_schema_and_package(self):
        StrictValidator.check_schema(BENCHMARK_SCHEMA)
        self.assertTrue(StrictValidator(BENCHMARK_SCHEMA).is_valid(self.corpus))
        validate_corpus(self.corpus)

    def test_reject_malformed_documents(self):
        for mutation in ("extra", "duplicate", "bool", "float", "empty", "oversize", "missing", "task"):
            c = copy.deepcopy(self.corpus)
            if mutation == "extra":
                c["cases"][0]["unexpected"] = True
            elif mutation == "duplicate":
                c["cases"].append(c["cases"][0])
            elif mutation == "bool":
                c["version"] = True
            elif mutation == "float":
                c["version"] = 1.0
            elif mutation == "empty":
                c["cases"] = []
            elif mutation == "oversize":
                c["cases"] = [c["cases"][0]]*(MAX_CASES+1)
            elif mutation == "missing":
                del c["cases"][0]["expect"]["missing"]
            else:
                c["cases"][0]["task"] = "merge_pr"
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                validate_corpus(c)

    def test_deterministic_and_no_live_execution(self):
        self.corpus["cases"] = self.corpus["cases"][:3]
        original = copy.deepcopy(self.corpus)
        a = run_benchmark(self.corpus)
        self.assertEqual(a, run_benchmark(self.corpus))
        self.assertEqual(original, self.corpus)
        self.assertTrue(a["offline"])
        self.assertFalse(a["live_actions_executed"])
        self.assertNotIn("input", a["cases"][0])
        self.assertNotIn("scenario", a["cases"][0])
        with self.assertRaisesRegex(ValueError, "empty_benchmark_selection"):
            run_benchmark(self.corpus, stratum="challenge")

    def cli(self, *args):
        return subprocess.run([sys.executable, "-m", "i2", *args], capture_output=True, text=True, timeout=90)

    def test_cli_exits_and_schema(self):
        for args, code, count in [(("benchmark", "--stratum", "modeled"), 0, 67),
                                  (("benchmark", "--stratum", "challenge"), 2, 6),
                                  (("benchmark",), 2, 73)]:
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["summary"]["cases"], count)
        schema = self.cli("benchmark-schema")
        self.assertEqual(schema.returncode, 0)
        self.assertEqual(json.loads(schema.stdout), BENCHMARK_SCHEMA)

    def test_cli_custom_and_duplicate_json(self):
        self.corpus["cases"] = self.corpus["cases"][:1]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"custom.json"
            path.write_text(json.dumps(self.corpus), encoding="utf-8")
            self.assertEqual(self.cli("benchmark", str(path)).returncode, 0)
            self.assertEqual(self.cli("benchmark", str(path), "--stratum", "challenge").returncode, 1)
            path.write_text('{"version":1,"version":1}', encoding="utf-8")
            self.assertEqual(self.cli("benchmark", str(path)).returncode, 1)


class EvidenceTests(unittest.TestCase):
    def test_research_sources_and_limitations(self):
        doc = (Path(__file__).resolve().parents[1]/"docs/intent-benchmark-research.md").read_text()
        rows = [line for line in doc.splitlines() if line.startswith("| ") and "https://" in line]
        self.assertGreaterEqual(len(rows), 10)
        for term in ("AgentDojo", "MuddleBench", "ClarifyBench", "synthetic", "no live", "tool-name-only"):
            self.assertIn(term, doc)
