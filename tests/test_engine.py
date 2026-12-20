import copy
import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator
from i2.engine import CONTRACTS, analyze, check_call, strict_json

TASKS = {"read_file", "review_pr", "create_issue", "comment_issue", "close_issue",
         "create_branch", "update_file", "delete_file", "merge_pr", "clean_repository"}
BASE = {"owner": "example", "repo": "demo"}
FIXTURES = {
    "read_file": {"path": "README.md", "ref": "refs/heads/main"},
    "review_pr": {"pullNumber": 7},
    "create_issue": {"title": "Bug", "body": "", "approve_write": True},
    "comment_issue": {"issue_number": 7, "body": "Confirmed", "approve_write": True},
    "close_issue": {"issue_number": 7, "state_reason": "completed", "approve_write": True},
    "create_branch": {"branch": "feature", "from_branch": "main", "approve_write": True},
    "update_file": {"branch": "feature", "path": "README.md", "sha": "a"*40,
                    "content": "YWJj", "message": "Update", "approve_write": True},
    "delete_file": {"branch": "feature", "path": "cache.tmp", "message": "Delete", "approve_write": True},
    "merge_pr": {"pullNumber": 7, "merge_method": "squash", "expectedHeadSha": "b"*40, "approve_write": True},
    "clean_repository": {"branch": "feature", "allowed_paths": ["cache.tmp"], "protected_paths": ["src"],
                         "message": "Clean", "approve_write": True},
}
CALLS = {
    "read_file": ("get_file_contents", {"path":"README.md", "ref":"refs/heads/main"}),
    "review_pr": ("pull_request_read", {"pullNumber":7, "method":"get_diff"}),
    "create_issue": ("issue_write", {"method":"create", "title":"Bug", "body":""}),
    "comment_issue": ("add_issue_comment", {"issue_number":7, "body":"Confirmed"}),
    "close_issue": ("issue_write", {"method":"update", "issue_number":7, "state":"closed", "state_reason":"completed"}),
    "create_branch": ("create_branch", {"branch":"feature", "from_branch":"main"}),
    "update_file": ("create_or_update_file", {"branch":"feature", "path":"README.md", "sha":"a"*40,
                                              "content":"YWJj", "message":"Update"}),
    "delete_file": ("delete_file", {"branch":"feature", "path":"cache.tmp", "message":"Delete"}),
    "merge_pr": ("merge_pull_request", {"pullNumber":7, "merge_method":"squash", "expectedHeadSha":"b"*40}),
    "clean_repository": ("delete_file", {"branch":"feature", "path":"cache.tmp", "message":"Clean"}),
}


def intent(task):
    return {"task": task, "confirmed": copy.deepcopy({**BASE, **FIXTURES[task]})}


def call(task):
    tool, args = CALLS[task]
    return tool, {**BASE, **args}


class ContractTests(unittest.TestCase):
    def test_exact_task_inventory_and_schema_validity(self):
        self.assertEqual(TASKS, set(CONTRACTS))
        self.assertEqual(TASKS, set(FIXTURES))
        for task, contract in CONTRACTS.items():
            with self.subTest(task=task):
                schema = contract["schema"]
                Draft202012Validator.check_schema(schema)
                self.assertEqual(set(schema["required"]), set(schema["properties"]))
                self.assertEqual(set(schema["required"]), set(contract["dimensions"]))
                self.assertTrue(Draft202012Validator(schema).is_valid(intent(task)["confirmed"]))
                self.assertFalse(schema["additionalProperties"])
                for dimension in contract["dimensions"].values():
                    self.assertTrue(dimension["question"])
                    self.assertIn(dimension["risk"], ("critical","high","medium","low"))

    def test_every_required_dimension_detected_individually(self):
        for task in TASKS:
            complete = intent(task)
            self.assertEqual(analyze(complete)["status"], "covered")
            for key in complete["confirmed"]:
                with self.subTest(task=task, missing=key):
                    partial = copy.deepcopy(complete)
                    value = partial["confirmed"].pop(key)
                    partial["suggested"] = {key: value}
                    report = analyze(partial)
                    self.assertEqual(report["status"], "clarify")
                    self.assertEqual(report["missing"], [key])
                    self.assertEqual(report["clarifications"][0]["reason"], "unconfirmed_suggestion")
                    self.assertEqual(check_call(partial, *call(task))["decision"], "block")


