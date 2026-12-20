"""CLI for offline analysis, tool-call checking, and MCP serving."""
import argparse
import json
import sys
from .engine import CONTRACTS, analyze
from .effects import analyze_effects
from .benchmark import BENCHMARK_SCHEMA, load_default_corpus, run_benchmark
from .discovery import DISCOVERY_SCHEMA, discover_constraints
from .ambiguity import AMBIGUITY_SCHEMA, analyze_ambiguity
from .clarification import plan_clarifications, plan_scope_clarifications
from .conditional import CONTEXT_SCHEMA, analyze_conditional, context_template, validate_context
from .integrations import build_guards, guarded_check
from .policy import compile_cedar, compare_scopes
from .provenance import ProvenanceGuard, audit_record, initialize_store, prepare_payload
from .parser import read_json
from .validator import validate_intent
from .intent import INTENT_SCHEMA, normalize_intent


def _operator_context(path):
    if path is None:
        return None
    context = read_json(path)
    validate_context(context)
    return context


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
    conditional = sub.add_parser("conditional", help="analyze conditional intent coverage for a proposed call")
    conditional.add_argument("call")
    conditional.add_argument("--context", help="operator-provided conditional context")
    template = sub.add_parser("conditional-context", help="emit an unconfirmed exact-call context template")
    template.add_argument("call")
    sub.add_parser("conditional-schema", help="print the conditional context JSON Schema")
    ambiguity = sub.add_parser("ambiguity", help="compare hypothetical non-enumerated GitHub request scopes")
    ambiguity.add_argument("candidates")
    sub.add_parser("ambiguity-schema", help="print hypothetical scope JSON Schema")
    clarify = sub.add_parser("clarify", help="prioritize unresolved intent and exact-call questions")
    clarify.add_argument("intent")
    clarify.add_argument("--call", help="proposed exact MCP call")
    clarify.add_argument("--context", help="operator-provided conditional context")
    clarify_scopes = sub.add_parser("clarify-scopes", help="rank symbolic disagreement questions")
    clarify_scopes.add_argument("candidates")
    discovery = sub.add_parser("discover", help="mine candidate unmodeled constraints from labeled contrasts")
    discovery.add_argument("evidence")
    sub.add_parser("discovery-schema", help="print the independent discovery evidence schema")
    benchmark = sub.add_parser("benchmark", help="score a versioned offline intent coverage corpus")
    benchmark.add_argument("corpus", nargs="?", help="optional custom benchmark JSON")
    benchmark.add_argument("--stratum", choices=("all", "modeled", "challenge"), default="all")
    sub.add_parser("benchmark-schema", help="print the benchmark corpus JSON Schema")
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
    init_store = sub.add_parser("approval-init-store", help="explicitly initialize a new approval replay ledger")
    init_store.add_argument("store")
    audit = sub.add_parser("approval-audit", help="inspect one durable dispatch reservation")
    audit.add_argument("store")
    audit.add_argument("nonce")
    payload = sub.add_parser("approval-payload", help="prepare an unsigned exact-call approval payload")
    payload.add_argument("intent")
    payload.add_argument("call")
    payload.add_argument("--key-id", required=True)
    payload.add_argument("--ttl", type=int, default=300)
    for command in (check, serve, payload):
        command.add_argument("--approval-trust", required=command is payload, help="operator-owned enrolled key registry")
        command.add_argument("--approval-store", required=command is payload, help="existing durable replay ledger")
        command.add_argument("--resource-version", required=command is payload, help="trusted reviewed state assertion")
        if command is payload:
            command.add_argument("--conditional-context", required=True)
            continue
        command.add_argument("--provenance", help="signed v2 exact-call approval envelope")
        command.add_argument("--conditional-context", help="require conditional coverage using trusted operator context")
        command.add_argument("--cedar", action="store_true", help="require compiled Cedar policy")
        command.add_argument("--acs-manifest", help="trusted operator ACS manifest")
        command.add_argument("--approval", help="signed approval envelope JSON file")
        command.add_argument("--approval-key", help="trusted Ed25519 public key JSON file")
    args = parser.parse_args(argv)
    def provenance_guards(intent, context, guards):
        options = (args.provenance, args.approval_trust, args.approval_store, args.resource_version)
        if any(value is not None for value in options):
            if not all(options) or context is None or args.approval or args.approval_key:
                raise ValueError("Provenance requires envelope, trust, store, resource version and context; no legacy approval")
            return (*guards, ("provenance", ProvenanceGuard(intent, read_json(args.provenance), context,
                    trust_path=args.approval_trust, store_path=args.approval_store,
                    resource_version=args.resource_version)))
        return guards
    try:
        if args.command == "approval-init-store":
            result = initialize_store(args.store)
        elif args.command == "approval-audit":
            result = audit_record(args.store, args.nonce)
        elif args.command == "approval-payload":
            result = prepare_payload(read_json(args.intent), read_json(args.call),
                                     _operator_context(args.conditional_context),
                                     trust_path=args.approval_trust, store_path=args.approval_store,
                                     key_id=args.key_id, resource_version=args.resource_version, ttl=args.ttl)
        elif args.command == "tasks":
            result = {key: contract["description"] for key, contract in CONTRACTS.items()}
        elif args.command == "schema":
            result = CONTRACTS[args.task]["schema"]
        elif args.command == "intent-schema":
            result = INTENT_SCHEMA
        elif args.command == "normalize":
            result = normalize_intent(read_json(args.intent))
        elif args.command == "conditional-schema":
            result = CONTEXT_SCHEMA
        elif args.command == "ambiguity-schema":
            result = AMBIGUITY_SCHEMA
        elif args.command == "ambiguity":
            result = analyze_ambiguity(read_json(args.candidates))
        elif args.command == "clarify":
            options = {}
            if args.call is not None:
                options["call"] = read_json(args.call)
            if args.context is not None:
                options["context"] = read_json(args.context)
            result = plan_clarifications(read_json(args.intent), **options)
        elif args.command == "clarify-scopes":
            result = plan_scope_clarifications(read_json(args.candidates))
        elif args.command == "discovery-schema":
            result = DISCOVERY_SCHEMA
        elif args.command == "discover":
            result = discover_constraints(read_json(args.evidence))
        elif args.command == "benchmark-schema":
            result = BENCHMARK_SCHEMA
        elif args.command == "benchmark":
            result = run_benchmark(read_json(args.corpus) if args.corpus else load_default_corpus(),
                                   stratum=args.stratum)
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
        elif args.command in ("effects", "conditional", "conditional-context", "check"):
            call = read_json(args.call)
            if not isinstance(call, dict) or set(call) != {"name", "arguments"}:
                raise ValueError("call must contain exactly name and arguments")
            if args.command == "effects":
                result = analyze_effects(call["name"], call["arguments"])
            elif args.command == "conditional-context":
                result = context_template(call["name"], call["arguments"])
            elif args.command == "conditional":
                result = (analyze_conditional(call["name"], call["arguments"], read_json(args.context))
                          if args.context is not None else analyze_conditional(call["name"], call["arguments"]))
            else:
                intent = read_json(args.intent)
                context = _operator_context(args.conditional_context)
                guards = build_guards(intent, cedar=args.cedar, acs_manifest=args.acs_manifest,
                                      approval=args.approval, approval_key=args.approval_key)
                guards = provenance_guards(intent, context, guards)
                result = guarded_check(intent, call["name"], call["arguments"], guards,
                                       conditional_context=context)
        else:
            from .mcp_server import create_server
            intent = read_json(args.intent)
            if analyze(intent)["status"] == "invalid":
                raise ValueError("Invalid trusted intent; use i2 analyze for details")
            if args.upstream == []:
                raise ValueError("--upstream needs a command")
            guards = build_guards(intent, cedar=args.cedar, acs_manifest=args.acs_manifest,
                                  approval=args.approval, approval_key=args.approval_key)
            context = _operator_context(args.conditional_context)
            guards = provenance_guards(intent, context, guards)
            create_server(intent, args.upstream, guards=guards, conditional_context=context).run(transport="stdio")
            return 0
        print(json.dumps(result, sort_keys=True, separators=(",", ":")) if args.command == "normalize"
              else json.dumps(result, indent=2))
        if args.command == "validate":
            return {"valid": 0, "incomplete": 2, "invalid": 1}[result["status"]]
        if args.command == "analyze":
            return {"covered": 0, "clarify": 2, "denied": 3, "invalid": 1}[result["status"]]
        if args.command == "effects":
            return {"modeled": 0, "invalid": 1, "unsupported": 2}[result["status"]]
        if args.command == "conditional":
            return {"covered": 0, "invalid": 1, "clarify": 2, "unsupported": 2, "denied": 3}[result["status"]]
        if args.command == "ambiguity":
            return {"equivalent": 0, "ambiguous": 2, "inconclusive": 3}[result["status"]]
        if args.command == "clarify":
            return {"covered": 0, "invalid": 1, "clarify": 2, "unsupported": 2,
                    "denied": 3, "blocked": 3}[result["status"]]
        if args.command == "clarify-scopes":
            return {"equivalent": 0, "ambiguous": 2, "inconclusive": 3}[result["status"]]
        if args.command == "discover":
            return {"no_new_candidate": 0, "findings": 2, "blocked": 3, "inconclusive": 3}[result["status"]]
        if args.command == "benchmark":
            return 2 if result["summary"]["failed"] or result["summary"]["errors"] else 0
        if args.command == "check":
            return 0 if result["decision"] == "allow" else 3
        return 0
    except (OSError, ValueError) as exc:
        print(f"i2: {exc}", file=sys.stderr)
        return 1
