"""LLM-judge support: emit the ambiguous cases, then validate and apply verdicts.

The heuristics in stages 2 and 4 are token-based and cannot settle every case. Instead of hard-coding a model
call, the engine produces a *judge packet* (borderline merge pairs and agents with no declared domain). Any LLM
(in Orchestrate, the agent's own model) reads the packet and returns a *judgments* JSON document, which is passed
back into the pipeline. Verdicts are validated and guarded in ``rationalize`` and ``consolidate``; a judge can
never merge external agents or agents from different declared domains.

Judgments schema::

    {"merge":   [{"agents": ["a", "b"], "verdict": "duplicate|distinct", "survivor": "a", "reason": "..."}],
     "cluster": [{"agent": "x", "domain": "finance", "reason": "..."}]}
"""

from __future__ import annotations

import json
from typing import Any, Dict

import yaml

from .consolidate import consolidate
from .rationalize import apply_rationalization, rationalize

JUDGE_INSTRUCTIONS = (
    "You are reviewing a watsonx Orchestrate agent estate. For each item in merge_pairs decide whether the two "
    "agents do the SAME job for the SAME users (verdict 'duplicate') or distinct jobs ('distinct'). Be conservative: "
    "overlapping vocabulary is not enough; merge only when a single agent could serve both without a larger prompt "
    "or tool set that hurts routing. For each item in cluster_candidates, pick the best-fitting domain from "
    "existing_domains, or propose a short snake_case domain name; omit the agent if unsure. Give a one-sentence "
    "reason for every verdict. Return ONLY the JSON in response_schema. Do not invent agent names."
)

RESPONSE_SCHEMA = {
    "merge": [{"agents": ["<name>", "<name>"], "verdict": "duplicate|distinct", "survivor": "<optional name>", "reason": "<why>"}],
    "cluster": [{"agent": "<name>", "domain": "<snake_case>", "reason": "<why>"}],
}


def parse_judgments(text: str) -> Dict[str, Any]:
    """Parse a judgments document. Empty input means no judgments. Raises ValueError on a bad shape."""
    text = (text or "").strip()
    if not text:
        return {"merge": [], "cluster": []}
    if text.startswith("```"):  # tolerate a fenced block from an LLM
        text = text.strip("`")
        text = text[text.index("{"):] if "{" in text else text
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("judgments must be a JSON object with 'merge' and/or 'cluster' lists")
    out: Dict[str, Any] = {}
    for key in ("merge", "cluster"):
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            raise ValueError(f"'{key}' must be a list of objects")
        out[key] = items
    return out


def build_packet(agents_text: str) -> Dict[str, Any]:
    """Cases the heuristics could not settle, computed on the estate after heuristic rationalization."""
    rat = rationalize(agents_text)
    survivors = apply_rationalization(agents_text, rat)
    con = consolidate(yaml.safe_dump_all(survivors, sort_keys=False))
    merge_pairs = [{"agents": p["agents"], "description_similarity": p["description_similarity"],
                    "tool_overlap": p["tool_overlap"], "details": p["details"]} for p in rat["borderline_pairs"]]
    return {
        "instructions": JUDGE_INSTRUCTIONS,
        "response_schema": RESPONSE_SCHEMA,
        "merge_pairs": merge_pairs,
        "cluster_candidates": con["judge_candidates"],
        "needs_judging": bool(merge_pairs or con["judge_candidates"]),
    }
