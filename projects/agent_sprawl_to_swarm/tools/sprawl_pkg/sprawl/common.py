"""Shared helpers: spec loading, normalisation, graph maths, tool risk classification."""

from __future__ import annotations

import copy
import json
import re
from typing import Any, Dict, Iterable, List, Set

import yaml

# ---------------------------------------------------------------------------
# Tunable thresholds (mirrors the ADK "agent design" guidance)
# ---------------------------------------------------------------------------
MAX_TOOLS_PER_AGENT = 10          # "tool soup" threshold
MAX_COLLABORATORS = 10            # platform default collaborator limit
MAX_INSTRUCTION_CHARS = 1500      # "monolithic mega-prompt" heuristic
MIN_DESCRIPTION_CHARS = 30        # supervisors route on description
DEFAULT_STEP_ACCURACY = 0.90      # per-hop accuracy used for p^n reliability maths

STOPWORDS = {
    "a", "an", "and", "the", "to", "for", "of", "with", "in", "on", "or", "is", "are", "be",
    "that", "this", "their", "its", "it", "by", "from", "as", "at", "all", "any",
    "agent", "assistant", "user", "users", "handle", "handles", "help", "helps", "check",
    "submit", "manage", "manages", "answer", "answers", "use", "using", "request", "requests",
}
PHRASE_SYNONYMS = [("paid time off", "leave"), ("time off", "leave")]
TOKEN_SYNONYMS = {"pto": "leave", "vacation": "leave", "holiday": "leave", "timeoff": "leave"}

TOOL_VERBS = {
    "get", "list", "search", "check", "find", "read", "fetch", "classify", "match", "extract",
    "create", "update", "submit", "set", "assign", "approve", "reset", "add", "write", "edit",
    "change", "cancel", "send", "issue", "post", "request", "modify", "upload", "delete",
    "remove", "drop", "terminate", "purge", "wipe", "kill", "restart", "run", "export",
    "close", "unlock", "execute",
}
WRITE_VERBS = {
    "create", "update", "submit", "set", "assign", "approve", "reset", "add", "write", "edit",
    "change", "cancel", "send", "issue", "post", "request", "modify", "upload", "close", "unlock",
}
HIGH_RISK_TOKENS = {
    "delete", "remove", "drop", "terminate", "purge", "wipe", "kill", "shutdown", "restart",
    "payment", "pay", "refund", "transfer", "wire", "shell", "sql", "command", "exec",
    "execute", "admin", "root", "arbitrary",
}
GOD_MODE_TOKENS = {"shell", "sql", "command", "exec", "execute", "admin", "root", "arbitrary"}


# ---------------------------------------------------------------------------
# Loading / normalising
# ---------------------------------------------------------------------------
def load_specs(text: str) -> List[Dict[str, Any]]:
    """Parse multi-document YAML (or a JSON list/object) into a list of agent specs."""
    text = text.strip()
    if not text:
        return []
    if text[0] in "[{":
        data = json.loads(text)
        docs: Iterable[Any] = data if isinstance(data, list) else [data]
    else:
        docs = yaml.safe_load_all(text)
    return [d for d in docs if isinstance(d, dict)]


def _as_list(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v.get("name") if isinstance(v, dict) else v) for v in value]


def normalize(spec: Dict[str, Any], source: str = "inline") -> Dict[str, Any]:
    """Return a flat agent record. The original spec is kept under ``raw``."""
    meta = spec.get("custom_agents_metadata") or {}
    guidelines = spec.get("guidelines") or []
    config = spec.get("config") or {}
    return {
        "name": str(spec.get("name", "unnamed")),
        "kind": str(spec.get("kind", "native")),
        "description": str(spec.get("description") or "").strip(),
        "instructions": str(spec.get("instructions") or "").strip(),
        "style": str(spec.get("style") or "default"),
        "llm": str(spec.get("llm") or ""),
        "tools": _as_list(spec.get("tools")),
        "collaborators": _as_list(spec.get("collaborators")),
        "knowledge_base": _as_list(spec.get("knowledge_base")),
        "guidelines": [g for g in guidelines if isinstance(g, dict)],
        "control_plane_only": bool(config.get("control_plane_only", spec.get("control_plane_only", False))),
        "app_id": spec.get("app_id") or spec.get("auth_config") or None,
        "api": spec.get("api_url") or spec.get("api"),
        "metadata": meta if isinstance(meta, dict) else {},
        "source": source,
        "raw": copy.deepcopy(spec),
    }


