#!/usr/bin/env python3
"""Collect live traces from watsonx Orchestrate and write them in the format `run_local.py --traces` expects.

Uses the ADK ``TracesController`` (the same code behind ``orchestrate observability traces``), so it runs
against whichever environment is active (``orchestrate env activate <env>``) and needs admin access.

    python collect_traces.py --last 24h --out sample_agents/live_traces.json
    python collect_traces.py --agent-name expense_agent --agent-name finance_invoice_agent --last 7d --max-traces 200
"""

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


def parse_window(text: str) -> timedelta:
    text = text.strip().lower()
    if not text or text[-1] not in _UNITS or not text[:-1].isdigit():
        raise argparse.ArgumentTypeError("use a window like 30m, 6h or 7d")
    return timedelta(**{_UNITS[text[-1]]: int(text[:-1])})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--last", type=parse_window, default=timedelta(hours=24), help="Look-back window, e.g. 30m, 6h, 7d (default 24h)")
    ap.add_argument("--agent-name", action="append", default=None, help="Only traces involving this agent (repeatable)")
    ap.add_argument("--max-traces", type=int, default=100, help="Cap on traces fetched (default 100)")
    ap.add_argument("--out", default="live_traces.json")
    args = ap.parse_args()
    window = args.last

    try:
        from ibm_watsonx_orchestrate.cli.commands.observability.traces.traces_controller import TracesController
        from ibm_watsonx_orchestrate.client.observability.traces import TraceFilters, TraceSort
    except ImportError:
        print("ibm-watsonx-orchestrate is not installed in this Python environment.", file=sys.stderr)
        return 1

    end = datetime.now(timezone.utc)
    start = end - window
    controller = TracesController()
    filters = TraceFilters(
        start_time=start.isoformat().replace("+00:00", "Z"),
        end_time=end.isoformat().replace("+00:00", "Z"),
        agent_names=args.agent_name,
    )
    found = controller.search_traces(filters=filters, sort=TraceSort(field="start_time", direction="desc"),
                                     page_size=min(args.max_traces, 1000))
    summaries = (found.traceSummaries or [])[: args.max_traces]
    print(f"Found {len(summaries)} trace(s); fetching observations...", file=sys.stderr)

    traces = []
    for s in summaries:
        resp = controller.fetch_trace_observations(s.traceId)
        traces.append({
            "trace_id": s.traceId,
            "observations": [o.model_dump() for o in (resp.observations or [])],
        })

    Path(args.out).write_text(json.dumps({"traces": traces}, indent=1, default=str))
    print(f"Wrote {len(traces)} trace(s) to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
