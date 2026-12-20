import re
from pathlib import Path
import unittest
from urllib.parse import urlparse


class ResearchTests(unittest.TestCase):
    def test_evidence_matrix_inventory(self):
        doc = (Path(__file__).resolve().parents[1]/"docs/parser-validator-research.md").read_text(encoding="utf-8")
        table = doc.split("## Standards and implementation references")[0]
        rows = [line.strip("| ").split(" | ") for line in table.splitlines()
                if line.startswith("| ") and "http" in line]
        organizations = set()
        for org, parser, validator, decision in rows:
            organizations.add(org)
            for evidence in (parser,validator):
                links = re.findall(r"\]\((https://[^)]+)\)",evidence)
                self.assertTrue(links, org)
                self.assertTrue(all(urlparse(url).hostname for url in links), org)
            self.assertTrue(decision.strip())
        self.assertEqual(len(organizations),len(rows))
        self.assertGreaterEqual(len(organizations),10)
