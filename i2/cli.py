"""CLI for offline analysis, tool-call checking, and MCP serving."""
import argparse
import json
import sys
from .engine import CONTRACTS, analyze, check_call
from .parser import read_json
from .validator import validate_intent


def main(argv=None):
    parser = argparse.ArgumentParser(prog="i2")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tasks", help="list modeled GitHub tasks")
    schema = sub.add_parser("schema", help="print a task's confirmed-intent JSON Schema")
    schema.add_argument("task", choices=sorted(CONTRACTS))
    syntax = sub.add_parser("parse", help="check JSON syntax and parser limits only")
    syntax.add_argument("intent")
    validation = sub.add_parser("validate", help="validate structured intent without authorizing")
    validation.add_argument("intent")
    analysis = sub.add_parser("analyze", help="analyze structured intent")
    analysis.add_argument("intent")
    check = sub.add_parser("check", help="check a proposed MCP tool call")
    check.add_argument("intent")
    check.add_argument("call")
    serve = sub.add_parser("serve", help="run the guarded stdio MCP server")
    serve.add_argument("--intent", required=True)
    serve.add_argument("--upstream", nargs=argparse.REMAINDER,
                       help="optional trusted stdio server command and arguments (must be last)")
    args = parser.parse_args(argv)
    try:
        if args.command == "tasks":
            result = {key: contract["description"] for key, contract in CONTRACTS.items()}
        elif args.command == "schema":
            result = CONTRACTS[args.task]["schema"]
        elif args.command == "parse":
            read_json(args.intent)
            result = {"status": "parsed"}
        elif args.command == "validate":
            result = validate_intent(read_json(args.intent))
        elif args.command == "analyze":
            result = analyze(read_json(args.intent))
        elif args.command == "check":
            call = read_json(args.call)
            if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
                raise ValueError("call must contain exactly name and arguments")
            result = check_call(read_json(args.intent), call["name"], call["arguments"])
        else:
            from .mcp_server import create_server
            intent = read_json(args.intent)
            if analyze(intent)["status"] == "invalid":
                raise ValueError("Invalid trusted intent; use i2 analyze for details")
            if args.upstream == []:
                raise ValueError("--upstream needs a command")
            create_server(intent, args.upstream).run(transport="stdio")
            return 0
        print(json.dumps(result, indent=2))
        if args.command == "validate":
            return {"valid": 0, "incomplete": 2, "invalid": 1}[result["status"]]
        if args.command == "analyze":
            return {"covered": 0, "clarify": 2, "denied": 3, "invalid": 1}[result["status"]]
        if args.command == "check":
            return 0 if result["decision"] == "allow" else 3
        return 0
    except (OSError, ValueError) as exc:
        print(f"i2: {exc}", file=sys.stderr)
        return 1
