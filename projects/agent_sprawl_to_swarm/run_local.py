#!/usr/bin/env python3
"""Run the sprawl-to-swarm pipeline locally (no Orchestrate tenant needed).

    # 1. heuristics only; also writes judge_packet.json when borderline cases exist
    python run_local.py sample_agents/sprawl_estate.yaml --out-dir generated

    # 2. let any LLM answer the judge packet, then re-run with its verdicts and real traces
    python run_local.py sample_agents/sprawl_estate.yaml \\
        --judgments sample_agents/sample_judgments.json --traces sample_agents/sample_traces.json

    # judge packet only
    python run_local.py sample_agents/sprawl_estate.yaml --emit-judge-packet
"""

import argparse
import json
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools" / "sprawl_pkg"))

from sprawl import build_packet, render_markdown, run_pipeline  # noqa: E402
from sprawl.tables import dump_policy  # noqa: E402


def _read(path: str) -> str:
    return Path(path).read_text() if path else ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("agents", nargs="?", help="Multi-document YAML or JSON list of agent specs")
    ap.add_argument("--evidence", help="JSON file with hand-written swarm evidence (list of {agents, symptom})")
    ap.add_argument("--traces", help="JSON file from collect_traces.py; swarm evidence is derived from it")
    ap.add_argument("--judgments", help="JSON file with LLM-judge verdicts (merge / cluster)")
    ap.add_argument("--policy", help="YAML/JSON file overriding decision tables (see --emit-policy)")
    ap.add_argument("--emit-policy", action="store_true", help="Print the default decision tables as YAML and exit")
    ap.add_argument("--emit-judge-packet", action="store_true", help="Print the judge packet as JSON and exit")
    ap.add_argument("--out-dir", help="Write report.md, result.json, supervisors.yaml, rationalized_agents.yaml (+ judge_packet.json)")
    ap.add_argument("--fail-on-gate", action="store_true", help="Exit 2 when the governance promotion gate fails (CI use)")
    args = ap.parse_args()

    if args.emit_policy:
        print(dump_policy())
        return 0

    if not args.agents:
        ap.error("the agents file is required (except with --emit-policy)")
    agents_text = _read(args.agents)
    if args.emit_judge_packet:
        print(json.dumps(build_packet(agents_text), indent=2))
        return 0

    try:
        result = run_pipeline(agents_text, _read(args.evidence), _read(args.judgments), _read(args.traces),
                              _read(args.policy))
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"Invalid input: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    report = render_markdown(result)
    print(report)

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.md").write_text(report)
        (out / "result.json").write_text(json.dumps(
            {k: v for k, v in result.items() if k not in ("rationalized_agents", "judge_packet")}, indent=2, default=str))
        (out / "supervisors.yaml").write_text(yaml.safe_dump_all(
            result["stages"]["4_consolidate"]["generated_supervisors"], sort_keys=False))
        (out / "rationalized_agents.yaml").write_text(yaml.safe_dump_all(result["rationalized_agents"], sort_keys=False))
        if result["judge_packet"] and result["judge_packet"]["needs_judging"]:
            (out / "judge_packet.json").write_text(json.dumps(result["judge_packet"], indent=2))
        print(f"\nWrote artifacts to {out}/", file=sys.stderr)

    if args.fail_on_gate and not result["summary"]["governance_gate_passed"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
