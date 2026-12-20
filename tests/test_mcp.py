import json
from pathlib import Path
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from tests.test_engine import intent, call


class MCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_gateway_and_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)/"intent.json"
            config.write_text(json.dumps(intent("delete_file")))
            log=Path(tmp)/"calls.jsonl"
            for forward in (False, True):
                args=["-m","i2","serve","--intent",str(config)]
                if forward:
                    args += ["--upstream",sys.executable,"-m","tests.mock_upstream",str(log)]
                async with stdio_client(StdioServerParameters(command=sys.executable,args=args)) as (rd,wr):
                    async with ClientSession(rd,wr) as session:
                        await session.initialize()
                        tools=await session.list_tools()
                        self.assertEqual({t.name for t in tools.tools},{"intent_coverage","guarded_github_call"})
                        coverage=await session.call_tool("intent_coverage",{})
                        self.assertEqual(coverage.structuredContent["status"],"covered")
                        tool, params=call("delete_file")
                        bad=await session.call_tool("guarded_github_call",{"name":tool,"arguments":{**params,"path":"src/app.py"}})
                        self.assertEqual(bad.structuredContent["decision"],"block")
                        self.assertEqual(bad.structuredContent["effects"]["status"], "modeled")
                        self.assertEqual(bad.structuredContent["effects"]["target"]["path"], "src/app.py")
                        self.assertFalse(log.exists())
                        good=await session.call_tool("guarded_github_call",{"name":tool,"arguments":params})
                        self.assertEqual(good.structuredContent["decision"],"allow")
                        self.assertTrue(good.structuredContent["effects"]["prospective"])
                        self.assertEqual(good.structuredContent["effects"]["operation"], "delete_file")
                        self.assertEqual(good.structuredContent["execution"],"upstream_returned" if forward else "not_executed")
                        if forward:
                            self.assertEqual(json.loads(log.read_text()),params)
                            repeat=await session.call_tool("guarded_github_call",{"name":tool,"arguments":params})
                            self.assertEqual(repeat.structuredContent["reason"],"write_already_attempted")
                            self.assertEqual(repeat.structuredContent["effects"], good.structuredContent["effects"])
                            self.assertEqual(len(log.read_text().splitlines()),1)
                        else:
                            self.assertFalse(log.exists())

    async def test_upstream_schema_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            config=Path(tmp)/"intent.json"
            config.write_text(json.dumps(intent("read_file")))
            args=["-m","i2","serve","--intent",str(config),"--upstream",sys.executable,
                  "-m","tests.mock_upstream",str(Path(tmp)/"unused")]
            async with stdio_client(StdioServerParameters(command=sys.executable,args=args)) as (rd,wr):
                async with ClientSession(rd,wr) as session:
                    await session.initialize()
                    tool,params=call("read_file")
                    result=await session.call_tool("guarded_github_call",{"name":tool,"arguments":params})
                    self.assertEqual(result.structuredContent["decision"],"block")
                    self.assertEqual(result.structuredContent["reason"],"upstream_schema_mismatch")
