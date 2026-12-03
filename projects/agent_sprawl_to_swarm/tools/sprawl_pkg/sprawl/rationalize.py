"""Stage 2 - Rationalize: find duplicate/overlapping agents and agents that should be tools or workflows.

Two decision tables (see tables.py) drive the merge logic:
  * ``similarity_band`` turns description/tool similarity into duplicate | borderline | distinct;
  * ``merge_decision`` applies the guards (external / mixed-kind / cross-domain) to EVERY merge, whether the
    verdict came from the heuristic or from a judge.
Borderline pairs are surfaced for a judge (see judge.py); judge verdicts can promote a borderline pair to a merge
or veto a heuristic merge, subject to the same guards.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from .common import declared_domain, jaccard, load_records, overlap, tokens
from .decisions import evaluate
from .tables import default_tables

MAX_BORDERLINE = 10            # cap judge workload
REASONING_MARKERS = ("if ", "otherwise", "depending", "decide", "choose", "ambiguous", "escalate", "when the user")


def _agent_washing(r: Dict[str, Any]) -> Dict[str, Any]:
    """ADK three-question test: dynamic tool choice? conditional path? feedback loop?"""
    text = (r["instructions"] + " " + r["description"]).lower()
    dynamic_tools = len(r["tools"]) >= 2
    conditional = sum(text.count(m) for m in REASONING_MARKERS) >= 2
    feedback = any(w in text for w in ("retry", "try again", "verify", "re-check", "iterate", "refine"))
    answers = {"dynamic_tool_selection": dynamic_tools, "conditional_path": conditional, "feedback_loop": feedback}
    return {"answers": answers, "agent_washed": not r["collaborators"] and not any(answers.values())}


def _pair_key(a: str, b: str) -> Tuple[str, str]:
    return tuple(sorted((a, b)))  # type: ignore[return-value]


def _pick_survivor(members: List[Dict[str, Any]], preferred: Optional[str]) -> Dict[str, Any]:
    if preferred:
        for m in members:
            if m["name"] == preferred:
                return m
    return sorted(members, key=lambda r: (-len(r["tools"]), r["name"]))[0]


def _groups(pairs: List[Tuple[str, str]]) -> List[List[str]]:
    """Connected components over merge pairs (handles chains a-b, b-c)."""
    parent: Dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in pairs:
        parent[find(a)] = find(b)
    comps: Dict[str, List[str]] = {}
    for n in list(parent):
        comps.setdefault(find(n), []).append(n)
    return [sorted(c) for c in comps.values() if len(c) > 1]


def _merge_facts(a: Dict[str, Any], b: Dict[str, Any], band: str) -> Dict[str, Any]:
    kinds = {a["kind"], b["kind"]}
    pair_kind = "external" if "external" in kinds else ("mixed" if len(kinds) > 1 else "same")
    da, db = declared_domain(a), declared_domain(b)
    return {"band": band, "pair_kind": pair_kind, "domain_relation": "cross" if da and db and da != db else "same_or_unknown"}


def _guard_reason(verdict: Dict[str, Any], a: Dict[str, Any], b: Dict[str, Any]) -> str:
    reason = verdict["reason"]
    if "cross-domain" in reason:
        reason += f" ({declared_domain(a)} vs {declared_domain(b)})"
    return reason


def rationalize(agents_text: str, judgments: Optional[Dict[str, Any]] = None,
                tables: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    judgments = judgments or {}
    tables = tables or default_tables()
    records = load_records(agents_text)
    by_name = {r["name"]: r for r in records}

    washed: List[Dict[str, Any]] = []
    for r in records:
        if r["kind"] != "native":
            continue
        verdict = _agent_washing(r)
        if verdict["agent_washed"]:
            washed.append({
                "agent": r["name"],
                "answers": verdict["answers"],
                "recommendation": "Convert to a tool or workflow step; expose via MCP if deterministic.",
            })
    washed_names = {w["agent"] for w in washed}

    # --- heuristic scoring over agents that are not being converted -------------------------------------
    scored: Dict[Tuple[str, str], Dict[str, Any]] = {}
    pool = [r for r in records if r["name"] not in washed_names]
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            desc_sim = jaccard(tokens(a["description"]), tokens(b["description"]))
            tool_sim = overlap(set(a["tools"]), set(b["tools"]))
            band = evaluate(tables["similarity_band"], {
                "desc_similarity": desc_sim, "tool_overlap": tool_sim, "combined": desc_sim + tool_sim})
            guard = evaluate(tables["merge_decision"], _merge_facts(a, b, band["decision"]))
            scored[_pair_key(a["name"], b["name"])] = {
                "agents": [a["name"], b["name"]],
                "description_similarity": round(desc_sim, 3),
                "tool_overlap": round(tool_sim, 3),
                "score": round(0.7 * desc_sim + 0.3 * tool_sim, 3),
                "heuristic": guard["decision"] if guard["decision"] != "rejected" else "distinct",
                "guard_blocked": _guard_reason(guard, a, b) if guard["decision"] == "rejected" else None,
                "rules": {"similarity_band": band["rule"], "merge_decision": guard["rule"]},
            }

    # --- apply judge verdicts with the same merge guards -------------------------------------------------
    applied: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    preferred_survivor: Dict[Tuple[str, str], str] = {}
    final: Dict[Tuple[str, str], str] = {k: v["heuristic"] for k, v in scored.items()}
    guarded = [{"agents": v["agents"], "blocked_because": v["guard_blocked"], "rules": v["rules"]}
               for v in scored.values() if v["guard_blocked"]]

    for j in judgments.get("merge", []):
        agents = j.get("agents") or []
        verdict = j.get("verdict")
        reason = (j.get("reason") or "").strip()
        if len(agents) != 2 or verdict not in ("duplicate", "distinct"):
            rejected.append({**j, "rejected_because": "needs agents:[a,b] and verdict duplicate|distinct"})
            continue
        key = _pair_key(*agents)
        if key not in scored:
            why = "unknown agent(s)" if not all(a in by_name for a in agents) else "pair excluded (agent is being converted)"
            rejected.append({**j, "rejected_because": why})
            continue
        a, b = by_name[key[0]], by_name[key[1]]
        if verdict == "duplicate":
            guard = evaluate(tables["merge_decision"], _merge_facts(a, b, "duplicate"))
            if guard["decision"] == "rejected":
                rejected.append({**j, "rejected_because": _guard_reason(guard, a, b),
                                 "rule": guard["rule"]})
                continue
            if j.get("survivor") in key:
                preferred_survivor[key] = j["survivor"]
        previous = final[key]
        final[key] = verdict
        applied.append({"agents": list(key), "verdict": verdict, "previous": previous, "reason": reason})

    merge_pairs = [k for k, v in final.items() if v == "duplicate"]
    merge_groups: List[Dict[str, Any]] = []
    for names in _groups(merge_pairs):
        members = [by_name[n] for n in names]
        pref = next((preferred_survivor[k] for k in merge_pairs if k[0] in names and k in preferred_survivor), None)
        survivor = _pick_survivor(members, pref)
        merged = sorted(n for n in names if n != survivor["name"])
        merge_groups.append({
            "survivor": survivor["name"],
            "merged": merged,
            "recommendation": f"Merge {', '.join(repr(m) for m in merged)} into '{survivor['name']}' "
                              "(union tools, keep one description).",
        })

    survivor_of = {m: g["survivor"] for g in merge_groups for m in g["merged"]}
    merge_candidates = []
    for k in sorted(merge_pairs, key=lambda k: -scored[k]["score"]):
        s = scored[k]
        merge_candidates.append({
            "agents": s["agents"],
            "description_similarity": s["description_similarity"],
            "tool_overlap": s["tool_overlap"],
            "score": s["score"],
            "rules": s["rules"],
            "suggested_survivor": survivor_of.get(k[0]) or survivor_of.get(k[1]) or k[0],
            "decided_by": "judge" if any(a["agents"] == list(k) and a["verdict"] == "duplicate" for a in applied) else "heuristic",
            "recommendation": next(g["recommendation"] for g in merge_groups if set(k) <= {g["survivor"], *g["merged"]}),
        })

    borderline_pairs = [
        {**scored[k], "details": [{"name": n, "description": by_name[n]["description"], "tools": by_name[n]["tools"],
                                   "owner": by_name[n]["metadata"].get("owner")} for n in k]}
        for k in sorted((k for k, v in final.items() if v == "borderline"), key=lambda k: -scored[k]["score"])
    ][:MAX_BORDERLINE]

    over_segmented: List[str] = []
    single_use = [r for r in records if len(r["tools"]) <= 1 and not r["collaborators"] and r["kind"] == "native"]
    if len(single_use) >= 3:
        over_segmented = [r["name"] for r in single_use]

    removed = set(survivor_of) | washed_names
    return {
        "stage": "2_rationalize",
        "merge_candidates": merge_candidates,
        "merge_groups": merge_groups,
        "agent_washing": washed,
        "borderline_pairs": borderline_pairs,
        "guard_blocked": guarded,
        "judge_applied": applied,
        "judge_rejected": rejected,
        "over_segmented_agents": over_segmented,
        "agents_before": len(by_name),
        "agents_removed": sorted(removed),
        "estimated_agents_after": len(by_name) - len(removed),
    }


def apply_rationalization(agents_text: str, result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return surviving raw specs: merged-away agents are removed, their tools unioned into the group survivor,
    and collaborator references to removed agents are rewired to the survivor (or dropped if converted)."""
    specs = [copy.deepcopy(r["raw"]) for r in load_records(agents_text)]
    by_name = {s.get("name"): s for s in specs}
    redirect: Dict[str, str] = {}
    for g in result["merge_groups"]:
        keep = by_name.get(g["survivor"])
        for away in g["merged"]:
            redirect[away] = g["survivor"]
            src = by_name.get(away)
            if keep is not None and src is not None:
                tools = list(keep.get("tools") or [])
                tools += [t for t in (src.get("tools") or []) if t not in tools]
                keep["tools"] = tools
    for w in result["agent_washing"]:
        redirect.setdefault(w["agent"], "")  # no survivor; becomes a tool/workflow step

    survivors = []
    for s in specs:
        if s.get("name") in redirect:
            continue
        collabs: List[str] = []
        for c in s.get("collaborators") or []:
            c = redirect.get(c, c)
            if c and c != s.get("name") and c not in collabs:
                collabs.append(c)
        if "collaborators" in s:
            s["collaborators"] = collabs
        survivors.append(s)
    return survivors
