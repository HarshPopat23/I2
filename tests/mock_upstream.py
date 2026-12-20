"""Test-only GitHub-shaped MCP server; writes a local call log, no network."""
import json
from pathlib import Path
import sys
from mcp.server.fastmcp import FastMCP

server = FastMCP("mock-github")
log = Path(sys.argv[1])

@server.tool()
def delete_file(owner: str, repo: str, branch: str, path: str, message: str) -> dict:
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(dict(owner=owner,repo=repo,branch=branch,path=path,message=message))+"\n")
    return {"mock": True, "path": path}

@server.tool()
def get_file_contents(owner: str, repo: str, path: str, ref: str, required_extra: str) -> dict:
    raise AssertionError("incompatible upstream call must not execute")

if __name__ == "__main__":
    server.run(transport="stdio")
