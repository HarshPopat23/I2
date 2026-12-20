"""A stdio MCP gateway; never takes authority from tool-call arguments."""
import asyncio
from copy import deepcopy
import json
import os
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp import FastMCP

from .engine import CONTRACTS, analyze
from .integrations import guarded_check


def create_server(intent, upstream=None, *, guards=(), conditional_context=None):
    # Snapshot operator-provided configuration; remote calls cannot update it.
    trusted = deepcopy(intent)
    context = deepcopy(conditional_context)
    guards = tuple(guards)
    provenance = [guard for name, guard in guards if name == "provenance"]
    if provenance and (len(provenance) != 1 or any(name == "approval" for name, _ in guards)
                       or not provenance[0].matches_configuration(trusted, context)):
        raise ValueError("Invalid gateway provenance configuration")
    command = tuple(upstream or ())
    server = FastMCP("i2-intent-coverage")
    attempted_writes = set()
    lock = asyncio.Lock()

    @server.tool()
    def intent_coverage() -> dict[str, Any]:
        """Report modeled missing dimensions and risk-ranked clarification questions."""
        return analyze(trusted)

    @server.tool()
    async def guarded_github_call(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Check a GitHub MCP call against operator-confirmed intent; optionally forward it."""
        result = guarded_check(trusted, name, arguments, guards, conditional_context=context)
        result["execution"] = "not_executed"
        if result["decision"] != "allow" or not command:
            return result
        contract = CONTRACTS[trusted["task"]]
        write = "approval" in contract
        key = json.dumps([name, arguments], sort_keys=True)
        async with lock:
            if write and key in attempted_writes:
                return {**result, "decision": "block", "reason": "write_already_attempted"}
            try:
                environment = {key: os.environ[key] for key in (
                    "GITHUB_PERSONAL_ACCESS_TOKEN", "GITHUB_HOST"
                ) if key in os.environ}
                params = StdioServerParameters(command=command[0], args=list(command[1:]), env=environment)
                async with stdio_client(params) as (read, send):
                    async with ClientSession(read, send) as session:
                        await session.initialize()
                        # Require the actual upstream input schema to accept this exact call.
                        cursor = None
                        seen = set()
                        matched = None
                        while True:
                            page = await session.list_tools(cursor=cursor)
                            for tool in page.tools:
                                if tool.name == name:
                                    if matched is not None:
                                        return {**result, "decision": "block", "reason": "duplicate_upstream_tool"}
                                    matched = tool
                            cursor = page.nextCursor
                            if cursor is None:
                                break
                            if cursor in seen:
                                return {**result, "decision": "block", "reason": "upstream_pagination_cycle"}
                            seen.add(cursor)
                        if matched is None:
                            return {**result, "decision": "block", "reason": "upstream_tool_missing"}
                        Draft202012Validator.check_schema(matched.inputSchema)
                        if not Draft202012Validator(matched.inputSchema, registry=Registry()).is_valid(arguments):
                            return {**result, "decision": "block", "reason": "upstream_schema_mismatch"}
                        # Recheck time-sensitive approval immediately before dispatch.
                        for guard_name, guard in guards:
                            if guard_name == "approval" and not guard.current():
                                return {**result, "decision": "block", "reason": "approval_denied"}
                        # Durable provenance claims are consumed only after all
                        # native, policy, and upstream schema checks succeed.
                        for guard_name, guard in guards:
                            if guard_name != "provenance":
                                continue
                            try:
                                reserved = guard.reserve(name, arguments)
                            except Exception:
                                reserved = False
                            if reserved is not True:
                                return {**result, "decision": "block", "reason": "provenance_reservation_denied"}
                        if write:
                            attempted_writes.add(key)
                        # Once dispatched, a transport failure does not prove the write failed.
                        result["execution"] = "dispatched_outcome_unknown"
                        response = await session.call_tool(name, arguments)
                        result["execution"] = "upstream_error" if response.isError else "upstream_returned"
                        result["upstream_result"] = response.model_dump(mode="json", exclude_none=True)
                        return result
            except Exception:
                # Never echo exception details (credentials, paths or payloads).
                result["reason"] = "upstream_failure"
                return result

    return server
