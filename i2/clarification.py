"""Offline prioritization of existing intent constraints and validated witnesses.

Scores are ordinal decision aids, not calibrated probabilities or permissions.
No answer is applied, and no tool is invoked.
"""
from copy import deepcopy

from .ambiguity import analyze_ambiguity
from .conditional import analyze_conditional, context_template
from .effects import analyze_effects
from .engine import CONTRACTS, RISK, analyze, check_call
from .policy import digest

TIERS = tuple(sorted(RISK, key=RISK.get))
_ABSENT = object()


def _counts(requirements):
    return tuple(sum(r["risk"] == tier for r in requirements) for tier in TIERS)


def _vector(requirements):
    return dict(zip(TIERS, _counts(requirements)))


def _rank(questions):
    """Higher severity first, then guaranteed and potential resolution."""
    def key(q):
        return (RISK[q["risk"]],
                *(-q["guaranteed_resolution"][tier] for tier in TIERS),
                *(-q["total_branch_resolution"][tier] for tier in TIERS),
                q["kind"] != "fact", q["id"])
    return sorted(questions, key=key)


def _single(item, kind):
    count = _vector([item])
    return {"id": f'{kind}:{item["dimension"]}', "kind": kind,
            "dimension": item["dimension"], "risk": item["risk"],
            "question": item["question"], "reason": item["reason"],
            "guaranteed_resolution": count,
            "total_branch_resolution": {k: 2*v for k, v in count.items()},
            "resolution_unit": "single_constraint_decision",
            "answer_options": ["provide_authoritative_value", "decline", "unknown"] if kind == "intent"
            else ["confirmed", "denied", "unknown"]}


def _fact_questions(name, arguments, context, initial):
    # One question per distinct fact, irrespective of how many rules depend on it.
    unknown = {r["dimension"]: r for r in initial["requirements"] if r["state"] == "unknown"}
    for fact in sorted({q["fact"] for q in initial["clarifications"] if "fact" in q}):
        affected = [r for r in unknown.values() if fact in r["unresolved_facts"]]
        outcomes = {}
        vectors = []
        for label, value in (("yes", True), ("no", False)):
            hypothetical = deepcopy(context)
            hypothetical["facts"][fact] = value
            report = analyze_conditional(name, arguments, hypothetical)
            after = {r["dimension"]: r for r in report["requirements"]}
            resolved = [r for r in affected if after[r["dimension"]]["applicability"] != "unknown"]
            vectors.append(_counts(resolved))
            outcomes[label] = {
                "resolved_applicability": sorted(r["dimension"] for r in resolved),
                "new_confirmation_needed": sorted(r["dimension"] for r in resolved
                                                  if after[r["dimension"]]["state"] == "missing"),
                "remaining_unknown": report["coverage"]["unknown"],
                "remaining_missing": report["coverage"]["missing"],
                "hypothetical_status": report["status"],
            }
        outcomes["unknown"] = {"resolved_applicability": [], "new_confirmation_needed": [],
                               "remaining_unknown": initial["coverage"]["unknown"],
                               "remaining_missing": initial["coverage"]["missing"],
                               "hypothetical_status": initial["status"]}
        source = next(q for q in initial["clarifications"] if q.get("fact") == fact)
        # Lexicographic worst branch (one actual outcome), not independent minima
        # or a probabilistic average; the sum is merely a deterministic tie-break.
        yield {"id": f"fact:{fact}", "kind": "fact", "fact": fact,
               "risk": min((r["risk"] for r in affected), key=RISK.get),
               "question": source["question"], "reason": "unknown_applicability",
               "affected_dimensions": sorted(r["dimension"] for r in affected),
               "answer_options": ["yes", "no", "unknown"],
               "outcomes": outcomes,
               "resolution_unit": "applicability_not_approval",
               "guaranteed_resolution": dict(zip(TIERS, min(vectors))),
               "total_branch_resolution": dict(zip(TIERS, map(sum, zip(*vectors))))}


