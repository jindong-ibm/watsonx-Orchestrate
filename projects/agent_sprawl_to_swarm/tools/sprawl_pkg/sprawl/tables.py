"""Decision tables (data) used by stage 2 (merge) and stage 5 (swarm), plus the ``--policy`` override loader.

Tables are evaluated first-match-wins by ``decisions.evaluate``. Thresholds live here, in one reviewable place,
instead of being scattered through the stage code. Override any table by passing a policy file (YAML or JSON)
whose top-level keys are table names; ``run_local.py --emit-policy`` prints the defaults as a starting point.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Optional

import yaml

from .decisions import validate_table

TABLES: Dict[str, Dict[str, Any]] = {
    # Stage 2: how similar are two agents? First match wins.
    "similarity_band": {
        "inputs": ["desc_similarity", "tool_overlap", "combined"],
        "rules": [
            {"when": {"desc_similarity": ">= 0.5"}, "decision": "duplicate",
             "reason": "descriptions are near-identical"},
            {"when": {"desc_similarity": ">= 0.35", "tool_overlap": ">= 0.5"}, "decision": "duplicate",
             "reason": "similar descriptions and heavily shared tools"},
            {"when": {"desc_similarity": ">= 0.15", "combined": ">= 0.35"}, "decision": "borderline",
             "reason": "some description overlap; needs a judge"},
            {"when": {"tool_overlap": ">= 0.5", "combined": ">= 0.35"}, "decision": "borderline",
             "reason": "shared tools but different descriptions; needs a judge"},
        ],
        "default": {"decision": "distinct", "reason": "unrelated"},
    },
    # Stage 2: may this pair be merged? Applies to heuristic AND judge verdicts (band = the verdict being applied).
    "merge_decision": {
        "inputs": ["band", "pair_kind", "domain_relation"],
        "rules": [
            {"when": {"band": "distinct"}, "decision": "distinct", "reason": "not duplicates"},
            {"when": {"band": "borderline"}, "decision": "borderline", "reason": "undecided; surfaced for a judge"},
            {"when": {"band": "duplicate", "pair_kind": "external"}, "decision": "rejected",
             "reason": "guard: external agents are never auto-merged"},
            {"when": {"band": "duplicate", "pair_kind": "mixed"}, "decision": "rejected",
             "reason": "guard: agents of different kinds are never auto-merged"},
            {"when": {"band": "duplicate", "domain_relation": "cross"}, "decision": "rejected",
             "reason": "guard: cross-domain merge needs human review"},
            {"when": {"band": "duplicate"}, "decision": "duplicate", "reason": "merge"},
        ],
        "default": {"decision": "distinct", "reason": "unknown band; do not merge"},
    },
    # Stage 5: pilot a peer handoff for a pair? Unknown or weak evidence never reaches 'pilot'.
    "swarm_decision": {
        "inputs": ["evidence_kind", "traces", "bounce_traces", "bounce_rate", "governance_failed", "depth_after"],
        "rules": [
            {"when": {"evidence_kind": "none"}, "decision": "defer",
             "reason": "structural peer calls only; no runtime evidence that a supervisor cannot handle it"},
            {"when": {"evidence_kind": "misroute"}, "decision": "defer",
             "reason": "misrouting is fixable with clearer descriptions / supervisor routing; do not add a swarm"},
            {"when": {"evidence_kind": "unstructured"}, "decision": "defer",
             "reason": "evidence is not structured (needs kind=bounce with traces, bounce_traces, bounce_rate)"},
            {"when": {"evidence_kind": "bounce", "traces": "< 5"}, "decision": "defer",
             "reason": "not enough traces to claim a pattern (need >= 5)"},
            {"when": {"evidence_kind": "bounce", "bounce_traces": "< 3"}, "decision": "defer",
             "reason": "too few ping-pong traces (need >= 3)"},
            {"when": {"evidence_kind": "bounce", "bounce_rate": "< 0.2"}, "decision": "defer",
             "reason": "bounce rate below 20%"},
            {"when": {"evidence_kind": "bounce", "governance_failed": True}, "decision": "blocked",
             "reason": "governance gate failed for an agent in the pair"},
            {"when": {"evidence_kind": "bounce", "depth_after": "> 2"}, "decision": "blocked",
             "reason": "hierarchy deeper than 2"},
            # The pilot rule restates every threshold positively so missing/malformed facts can never reach it.
            {"when": {"evidence_kind": "bounce", "traces": ">= 5", "bounce_traces": ">= 3", "bounce_rate": ">= 0.2",
                      "governance_failed": False, "depth_after": "<= 2"},
             "decision": "pilot",
             "reason": "diagnosed ping-pong that the supervisor model does not fix; pilot handoff on this pair only"},
        ],
        "default": {"decision": "defer", "reason": "unrecognised evidence; defaulting to no swarm"},
    },
}


def default_tables() -> Dict[str, Dict[str, Any]]:
    return copy.deepcopy(TABLES)


def load_policy(text: Optional[str] = "") -> Dict[str, Dict[str, Any]]:
    """Return the default tables with any tables in ``text`` (YAML/JSON) replaced. Raises ValueError if invalid."""
    tables = default_tables()
    text = (text or "").strip()
    if not text:
        return tables
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"policy is not valid YAML/JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ValueError("policy must be a mapping of table name -> table")
    for name, table in data.items():
        if name not in TABLES:
            raise ValueError(f"unknown table '{name}'; known tables: {', '.join(sorted(TABLES))}")
        validate_table(name, table, TABLES[name]["inputs"])
        tables[name] = table
    return tables


def dump_policy() -> str:
    return yaml.safe_dump(TABLES, sort_keys=False, width=120)


# Fail at import time if the shipped defaults are malformed.
for _name, _table in TABLES.items():
    validate_table(_name, _table, _table["inputs"])
