"""Controlled discovery regressions; labels and state are synthetic."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from i2.conditional import analyze_conditional, context_template
from i2.discovery import DISCOVERY_SCHEMA, MAX_FEATURES, MAX_OBSERVATIONS, discover_constraints
from i2.engine import check_call
from i2.intent import normalize_intent
from i2.validator import StrictValidator
from tests.test_engine import TASKS, call, intent

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/discovery-merge-base.json"


def sample():
    return json.loads(EXAMPLE.read_text())


def make_doc(task, features="new_constraint"):
    name, args = call(task)
    ctx = context_template(name, args)
    ctx["facts"] = dict.fromkeys(ctx["facts"], False)
    ctx["decisions"] = dict.fromkeys(ctx["decisions"], "confirmed")
    return {"version": 1, "intent": intent(task), "call": {"name": name, "arguments": args},
            "observations": [
                {"id": id_, "evidence": {"kind": "synthetic", "reference": id_},
                 "outcome": label, "context": deepcopy(ctx), "features": {features: value}}
                for id_, label, value in (("good", "acceptable", True), ("bad", "unacceptable", False))]}


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *map(str, args)],
                          capture_output=True, text=True, timeout=25)


class DiscoveryTests(unittest.TestCase):
    def test_fixture_all_existing_checks_covered_but_new_dimension(self):
        doc = sample()
        name, args = call("merge_pr")
        self.assertEqual(check_call(doc["intent"], name, args)["decision"], "allow")
        for row in doc["observations"]:
            self.assertEqual(analyze_conditional(name, args, row["context"])["status"], "covered")
        report = discover_constraints(doc)
        self.assertEqual(report["status"], "findings")
        self.assertEqual(len(report["findings"]), 1)
        f = report["findings"][0]
        self.assertEqual(f["feature"], "base_matches_reviewed_commit")
        self.assertEqual(f["model_status"], "absent_by_name")
        self.assertEqual(f["assessment"], "consistent_in_eligible_sample")
        self.assertEqual(f["directions"], [{"acceptable_value": True, "contrary_count": 0,
                                            "contrary_examples": []}])
        witness = f["contrasts"]["acceptable_when_true"]["examples"][0]
        self.assertEqual(witness["acceptable"]["id"], "base_unchanged")
        self.assertEqual(witness["unacceptable"]["evidence"]["kind"], "synthetic")
        self.assertEqual(report["pair_counts"]["isolated"], 1)

    def test_open_vocabulary_and_reverse_direction(self):
        doc = make_doc("read_file", "arbitrary_external_signal")
        for row in doc["observations"]:
            row["features"]["arbitrary_external_signal"] = not row["features"]["arbitrary_external_signal"]
        f = discover_constraints(doc)["findings"][0]
        self.assertEqual(f["feature"], "arbitrary_external_signal")
        self.assertIs(f["directions"][0]["acceptable_value"], False)

    def test_known_name_alias_and_known_effect_signal_separate(self):
        doc = make_doc("merge_pr", "path_is_directory_or_symlink")
        report = discover_constraints(doc)
        self.assertEqual(report["status"], "no_new_candidate")
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["known_contrasts"][0]["modeled_name"], "path_is_directory_or_symlink")
        doc = make_doc("merge_pr", "sensitivity_alias")
        doc["aliases"] = {"sensitivity_alias": "data_sensitive"}
        report = discover_constraints(doc)
        self.assertEqual(report["findings"], [])
        self.assertEqual(report["known_contrasts"][0]["modeled_name"], "data_sensitive")
        for feature, status in (("base_commit", "known_effect_unknown"),
                                ("pull_request_merged", "known_effect_signal")):
            with self.subTest(feature=feature):
                f = discover_constraints(make_doc("merge_pr", feature))["findings"][0]
                self.assertEqual(f["model_status"], status)

    def test_mixed_directions_and_counterexamples(self):
        doc = make_doc("read_file")
        good, bad = doc["observations"]
        good2, bad2 = deepcopy(good), deepcopy(bad)
        good2.update(id="good2", features={"new_constraint": False})
        bad2.update(id="bad2", features={"new_constraint": True})
        # A separate context supplies the reverse direction; all four
        # observations participate in contrary-evidence checks.
        for o in (good2, bad2):
            o["context"]["facts"]["data_sensitive"] = True
        doc["observations"].extend([good2, bad2])
        result = discover_constraints(doc)
        f = result["findings"][0]
        self.assertEqual(f["assessment"], "mixed_evidence")
        self.assertEqual({d["acceptable_value"] for d in f["directions"]}, {True, False})
        self.assertTrue(all(d["contrary_count"] == 2 for d in f["directions"]))
        self.assertEqual(result["pair_counts"]["context_mismatch"], 2)

    def test_same_value_rejection_not_silently_ignored(self):
        doc = make_doc("read_file")
        extra = deepcopy(doc["observations"][0])
        extra.update(id="also_rejected", outcome="unacceptable")
        doc["observations"].append(extra)
        r = discover_constraints(doc)
        self.assertEqual(r["findings"][0]["assessment"], "mixed_evidence")
        self.assertEqual(r["findings"][0]["directions"][0]["contrary_count"], 1)
        self.assertEqual(r["pair_counts"]["indistinguishable"], 1)

    def test_deterministic_under_input_order(self):
        doc = sample()
        reversed_doc = deepcopy(doc)
        reversed_doc["observations"].reverse()
        self.assertEqual(discover_constraints(doc), discover_constraints(reversed_doc))


class SafetyTests(unittest.TestCase):
    def test_confounded_and_identical_labels_not_candidates(self):
        doc = make_doc("read_file")
        doc["observations"][0]["features"]["other"] = True
        doc["observations"][1]["features"]["other"] = False
        r = discover_constraints(doc)
        self.assertEqual((r["status"], r["findings"], r["pair_counts"]["confounded"]),
                         ("inconclusive", [], 1))
        doc["observations"][1]["features"] = deepcopy(doc["observations"][0]["features"])
        r = discover_constraints(doc)
        self.assertEqual((r["findings"], r["pair_counts"]["indistinguishable"]), ([], 1))
        doc["observations"][1]["outcome"] = "acceptable"
        r = discover_constraints(doc)
        self.assertEqual((r["findings"], r["pair_counts"]["isolated"]), ([], 0))

    def test_changed_modeled_context_no_inference(self):
        doc = make_doc("read_file")
        doc["observations"][1]["context"]["facts"]["data_sensitive"] = True
        r = discover_constraints(doc)
        self.assertEqual((r["status"], r["findings"], r["pair_counts"]["context_mismatch"]),
                         ("inconclusive", [], 1))

    def test_excluded_rows_do_not_support_candidates(self):
        for mutator, reason in [
            (lambda row: row["context"].update(call_digest="0"*64), "conditional_invalid"),
            (lambda row: row["context"]["facts"].update(data_sensitive=True)
             or row["context"]["decisions"].update(sensitive_data_read="denied"), "conditional_denied"),
            (lambda row: row["context"]["facts"].update(data_sensitive=None), "conditional_clarify"),
            (lambda row: row.update(outcome="unknown"), "unknown_outcome"),
            (lambda row: row["features"].update(new_constraint=None), "incomplete_feature_vector"),
        ]:
            with self.subTest(reason=reason):
                doc = make_doc("read_file")
                mutator(doc["observations"][1])
                result = discover_constraints(doc)
                self.assertEqual(result["status"], "inconclusive")
                self.assertEqual(result["findings"], [])
                self.assertEqual(result["excluded"][0]["reason"], reason)

    def test_short_circuited_unknown_native_fact_excluded(self):
        doc = make_doc("merge_pr")
        for row in doc["observations"]:
            row["context"]["facts"]["target_is_default_branch"] = True
        doc["observations"][1]["context"]["facts"]["target_is_protected_branch"] = None
        self.assertEqual(analyze_conditional(*call("merge_pr"), doc["observations"][1]["context"])["status"], "covered")
        r = discover_constraints(doc)
        self.assertEqual(r["excluded"][0]["reason"], "incomplete_modeled_facts")
        self.assertEqual(r["findings"], [])

    def test_modeled_fact_disagreement_excluded(self):
        doc = make_doc("read_file", "sensitivity_alias")
        doc["aliases"] = {"sensitivity_alias": "data_sensitive"}
        r = discover_constraints(doc)
        self.assertEqual(r["excluded"][0]["reason"], "modeled_fact_disagreement")
        self.assertEqual(r["findings"], [])

    def test_native_denial_incomplete_mismatch_unsupported(self):
        doc = sample()
        for change in ("deny", "missing", "mismatch", "unsupported", "invalid"):
            x = deepcopy(doc)
            if change == "deny":
                x["intent"]["confirmed"]["approve_write"] = False
            elif change == "missing":
                del x["intent"]["confirmed"]["expectedHeadSha"]
            elif change == "mismatch":
                x["intent"]["confirmed"]["pullNumber"] = 19
            elif change == "unsupported":
                x["call"]["name"] = "unknown"
            else:
                x["intent"]["task"] = "unknown"
            with self.subTest(change=change):
                r = discover_constraints(x)
                self.assertEqual((r["status"], r["findings"]), ("blocked", []))

    def test_duplicate_rows_dont_inflate_contrasts(self):
        doc = sample()
        duplicate = deepcopy(doc["observations"][0])
        duplicate["id"] = "z_duplicate"
        duplicate["evidence"]["reference"] = "different_reference"
        doc["observations"].append(duplicate)
        r = discover_constraints(doc)
        self.assertEqual(r["eligible_observations"], 2)
        self.assertEqual(r["pair_counts"]["isolated"], 1)
        self.assertEqual(r["duplicates"], [{"id": "z_duplicate", "representative": "base_unchanged"}])

    def test_unknown_or_excluded_evidence_visible_alongside_findings(self):
        doc = sample()
        unknown = deepcopy(doc["observations"][0])
        unknown.update(id="unknown", outcome="unknown")
        doc["observations"].append(unknown)
        r = discover_constraints(doc)
        self.assertEqual(r["status"], "findings")
        self.assertEqual(r["excluded"], [{"id": "unknown", "reason": "unknown_outcome"}])

    def test_never_echoes_payload_or_changes_input(self):
        doc = make_doc("create_issue")
        secret = "sensitive-body-123"
        doc["intent"]["confirmed"]["body"] = secret
        doc["call"]["arguments"]["body"] = secret
        for obs in doc["observations"]:
            obs["context"]["call_digest"] = context_template(
                doc["call"]["name"], doc["call"]["arguments"])["call_digest"]
        before = deepcopy(doc)
        r = discover_constraints(doc)
        self.assertEqual(doc, before)
        self.assertEqual(r["status"], "findings")
        self.assertNotIn(secret, json.dumps(r))
        for flag in ("authorization_granted", "state_verified", "causality_established", "coverage_guaranteed"):
            self.assertIs(r[flag], False)


class InterfaceTests(unittest.TestCase):
    def test_schema_and_strict_limits(self):
        StrictValidator.check_schema(DISCOVERY_SCHEMA)
        self.assertTrue(StrictValidator(DISCOVERY_SCHEMA).is_valid(sample()))
        cases = []
        for invalid in (True, 1.0, 2):
            cases.append({**sample(), "version": invalid})
        doc = sample()
        doc["observations"][0]["features"]["base_matches_reviewed_commit"] = 1
        cases.append(doc)
        doc = sample()
        doc["observations"][0]["context"]["version"] = 1.0
        cases.append(doc)
        doc = sample()
        doc["observations"][1]["id"] = doc["observations"][0]["id"]
        cases.append(doc)
        doc = sample()
        doc["aliases"] = {"base_matches_reviewed_commit": "invented"}
        cases.append(doc)
        doc = make_doc("read_file")
        doc["observations"][0]["features"] = {f"f{i}": True for i in range(MAX_FEATURES)}
        cases.append(doc)  # union 33
        doc = sample()
        doc["observations"] *= MAX_OBSERVATIONS
        cases.append(doc)
        doc = sample()
        doc["observations"][0]["features"]["bad\n"] = False
        cases.append(doc)
        doc = sample()
        doc["observations"][0]["features"]["cycle"] = doc
        cases.append(doc)
        for x in cases:
            with self.subTest(kind=type(x)):
                with self.assertRaises(ValueError):
                    discover_constraints(x)

    def test_all_ten_tasks_and_canonical_intent(self):
        for task in TASKS:
            with self.subTest(task=task):
                doc = make_doc(task)
                a = discover_constraints(doc)
                self.assertEqual(a["status"], "findings")
                doc["intent"] = normalize_intent(doc["intent"])
                self.assertEqual(discover_constraints(doc), a)

    def test_cli_fixture_schema_and_statuses(self):
        schema = run("discovery-schema")
        self.assertEqual(schema.returncode, 0, schema.stderr)
        self.assertEqual(json.loads(schema.stdout), DISCOVERY_SCHEMA)
        result = run("discover", EXAMPLE)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout), discover_constraints(sample()))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"doc.json"
            for doc, code in ((make_doc("merge_pr", "data_sensitive"), 0),
                              ({"version": 1}, 1)):
                path.write_text(json.dumps(doc))
                self.assertEqual(run("discover", path).returncode, code)
            doc = sample()
            doc["observations"][1]["outcome"] = "unknown"
            path.write_text(json.dumps(doc))
            self.assertEqual(run("discover", path).returncode, 3)
            path.write_text('{"version":1,"version":1}')
            self.assertEqual(run("discover", path).returncode, 1)


class EvidenceTests(unittest.TestCase):
    def test_evidence_inventory(self):
        text = (ROOT/"docs/constraint-discovery-research.md").read_text()
        orgs = re.findall(r"^\| ([^|]+) \| .*https://", text, re.M)
        self.assertGreaterEqual(len(set(orgs)), 10)
        for term in ("ActGov", "Daikon", "GIST-CMTF", "UserToolBench", "synthetic", "mixed_evidence"):
            self.assertIn(term, text)
