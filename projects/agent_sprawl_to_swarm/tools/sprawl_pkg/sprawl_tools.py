"""watsonx Orchestrate tool wrappers around the sprawl-to-swarm engine.

Import as a multi-file Python tool package (see import-all.sh):
    orchestrate tools import -k python -p tools/sprawl_pkg -f tools/sprawl_pkg/sprawl_tools.py \
        -r tools/sprawl_pkg/requirements.txt
"""

from typing import Any, Dict

import yaml
from ibm_watsonx_orchestrate.agent_builder.tools import tool, ToolPermission

from .sprawl.consolidate import consolidate
from .sprawl.govern import govern
from .sprawl.inventory import build_inventory
from .sprawl.judge import build_packet, parse_judgments
from .sprawl.pipeline import render_markdown, run_pipeline
from .sprawl.rationalize import rationalize
from .sprawl.swarm import plan_swarm
from .sprawl.traces import derive_evidence
from .sprawl.common import load_records


def _safe(fn, *args) -> Dict[str, Any]:
    try:
        return fn(*args)
    except Exception as exc:  # return a structured, generic error instead of a stack trace
        return {"error": f"Could not analyze input: {type(exc).__name__}. Check that agents_yaml is multi-document YAML or a JSON list and that any evidence, judgments or traces argument is valid JSON."}


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_inventory(agents_yaml: str) -> Dict[str, Any]:
    """Stage 1 - Inventory. Catalog every agent (kind, owner, tools, collaborators) and flag hygiene gaps
    such as missing owners, weak descriptions, duplicate names and directly runnable external agents.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.

    Returns:
        Dict[str, Any]: Inventory summary with per-agent issues, unowned agents and orphans.
    """
    return _safe(build_inventory, agents_yaml)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_rationalize(agents_yaml: str, judgments_json: str = "") -> Dict[str, Any]:
    """Stage 2 - Rationalize. Find near-duplicate agents to merge and agent-washed agents that should be
    plain tools or workflow steps (ADK three-question test). Borderline pairs are returned for judging.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.
        judgments_json (str): Optional judge verdicts, e.g. {"merge": [{"agents": ["a", "b"], "verdict": "duplicate", "reason": "..."}]}.

    Returns:
        Dict[str, Any]: Merge candidates, borderline pairs, agent-washing findings and the estimated agent count after cleanup.
    """
    return _safe(lambda a, j: rationalize(a, parse_judgments(j)), agents_yaml, judgments_json)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_govern(agents_yaml: str) -> Dict[str, Any]:
    """Stage 3 - Govern. Audit least-privilege tool access, god-mode tools, missing approval gates, mega-prompts,
    ownership and external-agent exposure, then compute a promotion gate (pass/fail).

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.

    Returns:
        Dict[str, Any]: Findings by severity, per-agent autonomy policy suggestions and the promotion gate result.
    """
    return _safe(govern, agents_yaml)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_consolidate(agents_yaml: str, judgments_json: str = "") -> Dict[str, Any]:
    """Stage 4 - Consolidate. Detect delegation cycles and deep chains, cluster leaf agents into domains, and
    generate domain supervisor plus root router agent YAML specs with the p^n reliability gain.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.
        judgments_json (str): Optional judge verdicts, e.g. {"cluster": [{"agent": "x", "domain": "finance", "reason": "..."}]}.

    Returns:
        Dict[str, Any]: Proposed hierarchy, agents awaiting a domain judgment, reliability and generated supervisor specs.
    """
    return _safe(lambda a, j: consolidate(a, judgments=parse_judgments(j)), agents_yaml, judgments_json)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_plan_swarm(agents_yaml: str, evidence_json: str = "") -> Dict[str, Any]:
    """Stage 5 - Selective swarm. Decide pilot, defer or blocked for agent pairs that may need peer handoff,
    based on runtime evidence. Swarm is only approved for a diagnosed failure a supervisor cannot fix.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.
        evidence_json (str): Optional JSON list of structured evidence, e.g. [{"agents": ["a", "b"], "kind": "bounce", "traces": 20, "bounce_traces": 8, "bounce_rate": 0.4}] or [{"agents": ["a", "b"], "kind": "misroute"}]. Free-text-only evidence is never approved for a pilot.

    Returns:
        Dict[str, Any]: Per-pair decision, rationale and swarm prerequisites.
    """
    return _safe(plan_swarm, agents_yaml, evidence_json)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_run_pipeline(agents_yaml: str, evidence_json: str = "", judgments_json: str = "",
                        traces_json: str = "") -> Dict[str, Any]:
    """Run all five stages (inventory, rationalize, govern, consolidate, selective swarm) and return a markdown
    report plus the generated supervisor agent YAML. Stages 3-5 run on the rationalized estate. When judge
    work is pending, judge_packet lists the borderline cases for sprawl_judge_packet-style review.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.
        evidence_json (str): Optional JSON swarm evidence list (see sprawl_plan_swarm).
        judgments_json (str): Optional judge verdicts JSON (see sprawl_judge_packet for the schema).
        traces_json (str): Optional trace data JSON ({"traces": [{"trace_id": ..., "observations": [...]}]}); swarm evidence is derived from it.

    Returns:
        Dict[str, Any]: summary metrics, report_markdown, generated_supervisors_yaml and judge_packet (or null).
    """
    try:
        result = run_pipeline(agents_yaml, evidence_json, judgments_json, traces_json)
    except Exception as exc:
        return {"error": f"Could not analyze input: {type(exc).__name__}. Check that agents_yaml is multi-document YAML or a JSON list and that any evidence, judgments or traces argument is valid JSON."}
    return {
        "summary": result["summary"],
        "report_markdown": render_markdown(result),
        "generated_supervisors_yaml": yaml.safe_dump_all(
            result["stages"]["4_consolidate"]["generated_supervisors"], sort_keys=False),
        "judge_packet": result["judge_packet"] if result["judge_packet"] and result["judge_packet"]["needs_judging"] else None,
    }


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_judge_packet(agents_yaml: str) -> Dict[str, Any]:
    """Return the cases the heuristics could not settle: borderline duplicate pairs and agents with no declared
    domain. Read the packet, decide each case yourself using its instructions, then pass your verdicts as
    judgments_json to sprawl_run_pipeline, sprawl_rationalize or sprawl_consolidate.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.

    Returns:
        Dict[str, Any]: instructions, response_schema, merge_pairs, cluster_candidates and needs_judging.
    """
    return _safe(build_packet, agents_yaml)


@tool(permission=ToolPermission.READ_ONLY)
def sprawl_trace_evidence(agents_yaml: str, traces_json: str) -> Dict[str, Any]:
    """Derive swarm evidence from trace data: finds agent pairs that ping-pong (A to B to A) across many traces and
    reports bounce rates and latency. The returned evidence list can be passed to sprawl_plan_swarm.

    Args:
        agents_yaml (str): Agent specs as multi-document YAML (separated by ---) or a JSON list.
        traces_json (str): Trace data JSON, {"traces": [{"trace_id": "...", "observations": [...]}]}, from collect_traces.py.

    Returns:
        Dict[str, Any]: evidence (list), metrics (trace count, hops, per-pair bounce rate) and notes.
    """
    return _safe(lambda a, t: derive_evidence(t, [r["name"] for r in load_records(a)]), agents_yaml, traces_json)
