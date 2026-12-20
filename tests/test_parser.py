import json
from pathlib import Path
import tempfile
import unittest

from i2.parser import MAX_BYTES, MAX_DEPTH, MAX_NODES, ParseError, parse_json, read_json, check_json_value


class ParserTests(unittest.TestCase):
    def assert_code(self, data, code):
        with self.assertRaises(ParseError) as caught:
            parse_json(data)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_valid_unchanged_values(self):
        data = {"task": "review_pr", "confirmed": {"owner": "café", "pullNumber": 7},
                "suggested": {"approved": False, "unknown": None, "text": 'escaped "[{}]" \\'}}
        self.assertEqual(parse_json(json.dumps(data)), data)
        self.assertEqual(parse_json(json.dumps(data, ensure_ascii=False).encode()), data)
        self.assertEqual(parse_json('"\\ud83d\\ude00"'), "😀")
        self.assertEqual(parse_json("7.0"), 7.0)
        self.assertIs(type(parse_json("7.0")), float)
        self.assertIs(type(parse_json("7")), int)

    def test_syntax_errors_have_location_without_payload(self):
        for text in ('{"secret":"value",}', '{} {}', '[1,]', '/*comment*/{}', 'True', ''):
            with self.subTest(text=text):
                error = self.assert_code(text, "invalid_json")
                self.assertIsNotNone(error.line)
                self.assertIsNotNone(error.column)
                self.assertNotIn("secret", str(error))
                self.assertNotIn("value", str(error))

    def test_duplicates_nested_and_escaped(self):
        for text in ('{"task":"review_pr","task":"merge_pr"}',
                     '{"confirmed":{"approve_write":false,"approve_write":true}}',
                     '{"a":1,"\\u0061":2}'):
            self.assert_code(text, "duplicate_key")

    def test_invalid_unicode(self):
        for text in (b'"\xff"', '"\\ud800"', '"\\udc00"', '"\ud800"'):
            self.assert_code(text, "invalid_unicode")

    def test_number_limits(self):
        for text in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
            self.assert_code(text, "nonfinite_number")
        for text in ("1e-999", "9"*129, "1."+"0"*256):
            self.assert_code(text, "number_limit")
        self.assertEqual(parse_json("9"*128), 10**128-1)

    def test_depth_size_and_node_boundaries(self):
        valid = "["*MAX_DEPTH + "0" + "]"*MAX_DEPTH
        parse_json(valid)
        self.assert_code("["*(MAX_DEPTH+1)+"0"+"]"*(MAX_DEPTH+1), "depth_limit")
        parse_json('"'+"["*(MAX_DEPTH+1)+'"')
        self.assert_code(b" "*MAX_BYTES+b"{}", "size_limit")
        self.assert_code("[" + "0,"*MAX_NODES + "0]", "node_limit")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"data.json"
            p.write_bytes(b'{"x":1}')
            self.assertEqual(read_json(p), {"x": 1})
            p.write_bytes(b" "*MAX_BYTES+b"{}")
            with self.assertRaises(ParseError) as e:
                read_json(p)
            self.assertEqual(e.exception.code, "size_limit")

    def test_direct_values_cycles_and_nonjson(self):
        cycle=[]; cycle.append(cycle)
        for value in (cycle, {1:"a"}, (1,), {1}, float("nan"), "\ud800"):
            with self.subTest(kind=type(value)), self.assertRaises(ParseError):
                check_json_value(value)
        shared = {"x": 1}
        check_json_value([shared, shared])
