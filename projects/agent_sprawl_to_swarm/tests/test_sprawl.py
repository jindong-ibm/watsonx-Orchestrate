import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "sprawl_pkg"))

from sprawl import (  # noqa: E402
    build_inventory, build_packet, consolidate, derive_evidence, govern, parse_judgments, plan_swarm,
    rationalize, render_markdown, run_pipeline,
)
from sprawl.common import longest_path, reliability, tool_risk  # noqa: E402
from sprawl.rationalize import apply_rationalization  # noqa: E402

ESTATE = (ROOT / "sample_agents" / "sprawl_estate.yaml").read_text()
EVIDENCE = (ROOT / "sample_agents" / "swarm_evidence.json").read_text()
JUDGMENTS = (ROOT / "sample_agents" / "sample_judgments.json").read_text()
TRACES = (ROOT / "sample_agents" / "sample_traces.json").read_text()


class CommonTests(unittest.TestCase):
    def test_reliability_matches_reference_architecture(self):
        self.assertEqual(reliability(0.9, 3), 0.729)  # 0.9^3 ~ 73%

    def test_tool_risk(self):
        self.assertEqual(tool_risk("get_invoice"), "read")
        self.assertEqual(tool_risk("submit_leave_request"), "write")
        self.assertEqual(tool_risk("delete_user_account"), "high")
        self.assertEqual(tool_risk("issue_refund"), "high")
        self.assertEqual(tool_risk("run_shell_command"), "high")


class InventoryTests(unittest.TestCase):
    def test_counts_and_issues(self):
        inv = build_inventory(ESTATE)
        self.assertEqual(inv["total_agents"], 15)
        self.assertEqual(inv["by_kind"], {"external": 1, "native": 14})
        self.assertIn("faq_agent", inv["unowned"])
        sf = next(a for a in inv["agents"] if a["name"] == "salesforce_agent")
        self.assertIn("external_agent_directly_runnable", sf["issues"])

    def test_duplicate_name_and_unresolved_collaborator(self):
        text = "name: a\ncollaborators: [ghost]\n---\nname: a\n"
        inv = build_inventory(text)
        issues = [i for a in inv["agents"] for i in a["issues"]]
        self.assertIn("duplicate_name", issues)
        self.assertTrue(any(i.startswith("unresolved_collaborators:ghost") for i in issues))

    def test_control_plane_only_external_is_clean(self):
        text = ("name: ext\nkind: external\ndescription: An external agent that is registered for discovery only.\n"
                "config: {control_plane_only: true}\ncustom_agents_metadata: {owner: x}\n")
        entry = build_inventory(text)["agents"][0]
        self.assertNotIn("external_agent_directly_runnable", entry["issues"])


class RationalizeTests(unittest.TestCase):
    def test_finds_leave_duplicates(self):
        res = rationalize(ESTATE)
        pairs = [set(m["agents"]) for m in res["merge_candidates"]]
        self.assertIn({"hr_leave_agent", "pto_helper_agent"}, pairs)
        merged = next(m for m in res["merge_candidates"] if "pto_helper_agent" in m["agents"])
        self.assertEqual(merged["suggested_survivor"], "hr_leave_agent")
        self.assertEqual(merged["decided_by"], "heuristic")
        group = next(g for g in res["merge_groups"] if g["survivor"] == "hr_leave_agent")
        self.assertEqual(group["merged"], ["pto_helper_agent"])

    def test_no_false_merges_across_domains(self):
        res = rationalize(ESTATE)
        self.assertEqual(len(res["merge_candidates"]), 1)

    def test_agent_washing(self):
        washed = {w["agent"] for w in rationalize(ESTATE)["agent_washing"]}
        self.assertEqual(washed, {"password_reset_agent", "faq_agent"})

    def test_estimate_and_apply(self):
        res = rationalize(ESTATE)
        self.assertEqual(res["estimated_agents_after"], 12)
        survivors = apply_rationalization(ESTATE, res)
        names = {s["name"] for s in survivors}
        self.assertEqual(len(survivors), 12)
        self.assertNotIn("pto_helper_agent", names)
        leave = next(s for s in survivors if s["name"] == "hr_leave_agent")
        self.assertEqual(leave["tools"].count("get_leave_balance"), 1)  # union without duplicates
        hr = next(s for s in survivors if s["name"] == "hr_helpdesk_supervisor")
        self.assertNotIn("pto_helper_agent", hr["collaborators"])
        self.assertIn("hr_leave_agent", hr["collaborators"])


