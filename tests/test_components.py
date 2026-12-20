import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from i2.engine import analyze, check_call
from i2.validator import validate_intent
from tests.test_engine import intent, call


def run(*args):
    return subprocess.run([sys.executable, "-m", "i2", *args],
                          capture_output=True, text=True, timeout=20)


class ComponentTests(unittest.TestCase):
    def test_cli_separates_syntax_schema_and_authorization(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"intent.json"
            p.write_text('{"task":"review_pr","confirmed":{"pullNumber":"7"}}')
            self.assertEqual(run("parse", str(p)).returncode, 0)
            checked = run("validate", str(p))
            self.assertEqual(checked.returncode, 1)
            self.assertEqual(json.loads(checked.stdout)["issues"][0]["path"],"/confirmed/pullNumber")
            self.assertEqual(run("analyze", str(p)).returncode,1)
            p.write_text('{"task":"review_pr","task":"merge_pr"}')
            for command in ("parse","validate","analyze"):
                result = run(command,str(p))
                self.assertEqual(result.returncode,1)
                self.assertIn("duplicate_key", result.stderr)
            p.write_text(json.dumps({"task":"review_pr","confirmed":{}}))
            self.assertEqual(run("validate",str(p)).returncode,2)
            p.write_text(json.dumps(intent("review_pr")))
            self.assertEqual(run("validate",str(p)).returncode,0)

    def test_check_and_serve_fail_on_malformed_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"intent.json"
            c = Path(tmp)/"call.json"
            p.write_text(json.dumps(intent("review_pr")))
            name, args = call("review_pr")
            c.write_text(json.dumps({"name":name,"arguments":args}))
            self.assertEqual(run("check",str(p),str(c)).returncode,0)
            c.write_text('{"name":"pull_request_read","arguments":{"pullNumber":1e999}}')
            self.assertEqual(run("check",str(p),str(c)).returncode,1)
            p.write_text('{"task":"review_pr","confirmed":{"pullNumber":7.0}}')
            self.assertEqual(run("serve","--intent",str(p)).returncode,1)

    def test_engine_uses_shared_validator(self):
        data = intent("review_pr")
        with patch("i2.engine.validate_intent", wraps=validate_intent) as shared:
            result = analyze(data)
            self.assertEqual(result["validation"]["status"],"valid")
            self.assertEqual(check_call(data,*call("review_pr"))["decision"],"allow")
            self.assertEqual(shared.call_count,2)

    def test_guard_blocks_non_json_argument_values(self):
        name,args=call("review_pr")
        self.assertEqual(check_call(intent("review_pr"),name,{**args,"secret":float("nan")})["reason"],
                         "invalid_json_arguments")
