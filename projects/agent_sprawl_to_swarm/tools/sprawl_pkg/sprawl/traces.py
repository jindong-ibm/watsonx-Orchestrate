"""Derive stage-5 swarm evidence from trace data (Orchestrate agentops-v3 observations).

Input is a JSON document produced by ``collect_traces.py`` (or hand-written for tests)::

    {"traces": [{"trace_id": "...", "observations": [Observation, ...]}, ...]}

where each Observation follows the ADK ``Observation`` model (id, traceId, type, name, startTime, endTime,
metadata, ...). Agent names are read from ``metadata.attributes["agent.name"]`` and, when present, the parent
agent from ``metadata.attributes["agent.parent"]`` / ``parent_agent``. Only agents present in the inventory are
counted, so unrelated spans cannot create evidence.

Output is a structured evidence list for ``plan_swarm``::

    {"agents": [a, b], "kind": "bounce", "traces": N, "bounce_traces": k, "bounce_rate": k/N, "symptom": "...", "source": "traces"}
    {"agents": [a, b], "kind": "misroute", "symptom": "...", "source": "traces"}

Whether a bounce is *enough* to justify a swarm (minimum traces, minimum rate, ...) is NOT decided here; that is
the ``swarm_decision`` table in tables.py. This module only measures. Raw metrics are returned too so a reviewer
can verify the claim.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

ROUTING_MIN_RATE = 0.25   # detection of a re-routing supervisor (no table input for it): share of its traces
ROUTING_MIN_TRACES = 3    # ... and at least this many re-routing traces


def _attrs(obs: Dict[str, Any]) -> Dict[str, Any]:
    meta = obs.get("metadata") or {}
    attrs = meta.get("attributes") if isinstance(meta, dict) else None
    return attrs if isinstance(attrs, dict) else {}


def _agent_of(obs: Dict[str, Any]) -> Optional[str]:
    a = _attrs(obs)
    return a.get("agent.name") or a.get("agent_name") or None


_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _ts(value: Optional[str]) -> Optional[datetime]:
    """Parse ISO 8601; naive values are treated as UTC so aware/naive never mix."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _sequence(observations: List[Dict[str, Any]], known: Set[str]) -> List[str]:
    """Agent visit order in a trace: observations sorted by start time, consecutive repeats collapsed."""
    obs = sorted(observations, key=lambda o: (_ts(o.get("startTime")) or _EPOCH, str(o.get("id"))))
    seq: List[str] = []
    for o in obs:
        name = _agent_of(o)
        if name in known and (not seq or seq[-1] != name):
            seq.append(name)
    return seq


def _ping_pongs(seq: List[str]) -> Set[Tuple[str, str]]:
    """Pairs with an A->B->A (or B->A->B) pattern in one trace."""
    out: Set[Tuple[str, str]] = set()
    for i in range(len(seq) - 2):
        if seq[i] == seq[i + 2] and seq[i] != seq[i + 1]:
            out.add(tuple(sorted((seq[i], seq[i + 1]))))  # type: ignore[arg-type]
    return out


def _duration_ms(observations: Iterable[Dict[str, Any]]) -> float:
    starts = [t for t in (_ts(o.get("startTime")) for o in observations) if t]
    ends = [t for t in (_ts(o.get("endTime")) for o in observations) if t]
    return (max(ends) - min(starts)).total_seconds() * 1000 if starts and ends else 0.0


def derive_evidence(traces_text: str, known_agents: Iterable[str]) -> Dict[str, Any]:
    """Return ``{"evidence": [...], "metrics": {...}, "notes": [...]}``."""
    known = set(known_agents)
    traces_text = (traces_text or "").strip()
    if not traces_text:
        return {"evidence": [], "metrics": {"traces": 0}, "notes": ["No trace data provided."]}
    data = json.loads(traces_text)
    traces = data.get("traces", data) if isinstance(data, dict) else data
    traces = [t for t in traces if isinstance(t, dict)]
    notes: List[str] = []
    if not traces:
        return {"evidence": [], "metrics": {"traces": 0}, "notes": ["No trace data provided."]}

    pair_bounce: Counter = Counter()
    pair_traces: Counter = Counter()
    pair_latency: Dict[Tuple[str, str], List[float]] = defaultdict(list)
    hops_total = 0
    all_latency: List[float] = []
    reroutes: Counter = Counter()   # supervisor -> traces where it was re-entered after a specialist
    sup_traces: Counter = Counter()

    for t in traces:
        obs = [o for o in (t.get("observations") or []) if isinstance(o, dict)]
        seq = _sequence(obs, known)
        hops_total += max(len(seq) - 1, 0)
        dur = _duration_ms(obs)
        all_latency.append(dur)
        pairs = {tuple(sorted(p)) for p in zip(seq, seq[1:]) if p[0] != p[1]}
        for p in pairs:
            pair_traces[p] += 1
            pair_latency[p].append(dur)
        for p in _ping_pongs(seq):
            pair_bounce[p] += 1
        for name in set(seq):
            sup_traces[name] += 1
            if seq.count(name) > 1 and any(x != name for x in seq[seq.index(name) + 1:]):
                reroutes[name] += 1

    n = len(traces)
    evidence: List[Dict[str, Any]] = []
    pair_metrics: List[Dict[str, Any]] = []
    for pair, bounces in pair_bounce.most_common():
        rate = bounces / n
        lat = pair_latency[pair]
        pair_metrics.append({"agents": list(pair), "bounce_traces": bounces, "bounce_rate": round(rate, 3),
                             "traces_with_pair": pair_traces[pair],
                             "avg_trace_ms": round(sum(lat) / len(lat), 1) if lat else 0.0})
        evidence.append({"agents": list(pair), "kind": "bounce", "traces": n, "bounce_traces": bounces,
                         "bounce_rate": round(rate, 3),
                         "symptom": f"peer handoff round trip: {rate:.0%} of {n} traces bounce between the two agents "
                                    f"({bounces} traces, avg {sum(lat) / len(lat):.0f} ms)",
                         "source": "traces"})

    for name, cnt in reroutes.items():
        rate = cnt / max(sup_traces[name], 1)
        if rate >= ROUTING_MIN_RATE and cnt >= ROUTING_MIN_TRACES:
            partners = sorted({b if a == name else a for (a, b) in pair_traces if name in (a, b)})
            if len(partners) >= 2:
                evidence.append({"agents": partners[:2], "kind": "misroute",
                                 "symptom": f"misrouted requests: '{name}' re-routes in {rate:.0%} of its traces",
                                 "source": "traces"})

    return {
        "evidence": evidence,
        "metrics": {"traces": n, "avg_hops": round(hops_total / n, 2),
                    "avg_trace_ms": round(sum(all_latency) / n, 1), "pairs": pair_metrics},
        "notes": notes,
    }
