"""Stage 5 - Selective swarm: allow handoff/peer patterns only where evidence justifies them.

The pilot/defer/blocked call is made by the ``swarm_decision`` table (tables.py), evaluated first-match-wins, so
every decision reports the rule number that fired. Evidence must be structured::

    {"agents": ["a", "b"], "kind": "bounce", "traces": 20, "bounce_traces": 8, "bounce_rate": 0.4, "symptom": "..."}
    {"agents": ["a", "b"], "kind": "misroute", "symptom": "..."}

Evidence without a recognised ``kind`` (e.g. free text only) is never turned into a pilot; it falls to the
table's default (defer).
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

from .common import bidirectional_pairs, build_graph, load_records
from .decisions import evaluate
from .tables import default_tables

SWARM_PREREQS = [
    "Governance gate (stage 3) passed for both agents",
    "Hierarchy depth <= 2 after consolidation",
    "Max-iteration / max-handoff cap defined (e.g. 3)",
    "Explicit context-transfer contract (context variables or structured state object)",
    "Termination rule and fallback agent defined",
    "Both agents traced end-to-end in observability before and after the change",
]

_FACT_KEYS = ("traces", "bounce_traces", "bounce_rate")
# When one pair has several evidence items the conservative reading wins: a misroute (fixable by the supervisor)
# outranks a bounce, so a swarm is never piloted while routing is still a suspect.
_KIND_PRIORITY = {"misroute": 0, "bounce": 1}


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _evidence_kind(ev: Optional[Dict[str, Any]]) -> str:
    if ev is None:
        return "none"
    kind = ev.get("kind")
    if kind == "misroute":
        return "misroute"
    if kind == "bounce" and all(_is_num(ev.get(k)) for k in _FACT_KEYS):
        return "bounce"
    return "unstructured"


def _parse_evidence(evidence_text: str) -> List[Dict[str, Any]]:
    evidence_text = (evidence_text or "").strip()
    if not evidence_text:
        return []
    data = json.loads(evidence_text)
    return data if isinstance(data, list) else [data]


def plan_swarm(agents_text: str, evidence_text: str = "", blocked_agents: Optional[Iterable[str]] = None,
               depth_after: int = 2, tables: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    tables = tables or default_tables()
    blocked = set(blocked_agents or [])
    records = load_records(agents_text)
    graph = build_graph(records)
    names = {r["name"] for r in records}

    candidates: Dict[tuple, Dict[str, Any]] = {}
    for pair in bidirectional_pairs(graph):
        candidates[tuple(sorted(pair))] = {"agents": list(pair), "signals": ["agents already call each other (peer interaction)"],
                                           "evidence": []}
    for ev in _parse_evidence(evidence_text):
        if not isinstance(ev, dict):
            continue
        agents = [a for a in ev.get("agents", []) if a in names]
        if len(agents) < 2:
            continue
        key = tuple(sorted(agents[:2]))
        cand = candidates.setdefault(key, {"agents": list(key), "signals": [], "evidence": []})
        cand["signals"].append(f"evidence: {ev.get('symptom') or ev.get('kind') or 'unspecified'}")
        cand["evidence"].append(ev)

    plans: List[Dict[str, Any]] = []
    for cand in candidates.values():
        ev = min(cand["evidence"], key=lambda e: _KIND_PRIORITY.get(e.get("kind"), 9)) if cand["evidence"] else None
        facts: Dict[str, Any] = {
            "evidence_kind": _evidence_kind(ev),
            "governance_failed": bool(set(cand["agents"]) & blocked),
            "depth_after": depth_after,
        }
        if facts["evidence_kind"] == "bounce":
            facts.update({k: ev[k] for k in _FACT_KEYS})
        verdict = evaluate(tables["swarm_decision"], facts)
        decision = verdict["decision"]
        why = verdict["reason"]
        if decision == "blocked" and facts["governance_failed"]:
            why = "governance gate failed for " + ", ".join(sorted(set(cand["agents"]) & blocked))
        plans.append({
            "agents": cand["agents"], "signals": cand["signals"], "decision": decision, "rationale": why,
            "rule": verdict["rule"], "facts": facts,
            "pattern": "handoff (peer-to-peer) with iteration cap" if decision == "pilot" else None,
            "prerequisites": SWARM_PREREQS if decision == "pilot" else [],
        })

    pilots = [p for p in plans if p["decision"] == "pilot"]
    return {
        "stage": "5_selective_swarm",
        "swarm_candidates": plans,
        "pilot_count": len(pilots),
        "summary": ("No swarm needed; supervisor hierarchy is sufficient." if not pilots else
                    f"{len(pilots)} pair(s) approved for a bounded handoff pilot."),
        "caveat": "Orchestrate does not support parallel collaborator execution (defect DT456088); "
                  "model concurrency in an agentic workflow rather than assuming a parallel swarm.",
    }
