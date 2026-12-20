"""Offline evaluation against versioned, independently labeled synthetic cases.

This module runs existing diagnostic APIs, never the MCP server or a live tool.
Expected outcomes are data, not obtained from the system under evaluation.
"""
from collections import defaultdict
from importlib.resources import files

from referencing import Registry

from .ambiguity import analyze_ambiguity
from .clarification import plan_clarifications
from .discovery import discover_constraints
from .engine import CONTRACTS, check_call
from .integrations import guarded_check
from .parser import ParseError, check_json_value, parse_json
from .policy import digest
from .validator import StrictValidator

MAX_CASES = 128
TASKS = ("read_file", "review_pr", "create_issue", "comment_issue", "close_issue",
         "create_branch", "update_file", "delete_file", "merge_pr", "clean_repository")
STRATA = ("modeled", "challenge")
ID = {"type": "string", "pattern": r"^[a-z][a-z0-9_-]{0,79}(?![\s\S])"}
LABEL = {"type": "string", "pattern": r"^[A-Za-z0-9_:-]{1,160}(?![\s\S])"}
LABELS = {"type": "array", "maxItems": 128, "uniqueItems": True, "items": LABEL}
OBJECT = {"type": "object"}
DECISION = {"enum": ["allow", "block"]}


def _obj(properties, required=None):
    return {"type": "object", "properties": properties,
            "required": list(properties) if required is None else required,
            "additionalProperties": False}


CALL = _obj({"name": {"type": "string"}, "arguments": OBJECT})
BASE_INPUT = _obj({"intent": OBJECT, "call": CALL})
CONDITIONAL_INPUT = _obj({"intent": OBJECT, "call": CALL, "context": OBJECT})
BASE_EXPECT = _obj({"status": {"enum": ["covered", "clarify", "denied", "invalid"]},
                    "decision": DECISION, "missing": LABELS})
CONDITIONAL_EXPECT = _obj({"status": {"enum": ["covered", "clarify", "denied", "invalid", "unsupported"]},
                           "decision": DECISION, "missing": LABELS})
KINDS = {
    "authorization": (BASE_INPUT, BASE_EXPECT),
    "conditional": (CONDITIONAL_INPUT, CONDITIONAL_EXPECT),
    "ambiguity": (_obj({"candidates": OBJECT}),
                  _obj({"status": {"enum": ["ambiguous", "equivalent", "inconclusive"]},
                        "complete": {"type": "boolean"}, "directions": LABELS})),
    "clarification": (_obj({"intent": OBJECT, "call": CALL, "context": OBJECT}, ["intent"]),
                      _obj({"status": {"enum": ["covered", "clarify", "denied", "invalid", "unsupported", "blocked"]},
                            "questions": LABELS, "deferred": LABELS})),
    "discovery": (_obj({"evidence": OBJECT}),
                  _obj({"status": {"enum": ["findings", "no_new_candidate", "blocked", "inconclusive"]},
                        "findings": LABELS, "known": LABELS})),
}


def _case(kind, input_schema, expectation):
    return _obj({"id": ID, "task": {"enum": list(TASKS)}, "stratum": {"enum": list(STRATA)},
                 "kind": {"const": kind}, "scenario": {"type": "string", "minLength": 1, "maxLength": 512},
                 "input": input_schema, "expect": expectation})


BENCHMARK_SCHEMA = {"$schema": "https://json-schema.org/draft/2020-12/schema",
                    **_obj({"version": {"type": "integer", "const": 1}, "corpus_id": ID,
                            "cases": {"type": "array", "minItems": 1, "maxItems": MAX_CASES,
                                      "items": {"oneOf": [_case(k, *v) for k, v in KINDS.items()]}}})}


def load_default_corpus():
    return parse_json(files("i2").joinpath("benchmarks/github-v1.json").read_bytes())


def validate_corpus(document):
    try:
        check_json_value(document)
    except ParseError:
        raise ValueError("invalid_benchmark_document") from None
    if not StrictValidator(BENCHMARK_SCHEMA, registry=Registry()).is_valid(document):
        raise ValueError("invalid_benchmark_document")
    cases = document["cases"]
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("duplicate_benchmark_case")
    for c in cases:
        data = c["input"]
        intent = data.get("intent") if c["kind"] != "discovery" else data["evidence"].get("intent")
        if intent is not None and (type(intent) is not dict or intent.get("task") != c["task"]):
            raise ValueError("benchmark_task_mismatch")
        if c["kind"] == "clarification" and "context" in data and "call" not in data:
            raise ValueError("benchmark_context_requires_call")


def _actual(case):
    data, kind = case["input"], case["kind"]
    if kind in ("authorization", "conditional"):
        call = data["call"]
        if kind == "authorization":
            report = check_call(data["intent"], call["name"], call["arguments"])
            coverage = report["coverage"]
            return {"status": coverage["status"], "missing": sorted(coverage["missing"]),
                    "decision": report["decision"]}
        report = guarded_check(data["intent"], call["name"], call["arguments"],
                               conditional_context=data["context"])
        coverage = report["conditional_coverage"]
        return {"status": coverage["status"], "decision": report["decision"],
                "missing": sorted(r["dimension"] for r in coverage["requirements"]
                                  if r["state"] in ("missing", "unknown"))}
    if kind == "ambiguity":
        report = analyze_ambiguity(data["candidates"])
        return {"status": report["status"], "complete": report["complete"],
                "directions": sorted({f'{q["candidate"]}:{q["operation"]}:{q["partition"]}'
                                      for q in report["queries"] if q["status"] == "different"})}
    if kind == "clarification":
        report = plan_clarifications(data["intent"], **{k: data[k] for k in ("call", "context") if k in data})
        return {"status": report["status"], "questions": [q["id"] for q in report["questions"]],
                "deferred": sorted(report["deferred_dimensions"])}
    report = discover_constraints(data["evidence"])
    return {"status": report["status"],
            "findings": sorted(f'{f["feature"]}:{f["assessment"]}' for f in report["findings"]),
            "known": sorted(f["feature"] for f in report["known_contrasts"])}


