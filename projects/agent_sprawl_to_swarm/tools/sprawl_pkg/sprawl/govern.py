"""Stage 3 - Govern: least-privilege tool audit, risk-calibrated autonomy, promotion gate."""

from __future__ import annotations

from typing import Any, Dict, List

from .common import (
    MAX_INSTRUCTION_CHARS,
    MAX_TOOLS_PER_AGENT,
    is_god_mode,
    load_records,
    tool_risk,
)

# "approve" alone is deliberately excluded: an agent that approves invoices is not itself gated.
APPROVAL_MARKERS = ("approval", "confirm", "human", "review", "permission", "ask the user before", "escalate")


def govern(agents_text: str) -> Dict[str, Any]:
    records = load_records(agents_text)
    findings: List[Dict[str, Any]] = []
    policies: Dict[str, Any] = {}

    for r in records:
        agent = r["name"]
        risk = {t: tool_risk(t) for t in r["tools"]}
        high = [t for t, v in risk.items() if v == "high"]
        text = (r["instructions"] + " " + " ".join(g.get("action", "") + g.get("condition", "") for g in r["guidelines"])).lower()
        has_gate = any(m in text for m in APPROVAL_MARKERS)

        def add(sev: str, code: str, msg: str) -> None:
            findings.append({"agent": agent, "severity": sev, "code": code, "message": msg})

        if len(r["tools"]) > MAX_TOOLS_PER_AGENT:
            add("high", "GOV-TOOL-SOUP", f"{len(r['tools'])} tools (> {MAX_TOOLS_PER_AGENT}); curate or split by role.")
        for t in r["tools"]:
            if is_god_mode(t):
                add("critical", "GOV-GOD-MODE-TOOL", f"Tool '{t}' is a god-mode primitive; replace with a scoped business capability.")
        if high and not has_gate:
            add("critical", "GOV-NO-APPROVAL-GATE",
                f"High-risk tools {high} with no approval/human-in-the-loop guidance in instructions or guidelines.")
        if len(r["instructions"]) > MAX_INSTRUCTION_CHARS:
            add("medium", "GOV-MEGA-PROMPT", f"Instructions are {len(r['instructions'])} chars; decompose or move logic to a workflow.")
        if r["kind"] == "native" and r["style"] in ("default", "") and r["collaborators"]:
            add("low", "GOV-STYLE", "Supervisor should use style 'react_core' for accurate delegation.")
        if r["kind"] == "native" and not r["metadata"].get("owner"):
            add("medium", "GOV-NO-OWNER", "No custom_agents_metadata.owner; add an accountable owner.")
        if r["kind"] == "external" and not r["control_plane_only"]:
            add("medium", "GOV-EXTERNAL-RUNNABLE", "External agent is directly runnable; register as control-plane-only until reviewed.")
        if r["kind"] == "native" and not r["metadata"].get("env"):
            add("low", "GOV-NO-ENV", "No custom_agents_metadata.env tag (dev/test/prod).")

        policies[agent] = {
            "least_privilege_tools": {
                "read_autonomous": [t for t, v in risk.items() if v == "read"],
                "write_notify": [t for t, v in risk.items() if v == "write"],
                "high_require_approval": high,
            },
            "suggested_action_budget": {"max_tool_calls_per_session": 5 if high else 10},
        }

    sev_rank = {"critical": 3, "high": 2, "medium": 1, "low": 0}
    blocking = [f for f in findings if sev_rank[f["severity"]] >= 2]
    agents_blocked = sorted({f["agent"] for f in blocking})
    return {
        "stage": "3_govern",
        "findings": sorted(findings, key=lambda f: (-sev_rank[f["severity"]], f["agent"])),
        "policies": policies,
        "promotion_gate": {
            "passed": not blocking,
            "blocked_agents": agents_blocked,
            "rule": "Block promotion on any critical/high finding.",
        },
    }