class GovernTests(unittest.TestCase):
    def setUp(self):
        self.res = govern(ESTATE)
        self.codes = {(f["agent"], f["code"]) for f in self.res["findings"]}

    def test_god_mode_and_missing_gate(self):
        self.assertIn(("it_ops_agent", "GOV-GOD-MODE-TOOL"), self.codes)
        self.assertIn(("it_ops_agent", "GOV-NO-APPROVAL-GATE"), self.codes)

    def test_gated_high_risk_agent_not_flagged(self):
        self.assertNotIn(("finance_invoice_agent", "GOV-NO-APPROVAL-GATE"), self.codes)

    def test_gate_blocks_on_critical(self):
        gate = self.res["promotion_gate"]
        self.assertFalse(gate["passed"])
        self.assertEqual(gate["blocked_agents"], ["it_ops_agent"])

    def test_policy_buckets(self):
        pol = self.res["policies"]["finance_invoice_agent"]["least_privilege_tools"]
        self.assertEqual(pol["high_require_approval"], ["issue_refund"])
        self.assertIn("get_invoice", pol["read_autonomous"])

    def test_clean_estate_passes(self):
        text = ("name: ok\ndescription: A well scoped agent that reads data.\ninstructions: Look things up.\n"
                "style: react_core\ntools: [get_thing]\ncustom_agents_metadata: {owner: t, env: dev}\n")
        self.assertTrue(govern(text)["promotion_gate"]["passed"])

    def test_tool_soup(self):
        tools = ", ".join(f"get_t{i}" for i in range(12))
        text = f"name: soup\ndescription: x\ninstructions: y\ntools: [{tools}]\n"
        codes = {f["code"] for f in govern(text)["findings"]}
        self.assertIn("GOV-TOOL-SOUP", codes)


class ConsolidateTests(unittest.TestCase):
    def setUp(self):
        survivors = apply_rationalization(ESTATE, rationalize(ESTATE))
        self.text = yaml.safe_dump_all(survivors, sort_keys=False)
        self.res = consolidate(self.text)

    def test_detects_cycle_in_original_estate(self):
        before = consolidate(ESTATE)["structure_before"]
        self.assertIn("legacy_router", before["cycles"])
        self.assertIn(["hr_helpdesk_supervisor", "legacy_router"], before["bidirectional_pairs"])

    def test_domains_follow_owner_teams(self):
        doms = {d["domain"]: set(d["collaborators"]) for d in self.res["proposed_hierarchy"]["domains"]}
        self.assertEqual(doms["hr"], {"hr_leave_agent", "payroll_agent", "benefits_agent", "benefits_enrollment_agent"})
        self.assertEqual(doms["it"], {"it_ticket_agent", "it_ops_agent"})
        self.assertEqual(doms["finance"], {"expense_agent", "finance_invoice_agent"})
        self.assertEqual(self.res["proposed_hierarchy"]["direct_to_root"], ["salesforce_agent", "travel_booking_agent"])

    def test_generated_specs_are_valid_and_acyclic(self):
        specs = self.res["generated_supervisors"]
        names = {s["name"] for s in specs}
        self.assertIn("enterprise_router", names)
        for s in specs:
            self.assertEqual(s["style"], "react_core")
            self.assertLessEqual(len(s["collaborators"]), 10)
        graph = {s["name"]: set(s["collaborators"]) for s in specs}
        self.assertEqual(longest_path(graph), 1)

    def test_clustering_fallback_without_owner_metadata(self):
        text = "\n---\n".join(
            f"name: {n}\ndescription: {d}\ntools: {t}" for n, d, t in [
                ("inv_a", "Looks up supplier invoices", "[get_invoice, list_invoice]"),
                ("inv_b", "Approves supplier invoices", "[approve_invoice, get_invoice]"),
                ("cal_a", "Books meeting rooms on the calendar", "[book_room, list_rooms]"),
                ("cal_b", "Finds free meeting rooms on the calendar", "[list_rooms, find_slot]"),
            ])
        res = consolidate(text)
        groups = [set(d["collaborators"]) for d in res["proposed_hierarchy"]["domains"]]
        self.assertIn({"inv_a", "inv_b"}, groups)
        self.assertIn({"cal_a", "cal_b"}, groups)

    def test_reliability_improves_for_deep_chain(self):
        chain = "name: a\ncollaborators: [b]\n---\nname: b\ncollaborators: [c]\n---\nname: c\ncollaborators: [d]\n---\nname: d\n"
        rel = consolidate(chain)["reliability"]
        self.assertLess(rel["before"], rel["after"])


