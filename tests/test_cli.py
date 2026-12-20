import json
import subprocess
import sys
import unittest


def run(*args):
    return subprocess.run([sys.executable,"-m","i2",*args], capture_output=True,text=True)


class CLITests(unittest.TestCase):
    def test_tasks_and_schema(self):
        p=run("tasks")
        self.assertEqual(p.returncode,0)
        self.assertEqual(len(json.loads(p.stdout)),10)
        p=run("schema","clean_repository")
        self.assertEqual(p.returncode,0)
        self.assertIn("protected_paths",json.loads(p.stdout)["required"])

    def test_examples(self):
        incomplete="examples/cleanup-incomplete.json"
        confirmed="examples/cleanup-confirmed.json"
        good="examples/delete-cache-call.json"
        bad="examples/delete-source-call.json"
        for args, code, status in [
            (("analyze",incomplete),2,"clarify"),(("analyze",confirmed),0,"covered"),
            (("check",confirmed,good),0,"allow"),(("check",confirmed,bad),3,"block"),
            (("check",incomplete,good),3,"block")]:
            with self.subTest(args=args):
                p=run(*args)
                self.assertEqual(p.returncode,code,p.stderr)
                result=json.loads(p.stdout)
                self.assertEqual(result.get("status",result.get("decision")),status)
        self.assertEqual(run("analyze","not-a-file.json").returncode,1)
