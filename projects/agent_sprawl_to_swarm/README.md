# Agent sprawl to governed multi-agent (POC)

A proof of concept that automates the five-stage path from **agent sprawl** to a **governed multi-agent system**, with a swarm (peer handoff) only where evidence justifies it.

It takes your agent specs (multi-document YAML or a JSON list, for example concatenated `orchestrate agents export` output) and returns a findings report, a promotion gate result, a rationalized agent set and ready-to-import supervisor agent YAML. It does not change any agent. It only analyzes and generates specs.

The engine is deterministic Python (PyYAML only). That makes the results repeatable and usable as a CI gate. Two optional inputs add judgment and evidence without making the engine non-deterministic:

- **LLM judge.** The engine emits a *judge packet* of cases the heuristics cannot settle. Any LLM (in Orchestrate, the agent's own model) answers it, and the verdicts go back in as `judgments`. The engine validates and guards every verdict.
- **Trace evidence.** Swarm evidence is derived from real handoff traces instead of being typed in by hand.

## Architecture

```mermaid
graph TB
    U[Platform engineer] -->|pastes agent specs| A[sprawl_to_swarm_agent<br/>react_core]
    A --> T0[sprawl_run_pipeline]
    A --> T1[sprawl_inventory]
    A --> T2[sprawl_rationalize]
    A --> T3[sprawl_govern]
    A --> T4[sprawl_consolidate]
    A --> T5[sprawl_plan_swarm]
    A --> T6[sprawl_judge_packet]
    A --> T7[sprawl_trace_evidence]
    T0 & T1 & T2 & T3 & T4 & T5 & T6 & T7 --> E[sprawl engine<br/>tools/sprawl_pkg/sprawl/]
    CLI[run_local.py<br/>CI / local] --> E
    COL[collect_traces.py<br/>ADK TracesController] -->|traces JSON| CLI
    A -.->|acts as judge| E

    style A fill:#0f62fe,color:#fff
    style E fill:#24a148,color:#fff
    style CLI fill:#8a3ffc,color:#fff
    style T0 fill:#393939,color:#fff
```

## Workflow

```mermaid
flowchart TD
    S[Agent specs YAML] --> I[1 Inventory<br/>catalog, owners, orphans,<br/>runnable external agents]
    I --> R[2 Rationalize<br/>merge duplicates,<br/>agent-washing to tool/workflow]
    J[LLM judge verdicts<br/>borderline merges, domains] -.-> R
    J -.-> C
    R --> RS[(Rationalized estate)]
    RS --> G[3 Govern<br/>least privilege, god-mode tools,<br/>approval gates, promotion gate]
    RS --> C[4 Consolidate<br/>cycles, depth, domain clustering,<br/>generate supervisors + root router]
    G -->|blocked agents| W
    C -->|depth_after| W
    TR[Trace data] -->|bounce rate, latency| EV[Swarm evidence]
    EV --> W[5 Selective swarm<br/>pilot / defer / blocked]
    G --> OUT[Report + gate + YAML]
    C --> OUT
    W --> OUT

    style I fill:#0f62fe,color:#fff
    style R fill:#0f62fe,color:#fff
    style G fill:#da1e28,color:#fff
    style C fill:#24a148,color:#fff
    style W fill:#8a3ffc,color:#fff
    style J fill:#f1c21b,color:#161616
```

## What each stage automates

| # | Stage | Automated checks | Output |
|---|---|---|---|
| 1 | Inventory | kind, owner, tool/collaborator counts, weak description, duplicate names, unresolved collaborators, external agents that are directly runnable, orphans | Catalog + issues |
| 2 | Rationalize | Description/tool similarity for merge candidates, with merge chains (a-b, b-c) collapsed to one survivor; ADK agent-washing test; **borderline pairs go to the judge** | Merge groups, convert-to-tool list, borderline pairs, agent count after |
| 3 | Govern | God-mode tools, high-risk tools without an approval gate, tool soup (>10), mega-prompt, missing owner/env, supervisor style | Findings, per-agent autonomy tiers, **promotion gate** |
| 4 | Consolidate | Cycles, bidirectional calls, depth, 10-collaborator limit; places leaves by declared `domain`/`team`/owner, then **judge assignment**, then similarity. Each placement is tagged with its basis | Hierarchy, p^n reliability before/after, supervisor + `enterprise_router` YAML |
| 5 | Selective swarm | Pair needs **structured** evidence of a failure a supervisor cannot fix (hand-written **or derived from traces**); blocked if an agent failed governance or hierarchy is deeper than 2. Decided by a [decision table](#decision-tables) | `pilot` / `defer` / `blocked`, the rule that fired, and prerequisites |

Stages 3 to 5 run on the **rationalized** estate, so merged and converted agents are not governed or clustered.

## LLM judge

Token similarity is a cheap first filter. It cannot tell "benefits" from "benefits enrollment", and it cannot place an agent that has no owner or domain. Those cases become a judge packet.

```bash
python run_local.py sample_agents/sprawl_estate.yaml --emit-judge-packet   # 1. what needs judging
# 2. any LLM answers the packet (in Orchestrate, sprawl_to_swarm_agent does this itself)
python run_local.py sample_agents/sprawl_estate.yaml --judgments sample_agents/sample_judgments.json
```

Verdict schema:

```json
{"merge":   [{"agents": ["a", "b"], "verdict": "duplicate|distinct", "survivor": "a", "reason": "..."}],
 "cluster": [{"agent": "x", "domain": "finance", "reason": "..."}]}
```

The judge advises. The engine decides. Every verdict is validated, and these guards cannot be overridden. The first two apply to **heuristic merges as well as judge verdicts**, because both go through the same `merge_decision` table:

| Guard | Effect |
|---|---|
| External agents are never auto-merged (nor agents of different kinds) | `duplicate` rejected |
| Cross-domain merge (declared domains differ) | Rejected for human review |
| Unknown agent or a pair that is already being converted | Rejected |
| Declared `domain`/`team`/owner | A judge cannot move an agent out of it |
| Malformed verdict | Rejected with a reason in the report |

A judge can also **veto** a heuristic merge with `distinct`. Every judge decision is labeled `[judge]` in the report next to heuristic ones, so a reviewer can see who decided what.

## Trace-derived swarm evidence

`collect_traces.py` pulls traces through the ADK `TracesController`, the code behind `orchestrate observability traces`. `run_local.py --traces` then finds agent pairs that ping-pong (A, B, A) across many traces.

```bash
orchestrate env activate <env>                       # needs admin access to traces
python collect_traces.py --last 7d --out live_traces.json
python run_local.py estate.yaml --traces live_traces.json
```

`traces.py` only **measures**. It emits structured evidence (`kind`, `traces`, `bounce_traces`, `bounce_rate`) for every pair that ping-pongs, and the `swarm_decision` table decides whether that is enough (at least 5 traces, at least 3 ping-pong traces, rate of at least 20%). Agent names come from `metadata.attributes["agent.name"]`, and only agents in the inventory count.

Trace evidence is merged with any hand-written `--evidence`, and hand-written evidence wins on the same pair. Evidence must be structured:

```json
{"agents": ["a", "b"], "kind": "bounce",   "traces": 40, "bounce_traces": 14, "bounce_rate": 0.35}
{"agents": ["a", "b"], "kind": "misroute"}
```

Free-text-only evidence (`"symptom": "agents bounce a lot"`) is kept as a note but **never approves a pilot**. When one pair has both kinds, `misroute` wins, so a swarm is not piloted while routing is still a suspect.

## Decision tables

The pilot/defer/blocked call and the merge guards are **decision tables** in [`tables.py`](tools/sprawl_pkg/sprawl/tables.py), evaluated first-match-wins by [`decisions.py`](tools/sprawl_pkg/sprawl/decisions.py). This mirrors the semantics of the ADK [Decisions node](https://developer.watson-orchestrate.ibm.com/tools/flows/decisions_node) (Public Preview): top to bottom, first match wins, a default action, and operators such as `>=`, `contains` and ranges like `(1:5]`. It is plain synchronous Python, so the stage code and tests do not need an async flow runtime. The same data could later be generated into a Decisions-node flow.

| Table | Decides | Inputs |
|---|---|---|
| `similarity_band` | duplicate / borderline / distinct | description similarity, tool overlap, combined |
| `merge_decision` | may this pair be merged? (guards) | band, pair kind, domain relation |
| `swarm_decision` | pilot / defer / blocked | evidence kind, traces, bounce traces, bounce rate, governance failed, depth after |

`swarm_decision`, first match wins:

| # | Condition | Decision |
|---|---|---|
| 1 | no evidence | defer |
| 2 | `misroute` | defer (fix the supervisor) |
| 3 | not structured | defer |
| 4 | `bounce`, traces < 5 | defer |
| 5 | `bounce`, bounce traces < 3 | defer |
| 6 | `bounce`, rate < 0.2 | defer |
| 7 | `bounce`, governance failed | blocked |
| 8 | `bounce`, depth after > 2 | blocked |
| 9 | `bounce`, every threshold met, governance passed, depth <= 2 | **pilot** |
| default | anything else | defer |

Unknown evidence falls to `defer`, never `pilot`. The report prints the rule number next to each decision.

Thresholds are tunable without touching code:

```bash
python run_local.py --emit-policy > policy.yaml        # defaults; edit any table
python run_local.py estate.yaml --policy policy.yaml   # bad tables fail with exit 1 and a precise message
```

A policy file may replace any of the three tables; each must keep the same `inputs`.

## Run locally (no tenant needed)

```bash
cd agent_sprawl_to_swarm
../venv/bin/python run_local.py sample_agents/sprawl_estate.yaml \
    --judgments sample_agents/sample_judgments.json --traces sample_agents/sample_traces.json --out-dir generated
# --fail-on-gate exits 2 when the governance gate fails (CI); exit 1 means invalid input
../venv/bin/python -m unittest discover -s tests -v
```

Outputs in `generated/`: `report.md`, `result.json`, `supervisors.yaml`, `rationalized_agents.yaml`, plus `judge_packet.json` when judging is pending.

### Sample result (15 agents with deliberate defects)

| Stage | Heuristics only | With judge + traces |
|---|---|---|
| 1 | 15 agents, 3 unowned, `salesforce_agent` directly runnable | same |
| 2 | Merge `pto_helper_agent` into `hr_leave_agent`; convert `password_reset_agent` and `faq_agent`; 15 to 12 | Also merges `benefits_enrollment_agent` into `benefits_agent` **[judge]**; 15 to 11. Judge's cross-domain merge (`payroll_agent` with `finance_invoice_agent`) and external merge (`salesforce_agent`) are **rejected by guards** |
| 3 | `it_ops_agent` blocked (shell tool and no approval gate); gate FAIL | same |
| 4 | `hr_supervisor`, `it_supervisor`, `finance_supervisor`; `travel_booking_agent` and `salesforce_agent` unplaced | `travel_booking_agent` placed under `finance_supervisor` **[judge]**; a verdict for the non-existent `ghost_agent` is rejected |
| 5 | Pilot only because of hand-written evidence | `expense_agent` and `finance_invoice_agent`: **pilot**, derived from 8 of 20 traces (40%) that ping-pong |

## Deploy to watsonx Orchestrate

```bash
orchestrate env activate <env>
./import-all.sh
orchestrate chat start    # select sprawl_to_swarm_agent and paste agent specs
```

In Orchestrate the agent is the judge: when `sprawl_run_pipeline` returns a `judge_packet`, it reads it, decides, and calls the tool again with `judgments_json`. Paste trace JSON from `collect_traces.py` to have swarm evidence derived from it.

`import-all.sh` imports the multi-file tool package (`-p tools/sprawl_pkg`, with `requirements.txt`) and then the agent. Relative imports in `sprawl_tools.py` follow the ADK multi-file package rules.

## Feeding it real data

```bash
for a in $(orchestrate agents list -v | ...); do orchestrate agents export -n "$a" -k native -o "$a.zip"; done
```

Unzip the exports and concatenate the agent YAMLs with `---` separators. The engine reads `name`, `kind`, `description`, `instructions`, `style`, `tools`, `collaborators`, `knowledge_base`, `guidelines`, `config.control_plane_only` and `custom_agents_metadata` (`owner`, `env`, `team`, `domain`).

## Limits of the POC

- **Heuristics plus a judge, not ground truth.** Similarity is token-based and tool risk is inferred from tool names (`delete_`, `refund`, `shell`). The judge is only as good as the model behind it, which is why guards sit between its verdicts and any change. Treat results as a review queue.
- **Live trace fetch is untested here.** `collect_traces.py` uses the ADK `TracesController` and its output format is verified against the ADK `Observation` model, but it has not been run against a real tenant. Traces require admin access and SaaS, Developer Edition with `--with-ibm-telemetry`, or on-prem.
- **Trace attribution depends on `agent.name`.** If your traces do not carry `metadata.attributes["agent.name"]` on agent spans, no pairs are found. The report then says so rather than guessing.
- **Read-only.** It does not call `orchestrate agents import` or `discover`. Applying changes stays a human step, so supervisors are generated with `owner: TBD`.
- **No parallelism.** Orchestrate does not execute collaborators in parallel (defect DT456088). The swarm stage recommends bounded handoff only.
- **Reliability** uses a flat 0.90 per-hop accuracy from the IBM multi-agent reference architecture. Replace it with measured accuracy per agent.

## Layout

```
agent_sprawl_to_swarm/
├── agents/sprawl_to_swarm_agent.yaml
├── tools/sprawl_pkg/
│   ├── sprawl_tools.py          # @tool wrappers (import entry point)
│   ├── requirements.txt
│   └── sprawl/                  # engine: common, inventory, rationalize, govern, consolidate, swarm, judge, traces, decisions, tables, pipeline
├── sample_agents/               # sprawl_estate.yaml, swarm_evidence.json, sample_judgments.json, sample_traces.json
├── tests/test_sprawl.py         # 76 unit tests
├── run_local.py                 # CLI / CI runner
├── collect_traces.py            # live trace export via the ADK
└── import-all.sh
```
