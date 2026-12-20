import copy
import unittest

from i2.engine import analyze, check_call
from i2.parser import parse_json
from i2.validator import CONTRACTS, validate_intent
from tests.test_engine import intent, call


class ValidatorTests(unittest.TestCase):
    def test_complete_and_each_missing_dimension(self):
        for task, contract in CONTRACTS.items():
            data = intent(task)
            report = validate_intent(data)
            self.assertEqual(report["status"], "valid")
            self.assertEqual(set(report["valid_fields"]), set(contract["schema"]["required"]))
            for dimension in contract["schema"]["required"]:
                with self.subTest(task=task, dimension=dimension):
                    partial = copy.deepcopy(data)
                    value = partial["confirmed"].pop(dimension)
                    partial["suggested"] = {dimension: value}
                    report = validate_intent(partial)
                    self.assertEqual(report["status"], "incomplete")
                    self.assertEqual(report["missing"], [dimension])
                    self.assertNotIn(dimension, report["valid_fields"])
                    self.assertEqual(report["issues"], [])

    def test_envelope_and_unknown_fields(self):
        for data, code, path in [
            ([], "type", ""), ({}, "required", "/task"),
            ({"task":"unknown"}, "enum", "/task"),
            ({"task":"review_pr", "confirmed":[]}, "type", "/confirmed"),
            ({"task":"review_pr", "suggested":None}, "type", "/suggested"),
            ({"task":"review_pr", "x/y~":True}, "unknown_field", "/x~1y~0"),
        ]:
            with self.subTest(data=data):
                result = validate_intent(data)
                self.assertEqual(result["status"], "invalid")
                self.assertIn({"code":code,"path":path},result["issues"])

    def test_nested_issue_pointers_and_missing_precedence(self):
        data = intent("clean_repository")
        data["confirmed"]["allowed_paths"] = ["ok", "../private"]
        del data["confirmed"]["message"]
        data["confirmed"]["extra/~"] = "secret-payload"
        report = validate_intent(data)
        self.assertEqual(report["status"], "invalid")
        self.assertEqual(report["missing"], ["message"])
        self.assertIn({"code":"pattern","path":"/confirmed/allowed_paths/1","field":"allowed_paths"},report["issues"])
        self.assertIn({"code":"unknown_field","path":"/confirmed/extra~1~0","field":"extra/~"},report["issues"])
        self.assertNotIn("secret-payload",str(report))

    def test_whole_schema_array_constraints(self):
        for values, code in [([], "minItems"), (["x","x"], "uniqueItems")]:
            data = intent("clean_repository")
            data["confirmed"]["allowed_paths"] = values
            self.assertEqual(validate_intent(data)["issues"][0]["code"],code)

    def test_integer_profile_prevents_coerced_authority(self):
        for spelling in ('7.0', '7e0', '7.0000000000000001', 'true', '"7"'):
            data = intent("review_pr")
            data["confirmed"]["pullNumber"] = parse_json(spelling)
            self.assertEqual(validate_intent(data)["status"], "invalid")
            self.assertEqual(check_call(data,*call("review_pr"))["decision"], "block")

    def test_actual_full_schema_constraint_not_just_fields(self):
        # Temporarily add a whole-object constraint to demonstrate it cannot
        # silently disappear when validators check individual fields.
        schema = CONTRACTS["review_pr"]["schema"]
        schema["not"] = {"properties":{"owner":{"const":"example"}},"required":["owner"]}
        try:
            report = validate_intent(intent("review_pr"))
            self.assertEqual(report["status"],"invalid")
            self.assertIn({"code":"not","path":"/confirmed"},report["issues"])
            self.assertEqual(check_call(intent("review_pr"),*call("review_pr"))["decision"],"block")
        finally:
            del schema["not"]

    def test_nested_required_constraint_is_not_mistaken_for_coverage(self):
        schema = CONTRACTS["review_pr"]["schema"]
        schema["allOf"] = [{"required":["extra_approval"]}]
        try:
            report = validate_intent(intent("review_pr"))
            self.assertEqual(report["status"], "invalid")
            self.assertIn({"code":"required","path":"/confirmed"},report["issues"])
        finally:
            del schema["allOf"]

    def test_direct_non_json_does_not_raise(self):
        data = intent("review_pr")
        for invalid in (float("inf"), {1:"bad"}, ("tuple",), "\ud800"):
            data["suggested"] = {"value":invalid}
            self.assertEqual(validate_intent(data)["status"],"invalid")
            self.assertEqual(analyze(data)["status"],"invalid")

    def test_valid_schema_not_authority(self):
        data = intent("delete_file")
        data["confirmed"]["approve_write"] = False
        self.assertEqual(validate_intent(data)["status"],"valid")
        self.assertEqual(analyze(data)["status"],"denied")
