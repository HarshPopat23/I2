"""CLI for offline analysis, tool-call checking, and MCP serving."""
import argparse
import json
import sys
from .engine import CONTRACTS, analyze
from .effects import analyze_effects
from .integrations import build_guards, guarded_check
from .policy import compile_cedar, compare_scopes
from .parser import read_json
from .validator import validate_intent
from .intent import INTENT_SCHEMA, normalize_intent


def main(argv=None):
    parser = argparse.ArgumentParser(prog="i2")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("tasks", help="list modeled GitHub tasks")
    schema = sub.add_parser("schema", help="print a task's confirmed-intent JSON Schema")
    schema.add_argument("task", choices=sorted(CONTRACTS))
    sub.add_parser("intent-schema", help="print the versioned claim envelope JSON Schema")
    normalize = sub.add_parser("normalize", help="emit a deterministic versioned intent document")
    normalize.add_argument("intent")
    syntax = sub.add_parser("parse", help="check JSON syntax and parser limits only")
    syntax.add_argument("intent")
    validation = sub.add_parser("validate", help="validate structured intent without authorizing")
    validation.add_argument("intent")
    analysis = sub.add_parser("analyze", help="analyze structured intent")
    analysis.add_argument("intent")
    effects = sub.add_parser("effects", help="preview modeled GitHub tool effects without authorization")
    effects.add_argument("call")
    check = sub.add_parser("check", help="check a proposed MCP tool call")
    check.add_argument("intent")
    check.add_argument("call")
    serve = sub.add_parser("serve", help="run the guarded stdio MCP server")
    serve.add_argument("--intent", required=True)
    serve.add_argument("--upstream", nargs=argparse.REMAINDER,
                       help="optional trusted stdio server command and arguments (must be last)")
    compile_cmd = sub.add_parser("compile", help="compile covered intent to Cedar")
    compile_cmd.add_argument("intent")
    compare = sub.add_parser("compare", help="find finite authorization differences using Z3")
    compare.add_argument("before")
    compare.add_argument("after")
    for command in (check, serve):
        command.add_argument("--cedar", action="store_true", help="require compiled Cedar policy")
        command.add_argument("--acs-manifest", help="trusted operator ACS manifest")
        command.add_argument("--approval", help="signed approval envelope JSON file")
        command.add_argument("--approval-key", help="trusted Ed25519 public key JSON file")
    args = parser.parse_args(argv)
    try:
        if args.command == "tasks":
            result = {key: contract["description"] for key, contract in CONTRACTS.items()}
        elif args.command == "schema":
            result = CONTRACTS[args.task]["schema"]
        elif args.command == "intent-schema":
            result = INTENT_SCHEMA
        elif args.command == "normalize":
            result = normalize_intent(read_json(args.intent))
        elif args.command == "parse":
            read_json(args.intent)
            result = {"status": "parsed"}
        elif args.command == "validate":
            result = validate_intent(read_json(args.intent))
        elif args.command == "analyze":
            result = analyze(read_json(args.intent))
        elif args.command == "compile":
            result = compile_cedar(read_json(args.intent))
        elif args.command == "compare":
            result = compare_scopes(read_json(args.before), read_json(args.after))
        elif args.command in ("effects", "check"):
            call = read_json(args.call)
            if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
                raise ValueError("call must contain exactly name and arguments")
            if args.command == "effects":
                result = analyze_effects(call["name"], call["arguments"])
            else:
                intent = read_json(args.intent)
                guards = build_guards(intent, cedar=args.cedar, acs_manifest=args.acs_manifest,
                                      approval=args.approval, approval_key=args.approval_key)
                result = guarded_check(intent, call["name"], call["arguments"], guards)
        else:
            from .mcp_server import create_server
            intent = read_json(args.intent)
            if analyze(intent)["status"] == "invalid":
                raise ValueError("Invalid trusted intent; use i2 analyze for details")
            if args.upstream == []:
                raise ValueError("--upstream needs a command")
            guards = build_guards(intent, cedar=args.cedar, acs_manifest=args.acs_manifest,
                                  approval=args.approval, approval_key=args.approval_key)
            create_server(intent, args.upstream, guards=guards).run(transport="stdio")
            return 0
        print(json.dumps(result, sort_keys=True, separators=(",", ":")) if args.command == "normalize"
              else json.dumps(result, indent=2))
        if args.command == "validate":
            return {"valid": 0, "incomplete": 2, "invalid": 1}[result["status"]]
        if args.command == "analyze":
            return {"covered": 0, "clarify": 2, "denied": 3, "invalid": 1}[result["status"]]
        if args.command == "effects":
            return {"modeled": 0, "invalid": 1, "unsupported": 2}[result["status"]]
        if args.command == "check":
            return 0 if result["decision"] == "allow" else 3
        return 0
    except (OSError, ValueError) as exc:
        print(f"i2: {exc}", file=sys.stderr)
        return 1
