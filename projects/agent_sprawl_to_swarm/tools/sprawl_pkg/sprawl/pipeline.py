"""End-to-end pipeline: inventory -> rationalize -> govern -> consolidate -> selective swarm.

Optional inputs
  * ``judgments_text`` - LLM-judge verdicts (see judge.py) for borderline merges and unplaced agents.
  * ``traces_text``    - trace data; swarm evidence is derived from it (see traces.py).
  * ``evidence_text``  - hand-supplied swarm evidence; merged with trace-derived evidence.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import yaml

from .common import load_records
from .consolidate import consolidate
from .govern import govern
from .inventory import build_inventory
from .judge import build_packet, parse_judgments
from .rationalize import apply_rationalization, rationalize
from .swarm import plan_swarm
from .tables import load_policy
from .traces import derive_evidence


def _merge_evidence(manual_text: str, derived: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    manual = json.loads(manual_text) if (manual_text or "").strip() else []
    manual = manual if isinstance(manual, list) else [manual]
    out = list(manual)
    seen = {tuple(sorted(e.get("agents", []))) for e in manual}
    out += [e for e in derived if tuple(sorted(e["agents"])) not in seen]
    return out


def run_pipeline(agents_text: str, evidence_text: str = "", judgments_text: str = "",
                 traces_text: str = "", policy_text: str = "") -> Dict[str, Any]:
    tables = load_policy(policy_text)
    judgments = parse_judgments(judgments_text)
    inventory = build_inventory(agents_text)
    rational = rationalize(agents_text, judgments, tables)

    # Stages 3-5 run on the rationalized estate (merged/washed agents removed).
    survivors = apply_rationalization(agents_text, rational)
    survivors_text = yaml.safe_dump_all(survivors, sort_keys=False)

    governance = govern(survivors_text)
    consolidation = consolidate(survivors_text, judgments=judgments)

    trace_result = derive_evidence(traces_text, [r["name"] for r in load_records(survivors_text)])
    evidence = _merge_evidence(evidence_text, trace_result["evidence"])
    swarm = plan_swarm(
        survivors_text,
        evidence_text=json.dumps(evidence),
        blocked_agents=governance["promotion_gate"]["blocked_agents"],
        depth_after=consolidation["depth_after"],
        tables=tables,
    )
    packet = build_packet(agents_text) if not (judgments["merge"] or judgments["cluster"]) else None
    judged = bool(rational["judge_applied"] or consolidation["judge_applied"])
    return {
        "summary": {
            "agents_before": inventory["total_agents"],
            "agents_after_rationalization": len(survivors),
            "governance_gate_passed": governance["promotion_gate"]["passed"],
            "blocked_agents": governance["promotion_gate"]["blocked_agents"],
            "depth_before": consolidation["structure_before"]["max_depth_before"],
            "depth_after": consolidation["depth_after"],
            "reliability_before": consolidation["reliability"]["before"],
            "reliability_after": consolidation["reliability"]["after"],
            "swarm_pilots": swarm["pilot_count"],
            "judge_applied": judged,
            "judge_pending": bool(packet and packet["needs_judging"]),
            "trace_derived_evidence": len(trace_result["evidence"]),
        },
        "stages": {
            "1_inventory": inventory,
            "2_rationalize": rational,
            "3_govern": governance,
            "4_consolidate": consolidation,
            "5_selective_swarm": swarm,
        },
        "traces": trace_result,
        "judge_packet": packet,
        "rationalized_agents": survivors,
    }


def render_markdown(result: Dict[str, Any]) -> str:
    s, st = result["summary"], result["stages"]
    out = ["# Agent sprawl -> governed multi-agent report", "",
           "| Metric | Before | After |", "|---|---|---|",
           f"| Agents | {s['agents_before']} | {s['agents_after_rationalization']} |",
           f"| Max delegation depth | {s['depth_before']} | {s['depth_after']} |",
           f"| End-to-end reliability (p=0.90/hop) | {s['reliability_before']} | {s['reliability_after']} |",
           f"| Governance gate | - | {'PASS' if s['governance_gate_passed'] else 'FAIL'} |",
           f"| Swarm pilots approved | - | {s['swarm_pilots']} |", ""]

    inv = st["1_inventory"]
    out += ["## 1. Inventory", f"- {inv['total_agents']} agents ({inv['by_kind']})",
            f"- Unowned: {', '.join(inv['unowned']) or 'none'}",
            f"- Orphans (never referenced, no collaborators): {', '.join(inv['orphans']) or 'none'}", ""]

    rat = st["2_rationalize"]
    out += ["## 2. Rationalize"]
    out += [f"- MERGE [{m['decided_by']}]: {m['recommendation']} (desc={m['description_similarity']}, tools={m['tool_overlap']}"
            + (f", rules: band#{m['rules']['similarity_band']}/guard#{m['rules']['merge_decision']})"
               if m["decided_by"] == "heuristic" else ")")
            for m in rat["merge_candidates"]] or ["- No duplicates found"]
    out += [f"- GUARD BLOCKED {' + '.join(g['agents'])}: {g['blocked_because']}" for g in rat["guard_blocked"]]
    out += [f"- CONVERT: `{w['agent']}` -> {w['recommendation']}" for w in rat["agent_washing"]]
    out += [f"- JUDGE [{j['verdict']}] {' + '.join(j['agents'])} (was {j['previous']}): {j['reason'] or 'no reason given'}"
            for j in rat["judge_applied"]]
    out += [f"- JUDGE REJECTED {' + '.join(j.get('agents', []))}: {j['rejected_because']}" for j in rat["judge_rejected"]]
    out += [f"- Estimated agents after: {rat['estimated_agents_after']} (from {rat['agents_before']})", ""]

    gov = st["3_govern"]
    out += ["## 3. Govern"]
    out += [f"- [{f['severity'].upper()}] {f['agent']}: {f['code']} - {f['message']}" for f in gov["findings"]] or ["- Clean"]
    out += [f"- Gate: {'PASS' if gov['promotion_gate']['passed'] else 'FAIL'} "
            f"(blocked: {', '.join(gov['promotion_gate']['blocked_agents']) or 'none'})", ""]

    con = st["4_consolidate"]
    out += ["## 4. Consolidate", f"- Root: `{con['proposed_hierarchy']['root']}`"]
    for d in con["proposed_hierarchy"]["domains"]:
        tagged = ", ".join(f"{n}" + (f" [{b}]" if b != "declared" else "") for n, b in d["basis"].items())
        out.append(f"- `{d['supervisor']}` -> {tagged}")
    if con["proposed_hierarchy"]["direct_to_root"]:
        out.append(f"- Direct to root: {', '.join(con['proposed_hierarchy']['direct_to_root'])}")
    out += [f"- JUDGE placed `{j['agent']}` in `{j['domain']}`: {j['reason'] or 'no reason given'}" for j in con["judge_applied"]]
    out += [f"- JUDGE REJECTED `{j.get('agent')}`: {j['rejected_because']}" for j in con["judge_rejected"]]
    out += [f"- Note: {n}" for n in con["notes"]] + [""]

    tr = result["traces"]
    if tr["metrics"].get("traces"):
        m = tr["metrics"]
        out += ["## Trace evidence", f"- {m['traces']} traces; avg hops {m.get('avg_hops', 0)}; avg {m.get('avg_trace_ms', 0)} ms"]
        out += [f"- {' <-> '.join(p['agents'])}: bounce rate {p['bounce_rate']:.0%} ({p['bounce_traces']} traces)"
                for p in m.get("pairs", [])]
        out += [f"- Note: {n}" for n in tr["notes"]] + [""]
    elif tr["notes"]:
        out += ["## Trace evidence"] + [f"- {n}" for n in tr["notes"]] + [""]

    sw = st["5_selective_swarm"]
    out += ["## 5. Selective swarm", f"- {sw['summary']}"]
    out += [f"- {' <-> '.join(p['agents'])}: **{p['decision']}** (rule {p['rule']}) - {p['rationale']}"
            for p in sw["swarm_candidates"]]
    out += [f"- Caveat: {sw['caveat']}", ""]

    if result.get("judge_packet") and result["judge_packet"]["needs_judging"]:
        p = result["judge_packet"]
        out += ["## Pending judge review",
                f"- {len(p['merge_pairs'])} borderline merge pair(s), {len(p['cluster_candidates'])} agent(s) without a declared domain.",
                "- Run the judge step (`--emit-judge-packet`), then re-run with `--judgments`.", ""]
    return "\n".join(out)