def load_records(text: str, source: str = "inline") -> List[Dict[str, Any]]:
    return [normalize(s, source) for s in load_specs(text)]


# ---------------------------------------------------------------------------
# Text / tool helpers
# ---------------------------------------------------------------------------
def tokens(text: str) -> Set[str]:
    text = text.lower()
    for phrase, repl in PHRASE_SYNONYMS:
        text = text.replace(phrase, repl)
    out: Set[str] = set()
    for tok in re.findall(r"[a-z0-9]+", text):
        tok = TOKEN_SYNONYMS.get(tok, tok)
        if tok in STOPWORDS or len(tok) < 2:
            continue
        if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
            tok = tok[:-1]
        out.add(tok)
    return out


def tool_objects(tool: str) -> Set[str]:
    """Object tokens of a snake_case tool name, e.g. get_leave_balance -> {leave, balance}."""
    parts = [TOKEN_SYNONYMS.get(p, p) for p in tool.lower().split("_") if p]
    if parts and parts[0] in TOOL_VERBS:
        parts = parts[1:]
    return {p for p in parts if p not in STOPWORDS}


def tool_risk(tool: str) -> str:
    """Classify a tool as read | write | high (destructive, financial or god-mode)."""
    parts = tool.lower().split("_")
    if any(p in HIGH_RISK_TOKENS for p in parts):
        return "high"
    if parts and parts[0] in WRITE_VERBS:
        return "write"
    return "read"


def is_god_mode(tool: str) -> bool:
    return any(p in GOD_MODE_TOKENS for p in tool.lower().split("_"))


def jaccard(a: Set[str], b: Set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def overlap(a: Set[str], b: Set[str]) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


# ---------------------------------------------------------------------------
# Graph helpers (agent -> collaborators)
# ---------------------------------------------------------------------------
def build_graph(records: List[Dict[str, Any]]) -> Dict[str, Set[str]]:
    return {r["name"]: set(r["collaborators"]) for r in records}


def longest_path(graph: Dict[str, Set[str]]) -> int:
    """Longest delegation chain in edges, ignoring revisits (cycle-safe). Graphs here are small."""
    best = 0

    def dfs(node: str, path: List[str]) -> None:
        nonlocal best
        best = max(best, len(path) - 1)
        for child in sorted(graph.get(node, ())):
            if child in graph and child not in path:
                dfs(child, path + [child])

    for n in graph:
        dfs(n, [n])
    return best


def cyclic_nodes(graph: Dict[str, Set[str]]) -> Set[str]:
    """Nodes that can reach themselves."""
    result: Set[str] = set()
    for start in graph:
        seen: Set[str] = set()
        stack = [c for c in graph[start] if c in graph]
        while stack:
            cur = stack.pop()
            if cur == start:
                result.add(start)
                break
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(c for c in graph.get(cur, ()) if c in graph)
    return result


def bidirectional_pairs(graph: Dict[str, Set[str]]) -> List[tuple]:
    pairs = set()
    for a, callees in graph.items():
        for b in callees:
            if b in graph and a in graph[b] and a != b:
                pairs.add(tuple(sorted((a, b))))
    return sorted(pairs)


def reliability(per_step: float, hops: int) -> float:
    """Compound end-to-end accuracy of ``hops`` sequential delegations: p ** n."""
    return round(per_step ** max(hops, 0), 3)


def normalize_domain(value: Any) -> str:
    """Canonical domain label: lowercase snake_case, ``''`` when empty."""
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().lower()).strip("_")


def declared_domain(record: Dict[str, Any]) -> str:
    """Declared domain: ``metadata.domain`` > ``metadata.team`` > owner team (``hr-team`` -> ``hr``)."""
    meta = record["metadata"]
    dom = meta.get("domain") or meta.get("team")
    if not dom and meta.get("owner"):
        owner = str(meta["owner"]).lower()
        dom = owner[:-5] if owner.endswith("-team") else ""
    return normalize_domain(dom)