class SwarmTests(unittest.TestCase):
    def test_no_evidence_means_no_pilot(self):
        res = plan_swarm(ESTATE)
        self.assertEqual(res["pilot_count"], 0)

    def test_evidence_with_governed_agents_gives_pilot(self):
        res = plan_swarm(ESTATE, EVIDENCE)
        by_pair = {tuple(sorted(p["agents"])): p for p in res["swarm_candidates"]}
        self.assertEqual(by_pair[("expense_agent", "finance_invoice_agent")]["decision"], "pilot")
        self.assertTrue(by_pair[("expense_agent", "finance_invoice_agent")]["prerequisites"])
        self.assertEqual(by_pair[("hr_leave_agent", "payroll_agent")]["decision"], "defer")

    def test_blocked_when_agent_fails_governance(self):
        res = plan_swarm(ESTATE, EVIDENCE, blocked_agents=["finance_invoice_agent"])
        pair = next(p for p in res["swarm_candidates"] if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"})
        self.assertEqual(pair["decision"], "blocked")

    def test_deep_hierarchy_blocks(self):
        res = plan_swarm(ESTATE, EVIDENCE, depth_after=3)
        self.assertEqual(res["pilot_count"], 0)

    def test_invalid_evidence_agents_ignored(self):
        res = plan_swarm(ESTATE, '[{"agents": ["nope", "nada"], "symptom": "peer handoff"}]')
        self.assertEqual(res["pilot_count"], 0)


class PipelineTests(unittest.TestCase):
    def test_end_to_end_summary(self):
        res = run_pipeline(ESTATE, EVIDENCE)
        s = res["summary"]
        self.assertEqual(s["agents_before"], 15)
        self.assertEqual(s["agents_after_rationalization"], 12)
        self.assertFalse(s["governance_gate_passed"])
        self.assertEqual(s["blocked_agents"], ["it_ops_agent"])
        self.assertEqual(s["swarm_pilots"], 1)

    def test_report_renders_all_sections(self):
        md = render_markdown(run_pipeline(ESTATE, EVIDENCE))
        for header in ("## 1. Inventory", "## 2. Rationalize", "## 3. Govern", "## 4. Consolidate", "## 5. Selective swarm"):
            self.assertIn(header, md)

    def test_empty_input(self):
        res = run_pipeline("")
        self.assertEqual(res["summary"]["agents_before"], 0)
        self.assertFalse(res["summary"]["judge_pending"])


class JudgeMergeTests(unittest.TestCase):
    def test_borderline_pair_is_surfaced_not_merged(self):
        res = rationalize(ESTATE)
        pairs = [set(p["agents"]) for p in res["borderline_pairs"]]
        self.assertIn({"benefits_agent", "benefits_enrollment_agent"}, pairs)
        merged = {frozenset(m["agents"]) for m in res["merge_candidates"]}
        self.assertNotIn(frozenset({"benefits_agent", "benefits_enrollment_agent"}), merged)

    def test_judge_promotes_borderline_to_merge(self):
        res = rationalize(ESTATE, parse_judgments(JUDGMENTS))
        m = next(m for m in res["merge_candidates"] if "benefits_enrollment_agent" in m["agents"])
        self.assertEqual(m["decided_by"], "judge")
        self.assertEqual(m["suggested_survivor"], "benefits_agent")
        self.assertEqual(res["estimated_agents_after"], 11)

    def test_guard_blocks_cross_domain_and_external(self):
        res = rationalize(ESTATE, parse_judgments(JUDGMENTS))
        reasons = " ".join(r["rejected_because"] for r in res["judge_rejected"])
        self.assertIn("cross-domain", reasons)
        self.assertIn("external", reasons)
        removed = set(res["agents_removed"])
        self.assertNotIn("payroll_agent", removed)
        self.assertNotIn("salesforce_agent", removed)

    def test_judge_can_veto_a_heuristic_merge(self):
        j = {"merge": [{"agents": ["hr_leave_agent", "pto_helper_agent"], "verdict": "distinct", "reason": "different regions"}]}
        res = rationalize(ESTATE, j)
        self.assertEqual(res["merge_candidates"], [])
        self.assertEqual(res["judge_applied"][0]["previous"], "duplicate")

    def test_malformed_and_unknown_verdicts_rejected(self):
        j = {"merge": [{"agents": ["a"], "verdict": "duplicate"},
                       {"agents": ["hr_leave_agent", "ghost"], "verdict": "duplicate"},
                       {"agents": ["hr_leave_agent", "benefits_agent"], "verdict": "maybe"}]}
        res = rationalize(ESTATE, j)
        self.assertEqual(len(res["judge_rejected"]), 3)
        self.assertEqual(res["judge_applied"], [])

    def test_merge_chain_collapses_to_one_survivor(self):
        text = "\n---\n".join(
            f"name: {n}\ndescription: Handles employee leave balance and leave requests\ntools: {t}\n"
            "custom_agents_metadata: {owner: hr-team}"
            for n, t in [("a", "[x1, x2, x3]"), ("b", "[x1, x4]"), ("c", "[x2, x5]")])
        res = rationalize(text)
        self.assertEqual(len(res["merge_groups"]), 1)
        g = res["merge_groups"][0]
        self.assertEqual((g["survivor"], g["merged"]), ("a", ["b", "c"]))
        from sprawl.rationalize import apply_rationalization
        surv = apply_rationalization(text, res)
        self.assertEqual([s["name"] for s in surv], ["a"])
        self.assertEqual(set(surv[0]["tools"]), {"x1", "x2", "x3", "x4", "x5"})

    def test_parse_judgments(self):
        self.assertEqual(parse_judgments(""), {"merge": [], "cluster": []})
        fenced = "```json\n" + JUDGMENTS + "\n```"
        self.assertEqual(len(parse_judgments(fenced)["merge"]), 3)
        with self.assertRaises(ValueError):
            parse_judgments("[1, 2]")
        with self.assertRaises(ValueError):
            parse_judgments('{"merge": "x"}')


class JudgeClusterTests(unittest.TestCase):
    def setUp(self):
        from sprawl.rationalize import apply_rationalization
        import yaml
        rat = rationalize(ESTATE)
        self.text = yaml.safe_dump_all(apply_rationalization(ESTATE, rat), sort_keys=False)

    def test_unplaced_agents_are_judge_candidates(self):
        res = consolidate(self.text)
        self.assertEqual({c["agent"] for c in res["judge_candidates"]}, {"salesforce_agent", "travel_booking_agent"})

    def test_judge_places_agent_and_domain_is_normalized(self):
        res = consolidate(self.text, judgments=parse_judgments(JUDGMENTS))
        dom = next(d for d in res["proposed_hierarchy"]["domains"] if d["domain"] == "finance")
        self.assertIn("travel_booking_agent", dom["collaborators"])
        self.assertEqual(dom["basis"]["travel_booking_agent"], "judge")
        self.assertEqual(dom["basis"]["expense_agent"], "declared")
        self.assertEqual({c["agent"] for c in res["judge_candidates"]}, {"salesforce_agent"})

    def test_judge_cannot_override_declared_domain(self):
        j = {"cluster": [{"agent": "payroll_agent", "domain": "finance"}]}
        res = consolidate(self.text, judgments=j)
        hr = next(d for d in res["proposed_hierarchy"]["domains"] if d["domain"] == "hr")
        self.assertIn("payroll_agent", hr["collaborators"])

    def test_unknown_agent_rejected(self):
        res = consolidate(self.text, judgments=parse_judgments(JUDGMENTS))
        self.assertEqual([r["agent"] for r in res["judge_rejected"]], ["ghost_agent"])

    def test_packet(self):
        p = build_packet(ESTATE)
        self.assertTrue(p["needs_judging"])
        self.assertEqual(len(p["merge_pairs"]), 1)
        self.assertEqual(p["merge_pairs"][0]["details"][0]["name"], "benefits_agent")
        self.assertIn("response_schema", p)


class TraceEvidenceTests(unittest.TestCase):
    AGENTS = {"expense_agent", "finance_invoice_agent", "hr_leave_agent", "payroll_agent", "it_ticket_agent"}

    def test_detects_ping_pong(self):
        res = derive_evidence(TRACES, self.AGENTS)
        self.assertEqual(res["metrics"]["traces"], 20)
        self.assertEqual(len(res["evidence"]), 1)
        ev = res["evidence"][0]
        self.assertEqual(set(ev["agents"]), {"expense_agent", "finance_invoice_agent"})
        self.assertIn("40%", ev["symptom"])
        pair = res["metrics"]["pairs"][0]
        self.assertEqual((pair["bounce_traces"], pair["bounce_rate"]), (8, 0.4))

    def test_too_few_traces_is_measured_but_never_piloted(self):
        import json
        small = json.dumps({"traces": json.loads(TRACES)["traces"][:3]})
        res = derive_evidence(small, self.AGENTS)
        self.assertEqual(res["evidence"][0]["traces"], 3)  # measured, not gated here
        plan = plan_swarm(ESTATE, json.dumps(res["evidence"]))
        pair = next(p for p in plan["swarm_candidates"] if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"})
        self.assertEqual((pair["decision"], pair["rule"]), ("defer", 4))

    def test_unknown_agents_are_ignored(self):
        res = derive_evidence(TRACES, {"hr_leave_agent"})
        self.assertEqual(res["evidence"], [])

    def test_empty_input(self):
        self.assertEqual(derive_evidence("", self.AGENTS)["evidence"], [])

    def test_mixed_naive_and_aware_timestamps(self):
        import json
        doc = json.loads(TRACES)
        doc["traces"][0]["observations"][0]["startTime"] = "2026-12-01T09:00:00"  # naive
        res = derive_evidence(json.dumps(doc), self.AGENTS)
        self.assertEqual(res["metrics"]["traces"], 20)

    def test_below_threshold_rate_is_not_flagged(self):
        import json
        doc = json.loads(TRACES)
        # keep only 2 ping-pong traces among 20 (10% < 20%)
        pp = [t for t in doc["traces"] if len({o["metadata"]["attributes"]["agent.name"] for o in t["observations"]}) == 2]
        keep = {id(t) for t in pp[:2]}
        doc["traces"] = [t for t in doc["traces"] if t not in pp or id(t) in keep]
        doc["traces"] += [t for t in doc["traces"] if t not in pp][:8]
        ev = derive_evidence(json.dumps(doc), self.AGENTS)["evidence"]
        self.assertLess(ev[0]["bounce_rate"], 0.2)
        plan = plan_swarm(ESTATE, json.dumps(ev))
        pair = next(p for p in plan["swarm_candidates"] if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"})
        self.assertEqual(pair["decision"], "defer")


class PipelineExtensionTests(unittest.TestCase):
    def test_traces_drive_swarm_pilot_without_manual_evidence(self):
        res = run_pipeline(ESTATE, traces_text=TRACES)
        self.assertEqual(res["summary"]["trace_derived_evidence"], 1)
        self.assertEqual(res["summary"]["swarm_pilots"], 1)

    def test_manual_evidence_wins_over_duplicate_trace_evidence(self):
        res = run_pipeline(ESTATE, EVIDENCE, traces_text=TRACES)
        pair = [p for p in res["stages"]["5_selective_swarm"]["swarm_candidates"]
                if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"}]
        self.assertEqual(len(pair), 1)

    def test_pending_then_resolved_judge(self):
        before = run_pipeline(ESTATE)
        self.assertTrue(before["summary"]["judge_pending"])
        after = run_pipeline(ESTATE, judgments_text=JUDGMENTS)
        self.assertFalse(after["summary"]["judge_pending"])
        self.assertTrue(after["summary"]["judge_applied"])
        self.assertEqual(after["summary"]["agents_after_rationalization"], 11)

    def test_report_marks_judge_decisions(self):
        md = render_markdown(run_pipeline(ESTATE, judgments_text=JUDGMENTS, traces_text=TRACES))
        self.assertIn("MERGE [judge]", md)
        self.assertIn("travel_booking_agent [judge]", md)
        self.assertIn("JUDGE REJECTED", md)
        self.assertIn("## Trace evidence", md)
        self.assertNotIn("Pending judge review", md)
        self.assertIn("Pending judge review", render_markdown(run_pipeline(ESTATE)))

    def test_bad_judgments_raise_value_error(self):
        with self.assertRaises(ValueError):
            run_pipeline(ESTATE, judgments_text="[1]")


def _bounce(traces=20, bounces=8, rate=0.4):
    return {"agents": ["expense_agent", "finance_invoice_agent"], "kind": "bounce",
            "traces": traces, "bounce_traces": bounces, "bounce_rate": rate}


def _swarm_rule(evidence, **kw):
    import json
    res = plan_swarm(ESTATE, json.dumps(evidence), **kw)
    pair = next(p for p in res["swarm_candidates"] if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"})
    return pair["decision"], pair["rule"]


class DecisionEngineTests(unittest.TestCase):
    def setUp(self):
        from sprawl.decisions import evaluate
        self.evaluate = evaluate

    def test_first_match_wins_and_default(self):
        t = {"inputs": ["x"], "rules": [{"when": {"x": ">= 5"}, "decision": "big"}, {"when": {"x": ">= 1"}, "decision": "small"}],
             "default": {"decision": "none"}}
        self.assertEqual(self.evaluate(t, {"x": 9})["decision"], "big")
        self.assertEqual(self.evaluate(t, {"x": 2}), {"rule": 2, "decision": "small", "reason": ""})
        self.assertEqual(self.evaluate(t, {"x": 0})["rule"], "default")

    def test_operators_and_ranges(self):
        from sprawl.decisions import compile_condition as c
        self.assertTrue(c("(1:5]")(5))
        self.assertFalse(c("(1:5]")(1))
        self.assertTrue(c("[1:5)")(1))
        self.assertTrue(c("contains ab")("xaby"))
        self.assertTrue(c("doesNotContain z")("xaby"))
        self.assertTrue(c("startsWith xa")("xaby"))
        self.assertTrue(c("endsWith by")("xaby"))
        self.assertTrue(c("!= 3")(4))
        self.assertTrue(c("hr")("hr"))
        self.assertTrue(c(True)(True))

    def test_missing_or_mistyped_facts_never_match(self):
        t = {"inputs": ["x"], "rules": [{"when": {"x": "< 5"}, "decision": "low"}], "default": {"decision": "d"}}
        self.assertEqual(self.evaluate(t, {})["decision"], "d")
        self.assertEqual(self.evaluate(t, {"x": None})["decision"], "d")
        self.assertEqual(self.evaluate(t, {"x": "abc"})["decision"], "d")   # string is not < 5
        self.assertEqual(self.evaluate(t, {"x": True})["decision"], "d")    # bool is not a number

    def test_validation_errors(self):
        from sprawl.decisions import validate_table
        ok = {"inputs": ["x"], "rules": [], "default": {"decision": "d"}}
        validate_table("t", ok)
        for bad, msg in [
            ({**ok, "default": {}}, "default"),
            ({**ok, "rules": [{"when": {"y": 1}, "decision": "a"}]}, "unknown input"),
            ({**ok, "rules": [{"when": {"x": ">> 1"}, "decision": "a"}]}, "unparseable"),
            ({**ok, "rules": [{"when": {}, "decision": "a"}]}, "non-empty"),
            ({**ok, "rules": [{"when": {"x": "(a:b]"}, "decision": "a"}]}, "range bounds"),
        ]:
            with self.assertRaises(ValueError, msg=msg) as cm:
                validate_table("t", bad)
            self.assertIn(msg, str(cm.exception))


class SwarmDecisionTableTests(unittest.TestCase):
    def test_rule_matrix(self):
        cases = [
            ("no evidence", [], {}, ("defer", 1)),
            ("misroute", [{"agents": ["expense_agent", "finance_invoice_agent"], "kind": "misroute"}], {}, ("defer", 2)),
            ("free text only", [{"agents": ["expense_agent", "finance_invoice_agent"], "symptom": "handoff"}], {}, ("defer", 3)),
            ("too few traces", [_bounce(traces=4, bounces=4, rate=1.0)], {}, ("defer", 4)),
            ("too few bounces", [_bounce(bounces=2, rate=0.1)], {}, ("defer", 5)),
            ("low rate", [_bounce(traces=100, bounces=10, rate=0.1)], {}, ("defer", 6)),
            ("governance failed", [_bounce()], {"blocked_agents": ["expense_agent"]}, ("blocked", 7)),
            ("too deep", [_bounce()], {"depth_after": 3}, ("blocked", 8)),
            ("pilot", [_bounce()], {}, ("pilot", 9)),
            ("boundary 5 traces / 3 bounces / 20%", [_bounce(traces=5, bounces=3, rate=0.2)], {}, ("pilot", 9)),
        ]
        for name, ev, kw, expected in cases:
            with self.subTest(name):
                if not ev:
                    res = plan_swarm(ESTATE)
                    self.assertEqual(res["pilot_count"], 0)
                    continue
                self.assertEqual(_swarm_rule(ev, **kw), expected)

    def test_defect_misroute_with_handoff_wording_is_not_a_pilot(self):
        ev = [{"agents": ["expense_agent", "finance_invoice_agent"], "symptom": "misrouted ... (handoff to wrong agent)"}]
        self.assertEqual(_swarm_rule(ev)[0], "defer")

    def test_defect_vague_wording_is_not_a_pilot(self):
        for text in ("agents bounce a lot", "latency spike on routing"):
            ev = [{"agents": ["expense_agent", "finance_invoice_agent"], "symptom": text}]
            self.assertEqual(_swarm_rule(ev)[0], "defer", text)

    def test_malformed_numbers_never_pilot(self):
        for bad in ({"traces": "20", "bounce_traces": 8, "bounce_rate": 0.4},
                    {"traces": True, "bounce_traces": 8, "bounce_rate": 0.4},
                    {"traces": 20, "bounce_traces": 8}):
            ev = {"agents": ["expense_agent", "finance_invoice_agent"], "kind": "bounce", **bad}
            self.assertEqual(_swarm_rule([ev])[0], "defer", bad)

    def test_misroute_outranks_bounce_for_same_pair(self):
        ev = [_bounce(), {"agents": ["expense_agent", "finance_invoice_agent"], "kind": "misroute"}]
        self.assertEqual(_swarm_rule(ev), ("defer", 2))

    def test_bad_evidence_entries_are_skipped(self):
        res = plan_swarm(ESTATE, '["junk", 3, {"agents": "x"}]')
        self.assertEqual(res["pilot_count"], 0)


class MergeGuardTests(unittest.TestCase):
    @staticmethod
    def _spec(name, owner, kind="native", extra=""):
        return (f"name: {name}\nkind: {kind}\ndescription: Handles employee leave balance and leave requests\n"
                f"tools: [get_leave_balance, submit_leave_request]\ncustom_agents_metadata: {{owner: {owner}}}\n{extra}")

    def test_defect_heuristic_cannot_merge_cross_domain(self):
        text = "\n---\n".join([self._spec("a", "retail-team"), self._spec("b", "wealth-team")])
        res = rationalize(text)
        self.assertEqual(res["merge_candidates"], [])
        self.assertIn("cross-domain", res["guard_blocked"][0]["blocked_because"])

    def test_defect_heuristic_cannot_merge_external_agents(self):
        text = "\n---\n".join([self._spec("a", "x-team", "external"), self._spec("b", "x-team", "external")])
        res = rationalize(text)
        self.assertEqual(res["merge_candidates"], [])
        self.assertIn("external", res["guard_blocked"][0]["blocked_because"])

    def test_same_domain_native_pair_still_merges_with_rule_ids(self):
        text = "\n---\n".join([self._spec("a", "hr-team"), self._spec("b", "hr-team")])
        res = rationalize(text)
        self.assertEqual(len(res["merge_candidates"]), 1)
        self.assertEqual(res["merge_candidates"][0]["rules"], {"similarity_band": 1, "merge_decision": 6})

    def test_judge_guard_uses_same_table(self):
        text = "\n---\n".join([self._spec("a", "retail-team"), self._spec("b", "wealth-team")])
        res = rationalize(text, {"merge": [{"agents": ["a", "b"], "verdict": "duplicate"}]})
        self.assertEqual(res["judge_rejected"][0]["rule"], 5)
        self.assertEqual(res["merge_candidates"], [])

    def test_sample_estate_unchanged(self):
        res = rationalize(ESTATE)
        self.assertEqual([set(m["agents"]) for m in res["merge_candidates"]], [{"hr_leave_agent", "pto_helper_agent"}])
        self.assertEqual(res["guard_blocked"], [])


class PolicyTests(unittest.TestCase):
    def test_defaults_validate_and_roundtrip(self):
        import yaml
        from sprawl.tables import TABLES, dump_policy, load_policy
        self.assertEqual(load_policy(dump_policy()), TABLES)
        self.assertEqual(load_policy(""), TABLES)
        self.assertEqual(yaml.safe_load(dump_policy()).keys(), TABLES.keys())

    def test_policy_override_changes_decision(self):
        import yaml
        from sprawl.tables import default_tables, load_policy
        t = default_tables()["swarm_decision"]
        for rule in t["rules"]:
            if rule["when"].get("bounce_rate") == ">= 0.2":
                rule["when"]["bounce_rate"] = ">= 0.5"
            if rule["when"].get("bounce_rate") == "< 0.2":
                rule["when"]["bounce_rate"] = "< 0.5"
        tables = load_policy(yaml.safe_dump({"swarm_decision": t}))
        import json
        res = plan_swarm(ESTATE, json.dumps([_bounce()]), tables=tables)   # 40% < new 50% floor
        pair = next(p for p in res["swarm_candidates"] if set(p["agents"]) == {"expense_agent", "finance_invoice_agent"})
        self.assertEqual((pair["decision"], pair["rule"]), ("defer", 6))

    def test_invalid_policy_rejected(self):
        from sprawl.tables import load_policy
        for text, msg in [("- 1", "mapping"), ("nope: {}", "unknown table"),
                          ("swarm_decision: {inputs: [x], rules: [], default: {decision: d}}", "inputs must be exactly"),
                          ("{unclosed", "not valid")]:
            with self.assertRaises(ValueError) as cm:
                load_policy(text)
            self.assertIn(msg, str(cm.exception))

    def test_pipeline_uses_policy_and_reports_rules(self):
        md = render_markdown(run_pipeline(ESTATE, EVIDENCE))
        self.assertIn("**pilot** (rule 9)", md)
        self.assertIn("**defer** (rule 2)", md)
        with self.assertRaises(ValueError):
            run_pipeline(ESTATE, policy_text="bogus: {}")


class CliTests(unittest.TestCase):
    def _run(self, *args):
        import subprocess
        return subprocess.run([sys.executable, str(ROOT / "run_local.py"), *args], capture_output=True, text=True)

    def test_emit_judge_packet(self):
        import json
        p = self._run(str(ROOT / "sample_agents" / "sprawl_estate.yaml"), "--emit-judge-packet")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(json.loads(p.stdout)["needs_judging"])

    def test_full_run_and_gate_exit_code(self):
        d = ROOT / "sample_agents"
        p = self._run(str(d / "sprawl_estate.yaml"), "--judgments", str(d / "sample_judgments.json"),
                      "--traces", str(d / "sample_traces.json"), "--fail-on-gate")
        self.assertEqual(p.returncode, 2)
        self.assertIn("MERGE [judge]", p.stdout)

    def test_emit_policy_needs_no_agents_file(self):
        import yaml
        p = self._run("--emit-policy")
        self.assertEqual(p.returncode, 0)
        self.assertIn("swarm_decision", yaml.safe_load(p.stdout))

    def test_policy_file_is_applied_and_bad_policy_fails(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write("nope: {}")
        p = self._run(str(ROOT / "sample_agents" / "sprawl_estate.yaml"), "--policy", f.name)
        self.assertEqual(p.returncode, 1)
        self.assertIn("unknown table", p.stderr)

    def test_missing_agents_file_is_a_usage_error(self):
        self.assertEqual(self._run().returncode, 2)

    def test_invalid_judgments_file(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{not json")
        p = self._run(str(ROOT / "sample_agents" / "sprawl_estate.yaml"), "--judgments", f.name)
        self.assertEqual(p.returncode, 1)
        self.assertIn("Invalid input", p.stderr)


if __name__ == "__main__":
    unittest.main()