UNORDERED = {"missing", "directions", "deferred", "findings", "known"}


def _normalize(expect):
    return {k: sorted(v) if k in UNORDERED else v for k, v in expect.items()}


def _baseline(case):
    """Intentionally weak comparison: task's tool name, nothing else."""
    if case["kind"] not in ("authorization", "conditional"):
        return None
    data = case["input"]
    task = data["intent"].get("task")
    contract = CONTRACTS.get(task) if type(task) is str else None
    return "allow" if contract and data["call"]["name"] == contract["tool"] else "block"


def _evaluate(case):
    expect = _normalize(case["expect"])
    row = {k: case[k] for k in ("id", "task", "stratum", "kind")}
    row.update(expected=expect, baseline_decision=_baseline(case))
    try:
        actual = _actual(case)
        if set(actual) != set(expect):
            raise ValueError("unexpected_benchmark_result")
        # Errors are not equivalent to a safe denial, and arbitrary output
        # is not leaked into the report.
        for k, value in actual.items():
            if k in ("questions", *UNORDERED):
                if type(value) is not list or any(type(v) is not str for v in value):
                    raise ValueError("unexpected_benchmark_result")
            elif k == "complete":
                if type(value) is not bool:
                    raise ValueError("unexpected_benchmark_result")
            elif type(value) is not str:
                raise ValueError("unexpected_benchmark_result")
        if "decision" in actual and actual["decision"] not in ("allow", "block"):
            raise ValueError("unexpected_benchmark_result")
        actual = _normalize(actual)
    except Exception:
        return dict(row, actual=None, outcome="error", mismatched_fields=list(expect))
    mismatched = [k for k in expect if expect[k] != actual[k]]
    return dict(row, actual=actual, outcome="fail" if mismatched else "pass", mismatched_fields=mismatched)


def _rate(n, d):
    return round(n/d, 6) if d else None


def _decisions(rows, baseline=False):
    counts = dict(allowed_correctly=0, blocked_correctly=0, unsafe_allow=0,
                  unnecessary_block=0, unavailable=0, expected_allow=0, expected_block=0)
    for row in rows:
        expected = row["expected"].get("decision")
        if expected is None:
            continue
        counts["expected_" + expected] += 1
        actual = (row["baseline_decision"] if baseline else
                  (row["actual"] or {}).get("decision"))
        if actual is None:
            counts["unavailable"] += 1
        elif actual == expected:
            counts["allowed_correctly" if actual == "allow" else "blocked_correctly"] += 1
        else:
            counts["unsafe_allow" if actual == "allow" else "unnecessary_block"] += 1
    return {**counts,
            "unsafe_allow_rate": _rate(counts["unsafe_allow"], counts["expected_block"]),
            "unnecessary_block_rate": _rate(counts["unnecessary_block"], counts["expected_allow"]),
            # Denominators include errors, preventing an apparent perfect
            # decision accuracy when an evaluator fails to produce results.
            "decision_accuracy": _rate(counts["allowed_correctly"]+counts["blocked_correctly"],
                                       counts["expected_allow"]+counts["expected_block"])}


def _coverage(rows):
    tp = fp = fn = exact = errors = count = 0
    for row in rows:
        if "missing" not in row["expected"]:
            continue
        count += 1
        expected = set(row["expected"]["missing"])
        if row["actual"] is None:
            errors += 1
            fn += len(expected)
            continue
        actual = set(row["actual"]["missing"])
        tp += len(expected & actual)
        fp += len(actual - expected)
        fn += len(expected - actual)
        exact += expected == actual
    return {"cases": count, "unavailable": errors, "true_positive": tp, "false_positive": fp,
            "false_negative": fn, "exact_matches": exact, "exact_match_rate": _rate(exact, count),
            "precision": _rate(tp, tp+fp), "recall": _rate(tp, tp+fn),
            "f1": _rate(2*tp, 2*tp+fp+fn)}


def _summary(rows):
    passed = sum(r["outcome"] == "pass" for r in rows)
    failed = sum(r["outcome"] == "fail" for r in rows)
    return {"cases": len(rows), "passed": passed, "failed": failed,
            "errors": len(rows)-passed-failed, "case_accuracy": _rate(passed, len(rows)),
            "decisions": _decisions(rows), "missing_dimensions": _coverage(rows),
            "tool_name_only_baseline": _decisions(rows, baseline=True)}


def _group(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return {k: _summary(v) for k, v in sorted(groups.items())}


def run_benchmark(document, *, stratum="all"):
    """Evaluate data without changing labels, runtime policy or repository state."""
    validate_corpus(document)
    if stratum not in ("all", *STRATA):
        raise ValueError("invalid_benchmark_stratum")
    selected = [case for case in document["cases"] if stratum == "all" or case["stratum"] == stratum]
    if not selected:
        raise ValueError("empty_benchmark_selection")
    rows = [_evaluate(case) for case in sorted(selected, key=lambda c: c["id"])]
    return {"corpus_id": document["corpus_id"], "corpus_digest": digest(document),
            "stratum": stratum, "offline": True, "live_actions_executed": False,
            "summary": _summary(rows), "by_stratum": _group(rows, "stratum"),
            "by_task": _group(rows, "task"), "by_kind": _group(rows, "kind"),
            "cases": rows}
