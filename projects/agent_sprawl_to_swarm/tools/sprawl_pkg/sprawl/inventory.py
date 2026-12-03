"""Stage 1 - Inventory: build a single catalog of every agent and flag hygiene gaps."""

from __future__ import annotations

from typing import Any, Dict, List

from .common import MIN_DESCRIPTION_CHARS, load_records


def build_inventory(agents_text: str) -> Dict[str, Any]:
    """Catalog agents from multi-document YAML/JSON (e.g. concatenated ``orchestrate agents export`` output)."""
    records = load_records(agents_text)
    seen: Dict[str, int] = {}
    entries: List[Dict[str, Any]] = []
    for r in records:
        seen[r["name"]] = seen.get(r["name"], 0) + 1

    referenced = {c for r in records for c in r["collaborators"]}
    names = {r["name"] for r in records}

    for r in records:
        issues: List[str] = []
        if len(r["description"]) < MIN_DESCRIPTION_CHARS:
            issues.append("missing_or_weak_description")
        if not r["instructions"] and r["kind"] == "native":
            issues.append("missing_instructions")
        if not r["metadata"].get("owner"):
            issues.append("no_owner")
        if r["kind"] == "external" and not r["control_plane_only"]:
            issues.append("external_agent_directly_runnable")
        if seen[r["name"]] > 1:
            issues.append("duplicate_name")
        missing = [c for c in r["collaborators"] if c not in names]
        if missing:
            issues.append("unresolved_collaborators:" + ",".join(missing))
        entries.append({
            "name": r["name"],
            "kind": r["kind"],
            "style": r["style"],
            "owner": r["metadata"].get("owner"),
            "team": r["metadata"].get("team"),
            "tool_count": len(r["tools"]),
            "collaborator_count": len(r["collaborators"]),
            "has_knowledge_base": bool(r["knowledge_base"]),
            "control_plane_only": r["control_plane_only"],
            "referenced_by_other_agent": r["name"] in referenced,
            "issues": issues,
        })

    orphans = [e["name"] for e in entries if not e["referenced_by_other_agent"] and e["collaborator_count"] == 0]
    return {
        "stage": "1_inventory",
        "total_agents": len(entries),
        "by_kind": {k: sum(1 for e in entries if e["kind"] == k) for k in sorted({e["kind"] for e in entries})},
        "unowned": [e["name"] for e in entries if "no_owner" in e["issues"]],
        "orphans": orphans,
        "agents": entries,
        "cli_hints": [
            "orchestrate agents list -v            # live catalog",
            "orchestrate agents discover -u <url>  # register external A2A agents (control-plane-only by default)",
        ],
    }