def plan_clarifications(intent, call=_ABSENT, *, context=_ABSENT):
    """Prioritize missing intent, then facts and confirmations for a matching call.

    Conditional questions are deferred until native base coverage is complete
    and exact-call comparison succeeds. Unknown/decline answers never authorize.
    """
    base = analyze(intent)
    result = {"status": base["status"], "task": base["task"], "phase": "intent",
              "authorization_evaluated": False, "state_verified": False,
              "score_assumption": "decisive_valid_answer_only; unknown_resolves_nothing",
              "questions": [], "deferred_dimensions": [], "native_scope_checked": False, "reason": None}
    if base["status"] in ("invalid", "denied"):
        return result
    if call is _ABSENT:
        if context is not _ABSENT:
            return dict(result, status="invalid", reason="context_requires_call")
    else:
        if type(call) is not dict or set(call) != {"name", "arguments"}:
            return dict(result, status="invalid", reason="invalid_call_shape")
        name, arguments = call["name"], call["arguments"]
        effects = analyze_effects(name, arguments)
        if effects["status"] != "modeled":
            return dict(result, status=effects["status"], reason=effects["reason"])
        if base["task"] not in effects["tasks"]:
            return dict(result, status="blocked", reason="task_call_mismatch")
        conditional = (analyze_conditional(name, arguments) if context is _ABSENT
                       else analyze_conditional(name, arguments, context))
        if conditional["status"] in ("invalid", "unsupported", "denied"):
            return dict(result, status=conditional["status"], phase="conditional",
                        reason=conditional.get("reason", "conditional_veto"))
    if base["status"] == "clarify":
        questions = [_single(q, "intent") for q in base["clarifications"]]
        approval = CONTRACTS[base["task"]].get("approval")
        # Scope must be specified before asking for write consent.
        if any(q["dimension"] != approval for q in questions):
            result["deferred_dimensions"] = [q["dimension"] for q in questions if q["dimension"] == approval]
            questions = [q for q in questions if q["dimension"] != approval]
        result["questions"] = _rank(questions)
        result["reason"] = "base_coverage_required"
        return result
    if call is _ABSENT:
        return dict(result, reason="no_call_evaluated")
    # Do not solicit additional approval for a call outside the confirmed intent.
    verdict = check_call(intent, name, arguments)
    if verdict["decision"] != "allow":
        return dict(result, status="blocked", native_scope_checked=True, reason=verdict["reason"])
    if context is _ABSENT:
        context = context_template(name, arguments)
    questions = list(_fact_questions(name, arguments, context, conditional))
    questions.extend(_single(q, "confirmation") for q in conditional["clarifications"] if "fact" not in q)
    return dict(result, phase="conditional", status=conditional["status"], native_scope_checked=True,
                call_digest=context["call_digest"], coverage=conditional["coverage"],
                questions=_rank(questions))


def plan_scope_clarifications(document):
    """Rank concrete PR #7 disagreements, not a new symbolic decision engine.

    Pair separation and worst-case eliminated candidates count supplied
    alternatives, not probability or exhaustive scope coverage.
    """
    report = analyze_ambiguity(document)
    questions = {}
    for query in report["queries"]:
        if query["status"] != "different":
            continue
        call = query["witness"]
        key = digest(call)
        if key in questions:
            continue
        effects = query["effects"]
        conditional = analyze_conditional(call["name"], call["arguments"])
        requirements = conditional["requirements"]
        active = [r for r in requirements if r["applicability"] != "false"]
        known = [r for r in active if r["applicability"] == "true"]
        # Unknown consequences remain possible; never assume absence. If
        # the conditional model drifts, retain a conservative critical rank.
        risk = min((r["risk"] for r in active), key=RISK.get, default="critical")
        if conditional["status"] in ("unsupported", "invalid"):
            risk = "critical"
        membership = query["hypothetical_membership"]
        yes = sorted(k for k, permitted in membership.items() if permitted)
        no = sorted(k for k, permitted in membership.items() if not permitted)
        # Do not publish free-text arguments. The original scope input and
        # ambiguity command are needed to review exact payloads locally.
        questions[key] = {
            "id": f"witness:{key}", "kind": "scope", "risk": risk,
            "question": "Should this exact example be inside the intended scope? Review its full arguments locally before answering.",
            "operation": query["operation"], "partition": query["partition"],
            "call_digest": key, "target": effects["target"],
            "payload_omitted": bool(set(call["arguments"]) - set(effects["target"]) -
                                    {"method", "state"}),
            "direct_effects": [e["kind"] for e in effects["direct"]],
            "possible_requirements": sorted(r["dimension"] for r in active),
            "known_applicable_risk": min((r["risk"] for r in known), key=RISK.get, default=None),
            "answer_options": ["inside_scope", "outside_scope", "neither_or_unknown"],
            "candidate_partition": {"inside_scope": yes, "outside_scope": no},
            "guaranteed_candidate_elimination_if_binary_answer": min(len(yes), len(no)),
            "separated_candidate_pairs": len(yes)*len(no),
        }
    ranked = sorted(questions.values(), key=lambda q: (
        RISK[q["risk"]], RISK.get(q["known_applicable_risk"], len(RISK)),
        -q["guaranteed_candidate_elimination_if_binary_answer"],
        -q["separated_candidate_pairs"], q["operation"], q["id"]))
    return {"status": report["status"], "complete": report["complete"],
            "authorization_evaluated": False, "state_verified": False,
            "candidate_ids": report["candidate_ids"], "query_counts": report["counts"],
            "questions": ranked}
