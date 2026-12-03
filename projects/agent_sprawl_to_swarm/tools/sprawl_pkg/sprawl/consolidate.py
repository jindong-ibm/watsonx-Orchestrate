"""Stage 4 - Consolidate under domain supervisors: cluster leaf agents, propose a shallow hierarchy,
and generate supervisor agent YAML specs."""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Optional, Set

from .common import (
    DEFAULT_STEP_ACCURACY,
    MAX_COLLABORATORS,
    bidirectional_pairs,
    build_graph,
    cyclic_nodes,
    declared_domain,
    jaccard,
    load_records,
    longest_path,
    normalize_domain,
    reliability,
    tokens,
    tool_objects,
)

CLUSTER_THRESHOLD = 0.12


def _signature(r: Dict[str, Any]) -> Set[str]:
    sig = tokens(r["description"])
    for t in r["tools"]:
        sig |= tool_objects(t)
    return sig


def _cluster(leaves: List[Dict[str, Any]], assignments: Dict[str, str]) -> Dict[str, Any]:
    """Domain basis, in priority order: declared (metadata/owner) > judge assignment > similarity clustering.

    Returns ``clusters`` (lists of records), ``basis`` (agent -> how it was placed) and
    ``judge_candidates`` (agents placed by the weakest basis, similarity, that a judge could place).
    """
    explicit: Dict[str, List[Dict[str, Any]]] = {}
    basis: Dict[str, str] = {}
    rest: List[Dict[str, Any]] = []
    for r in leaves:
        dom = declared_domain(r)
        if dom:
            explicit.setdefault(dom, []).append(r)
            basis[r["name"]] = "declared"
            continue
        judged = normalize_domain(assignments.get(r["name"]))
        if judged:
            explicit.setdefault(judged, []).append(r)
            basis[r["name"]] = "judge"
        else:
            rest.append(r)

    clusters = [[r] for r in rest]
    sigs = {r["name"]: _signature(r) for r in rest}

    def link(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> float:
        vals = [jaccard(sigs[x["name"]], sigs[y["name"]]) for x in a for y in b]
        return sum(vals) / len(vals)

    while len(clusters) > 1:
        best, pair = 0.0, None
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                s = link(clusters[i], clusters[j])
                if s > best:
                    best, pair = s, (i, j)
        if not pair or best < CLUSTER_THRESHOLD:
            break
        i, j = pair
        clusters[i] = clusters[i] + clusters[j]
        del clusters[j]
    for c in clusters:
        for r in c:
            basis[r["name"]] = "similarity" if len(c) > 1 else "unplaced"
    return {
        "clusters": list(explicit.values()) + clusters,
        "basis": basis,
        "judge_candidates": sorted(r["name"] for r in rest),
    }


def _domain_name(cluster: List[Dict[str, Any]], used: Set[str], assignments: Dict[str, str]) -> str:
    base = next((d for d in (declared_domain(r) or normalize_domain(assignments.get(r["name"])) for r in cluster) if d), "")
    if not base:
        counts: Counter = Counter()
        for r in cluster:
            for t in r["tools"]:
                counts.update(tool_objects(t))
        shared = [t for t, c in counts.most_common() if c >= 2]
        base = shared[0] if shared else "group"
    name, i = base, 2
    while name in used:
        name, i = f"{base}_{i}", i + 1
    used.add(name)
    return name


def _validate_assignments(raw: List[Dict[str, Any]], leaf_names: Set[str]) -> Dict[str, Any]:
    """Accept only well-formed judge assignments for known leaf agents; reject the rest with a reason."""
    valid: Dict[str, str] = {}
    applied: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for item in raw or []:
        agent, dom = item.get("agent"), normalize_domain(item.get("domain"))
        if not isinstance(agent, str) or not dom:
            rejected.append({**item, "rejected_because": "needs agent and domain"})
        elif agent not in leaf_names:
            rejected.append({**item, "rejected_because": "unknown or non-leaf agent"})
        else:
            valid[agent] = dom
            applied.append({"agent": agent, "domain": dom, "reason": (item.get("reason") or "").strip()})
    return {"valid": valid, "applied": applied, "rejected": rejected}


def consolidate(agents_text: str, step_accuracy: float = DEFAULT_STEP_ACCURACY,
                judgments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    records = load_records(agents_text)
    graph = build_graph(records)

    structural = {
        "cycles": sorted(cyclic_nodes(graph)),
        "bidirectional_pairs": [list(p) for p in bidirectional_pairs(graph)],
        "max_depth_before": longest_path(graph),
        "over_collaborator_limit": [r["name"] for r in records if len(r["collaborators"]) > MAX_COLLABORATORS],
    }

    leaves = [r for r in records if not r["collaborators"]]
    existing_supervisors = [r["name"] for r in records if r["collaborators"]]
    checked = _validate_assignments((judgments or {}).get("cluster", []), {r["name"] for r in leaves})
    assignments = checked["valid"]
    placed = _cluster(leaves, assignments)
    clusters = placed["clusters"]

    used: Set[str] = set()
    domains: List[Dict[str, Any]] = []
    direct_to_root: List[str] = []
    supervisor_specs: List[Dict[str, Any]] = []

    for cluster in sorted(clusters, key=lambda c: -len(c)):
        members = sorted(r["name"] for r in cluster)
        if len(cluster) == 1:
            direct_to_root.extend(members)
            continue
        dom = _domain_name(cluster, used, assignments)
        sup_name = f"{dom}_supervisor"
        desc = f"Routes {dom} requests to the right specialist: " + "; ".join(
            f"{r['name']} ({r['description'].split('.')[0][:70]})" for r in cluster)
        domains.append({"domain": dom, "supervisor": sup_name, "collaborators": members,
                        "within_limit": len(members) <= MAX_COLLABORATORS,
                        "basis": {n: placed["basis"].get(n, "similarity") for n in members}})
        supervisor_specs.append({
            "spec_version": "v1", "kind": "native", "name": sup_name, "style": "react_core",
            "llm": "groq/openai/gpt-oss-120b", "description": desc,
            "instructions": (
                f"You are the {dom} supervisor. Pick exactly one collaborator whose description matches the request "
                "and delegate. Do not answer from your own knowledge. If no collaborator matches, say so and stop "
                "(do not loop). Never delegate back to the caller."),
            "collaborators": members,
            "custom_agents_metadata": {"owner": "TBD", "env": "dev", "generated_by": "agent_sprawl_to_swarm", "tier": "domain_supervisor"},
        })

    root_children = [d["supervisor"] for d in domains] + sorted(direct_to_root)
    root_spec = {
        "spec_version": "v1", "kind": "native", "name": "enterprise_router", "style": "react_core",
        "llm": "groq/openai/gpt-oss-120b",
        "description": "Single entry point. Routes a request to the correct domain supervisor.",
        "instructions": ("Route each request to exactly one domain supervisor or specialist. Never answer directly. "
                         "If the request spans domains, handle them one at a time and merge the results."),
        "collaborators": root_children,
        "custom_agents_metadata": {"owner": "TBD", "env": "dev", "generated_by": "agent_sprawl_to_swarm", "tier": "root"},
    }
    supervisor_specs.append(root_spec)

    depth_after = 2 if domains else (1 if root_children else 0)
    notes: List[str] = []
    if len(root_children) > MAX_COLLABORATORS:
        notes.append(f"Root has {len(root_children)} children (> {MAX_COLLABORATORS}); add a tier or raise WO_MAX_COLLABORATORS.")
    if existing_supervisors:
        notes.append("Existing supervisors " + ", ".join(sorted(existing_supervisors)) +
                     " are superseded by the proposed domain supervisors; retire or re-point them.")
    if structural["cycles"]:
        notes.append("Delegation cycles found; the proposed hierarchy is acyclic (leaf agents have no collaborators).")

    return {
        "stage": "4_consolidate",
        "structure_before": structural,
        "proposed_hierarchy": {"root": "enterprise_router", "domains": domains, "direct_to_root": sorted(direct_to_root)},
        "depth_after": depth_after,
        "reliability": {
            "per_step_accuracy": step_accuracy,
            "before": reliability(step_accuracy, structural["max_depth_before"] + 1),
            "after": reliability(step_accuracy, depth_after + 1),
            "note": "p^n over delegation hops incl. the final specialist call",
        },
        "notes": notes,
        "judge_candidates": [
            {"agent": r["name"], "description": r["description"], "tools": r["tools"],
             "existing_domains": sorted({d["domain"] for d in domains})}
            for r in leaves if r["name"] in set(placed["judge_candidates"])
        ],
        "judge_applied": checked["applied"],
        "judge_rejected": checked["rejected"],
        "generated_supervisors": supervisor_specs,
    }