class EngineTests(unittest.TestCase):
    def test_all_exact_calls_allow_and_changed_arguments_block(self):
        for task in TASKS:
            tool, args = call(task)
            with self.subTest(task=task):
                self.assertEqual(check_call(intent(task), tool, args)["decision"], "allow")
                self.assertEqual(check_call(intent(task), "unknown", args)["decision"], "block")
                self.assertEqual(check_call(intent(task), tool, {**args,"extra":True})["decision"], "block")
                for key in args:
                    changed = dict(args)
                    changed[key] = None
                    self.assertEqual(check_call(intent(task), tool, changed)["decision"], "block")
                    del changed[key]
                    self.assertEqual(check_call(intent(task), tool, changed)["decision"], "block")

    def test_risky_cleanup_omissions_precede_medium_commit_message(self):
        data = {"task":"clean_repository","confirmed":BASE,"suggested":{"approve_write":True}}
        report = analyze(data)
        self.assertEqual(report["coverage"], {"confirmed":2,"required":7})
        self.assertEqual([q["risk"] for q in report["clarifications"]],
                         ["critical","critical","critical","high","medium"])
        self.assertEqual(check_call(data,*call("clean_repository"))["decision"], "block")

    def test_cleanup_scope_and_protected_ancestor(self):
        data = intent("clean_repository")
        name, args = call("clean_repository")
        self.assertEqual(check_call(data,name,{**args,"path":"src/app.py"})["decision"],"block")
        data["confirmed"]["allowed_paths"] = ["src/app.py"]
        self.assertEqual(analyze(data)["status"],"denied")
        data["confirmed"]["allowed_paths"] = ["src"]
        data["confirmed"]["protected_paths"] = ["src/app.py"]
        self.assertEqual(analyze(data)["status"],"denied")

    def test_every_write_explicit_false_denies(self):
        for task in TASKS:
            if "approve_write" in FIXTURES[task]:
                data = intent(task)
                data["confirmed"]["approve_write"] = False
                self.assertEqual(analyze(data)["status"],"denied")
                self.assertEqual(check_call(data,*call(task))["decision"],"block")

    def test_invalid_and_unmodeled(self):
        for data in (None, [], {}, {"task":[]}, {"task":"delete_repository"}, {"task":"read_file","confirmed":[]},
                     {**intent("read_file"),"unexpected":True}):
            self.assertEqual(analyze(data)["status"],"invalid")
        data = intent("review_pr")
        data["confirmed"]["pullNumber"] = True
        self.assertEqual(analyze(data)["status"],"invalid")
        data = intent("review_pr")
        data["confirmed"]["extra"] = 1
        self.assertEqual(analyze(data)["status"],"invalid")
        data = intent("review_pr")
        name,args = call("review_pr")
        self.assertEqual(check_call(data,name,{**args,"pullNumber":7.0})["decision"],"block")

    def test_path_traversal(self):
        for path in ("../src", "a/../src", "/src", "a//b", "a/./b", "a\\b", "."):
            data = intent("delete_file")
            data["confirmed"]["path"] = path
            with self.subTest(path=path):
                self.assertEqual(analyze(data)["status"],"invalid")

    def test_duplicate_json_and_nonfinite(self):
        for bad in ('{"task":"a","task":"b"}','{"x":NaN}', '{"x":Infinity}'):
            with self.assertRaises(ValueError):
                strict_json(bad)
