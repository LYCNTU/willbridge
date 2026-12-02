"""STEP 4 tests: product Set generation, constraints, replanning and the Zhang handout case."""
import copy
import json
import unittest

from willbridge import insurance_analysis as ins
from willbridge import product_sets as ps
from willbridge.planning import DEFAULT_ASSUMPTIONS, care_fund_requirement, simulate_trust

ZHANG = ps.load_case("zhang_handout_2026")
TOTAL = sum(a["amount_twd"] for a in ZHANG["assets"])
_CACHE = {}


def plan(scenario=None, case=None, **kw):
    """Cached plan for the unmodified Zhang case (plans are deterministic)."""
    if case is not None or kw:
        return ps.plan_product_sets(case or copy.deepcopy(ZHANG), scenario_id=scenario, **kw)
    if scenario not in _CACHE:
        _CACHE[scenario] = ps.plan_product_sets(copy.deepcopy(ZHANG), scenario_id=scenario)
    return _CACHE[scenario]


def sset(r, sid):
    return next(s for s in r["sets"] if s["set_id"] == sid)


def check(s, code):
    return next(c for c in s["checks"] if c["code"] == code)


class ZhangDataIssueTests(unittest.TestCase):
    """Handout P.51–67: contradictions must be detected, not silently resolved."""

    def setUp(self):
        self.issues = ps.detect_data_issues(copy.deepcopy(ZHANG))
        self.codes = [i["code"] for i in self.issues]

    def test_handout_totals(self):
        self.assertEqual(TOTAL, 550_000_000)  # P.59 / P.60 total assets 5.5 億
        self.assertEqual(sum(x["amount_twd"] for x in ZHANG["income_annual"]), 50_000_000)

    def test_grandson_expense_conflict_p52_vs_p54(self):
        c = next(i for i in self.issues if i["code"] == "conflicting_values")
        self.assertIn("1,500,000（P.52）", c["detail"])
        self.assertIn("1,200,000（P.54、P.60）", c["detail"])
        self.assertEqual(c["planning_value_twd"], 1_500_000)  # conservative until confirmed

    def test_expense_total_mismatch(self):
        t = next(i for i in self.issues if i["code"] == "total_mismatch" and i["field"] == "expenses_twd")
        self.assertIn("12,300,000", t["detail"])
        self.assertIn("12,000,000", t["detail"])
        self.assertIn("與報表一致", t["detail"])  # the lower P.54 value reproduces the 1,200 萬 total

    def test_missing_inputs_flagged(self):
        for code in ("kyc_missing", "policy_details_missing", "insurability_unknown",
                     "insurance_willingness_unconfirmed", "capacity_assumed", "compliance_question",
                     "taxable_value_unknown", "single_source"):
            self.assertIn(code, self.codes)
        self.assertEqual(self.codes.count("insurability_unknown"), 2)

    def test_owner_and_currency_kept(self):
        owners = {a["owner"] for a in ZHANG["assets"]}
        self.assertEqual(owners, {"mr", "mrs"})
        usd = [a for a in ZHANG["assets"] if a.get("currency") == "USD"]
        self.assertTrue(usd and all(a["amount_ccy"] * a["fx_to_twd"] == a["amount_twd"] for a in usd))

    def test_simulation_overlays_marked(self):
        for o in ZHANG["simulation_overlays"]:
            self.assertTrue(o["not_in_handout"])
            self.assertTrue(o["label"].startswith("模擬假設"))
        r = plan("sim_mr_dementia_at_70")
        self.assertTrue(r["scenario"]["not_in_handout"])
        self.assertIn("照護情境為模擬假設，非講義原始資料。", r["warnings"])
        self.assertNotIn("照護情境為模擬假設，非講義原始資料。", plan()["warnings"])


class SetGenerationTests(unittest.TestCase):

    def test_five_sets_and_four_layers(self):
        r = plan("sim_mr_dementia_at_70")
        self.assertEqual([s["set_id"] for s in r["sets"]], list("ABCDE"))
        for s in r["sets"]:
            for layer in ("asset_allocation", "insurance_coverage", "trust_structure", "estate_planning"):
                self.assertIn(layer, s)
        self.assertEqual(r["outcome"], "feasible_sets_available")

    def test_set_a_is_unchanged_baseline(self):
        a = sset(plan("sim_mr_dementia_at_70"), "A")
        self.assertEqual(a["status"], "reference")
        self.assertEqual(a["asset_allocation"]["moves"], [])
        self.assertEqual(a["trust_structure"]["trusts"], [])
        self.assertEqual(a["insurance_coverage"]["new_proposals"], [])
        got = {h["holding_id"]: h["amount_twd"] for h in a["asset_allocation"]["holdings"]}
        self.assertEqual(got, {x["id"]: x["amount_twd"] for x in ZHANG["assets"]})

    def test_conservation_trusts_not_additive(self):
        for sc in (None, "sim_mr_dementia_at_70", "sim_mr_diagnosed_now"):
            for s in plan(sc)["sets"]:
                hs = {h["holding_id"]: h for h in s["asset_allocation"]["holdings"]}
                self.assertEqual(sum(h["amount_twd"] for h in hs.values()), TOTAL, (sc, s["set_id"]))
                self.assertEqual(s["asset_allocation"]["total_assets_twd"], TOTAL)
                self.assertTrue(check(s, "conservation")["ok"])
                for t in s["trust_structure"]["trusts"]:
                    for f in t["funded_from"]:
                        self.assertIn(f["holding_id"], hs)  # every trust points at a real holding
                    if t["amount_twd"] is not None:
                        self.assertLessEqual(t["amount_twd"], sum(f["amount_twd"] for f in t["funded_from"]))
        c = sset(plan("sim_mr_dementia_at_70"), "C")
        self.assertGreater(sum(t["amount_twd"] or 0 for t in c["trust_structure"]["trusts"]), 0)

    def test_conservation_check_catches_double_count(self):
        r = plan("sim_mr_dementia_at_70")
        s = copy.deepcopy(sset(r, "C"))
        s["trust_structure"]["trusts"][0]["amount_twd"] += 1  # trust bigger than its underlying assets
        ctx = ps._context(copy.deepcopy(ZHANG), "sim_mr_dementia_at_70", None)
        self.assertFalse(check({"checks": ps.check_set(s, ZHANG, ctx, s["metrics"])}, "conservation")["ok"])

    def test_sets_depend_on_client_conditions(self):
        c = sset(plan("sim_mr_dementia_at_70"), "C")
        self.assertTrue(any(t["trust_id"].startswith("T-re-") for t in c["trust_structure"]["trusts"]))
        no_rental = copy.deepcopy(ZHANG)
        rental = next(a for a in no_rental["assets"] if a["class"] == "real_estate_invest")
        rental["class"] = "real_estate_self"
        c2 = sset(plan("sim_mr_dementia_at_70", case=no_rental), "C")
        self.assertFalse(any(t["trust_id"].startswith("T-re-") for t in c2["trust_structure"]["trusts"]))
        # care reserve and D's de-risking amount come from data, not a fixed recipe
        self.assertEqual(c["asset_allocation"]["earmarks"][0]["required_twd"],
                         plan("sim_mr_dementia_at_70")["needs"]["care"]["reserve_twd"])
        self.assertLessEqual(sset(plan(), "D")["metrics"]["weighted_risk"], 2.5)

    def test_no_care_scenario_trust_not_quantified(self):
        c = sset(plan(), "C")
        t = next(t for t in c["trust_structure"]["trusts"] if t["trust_id"] == "T-ltc_trust")
        self.assertIsNone(t["amount_twd"])
        self.assertEqual(t["status"], "requires_care_scenario")

    def test_deterministic(self):
        a = ps.plan_product_sets(copy.deepcopy(ZHANG), scenario_id="sim_mr_dementia_at_70")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(plan("sim_mr_dementia_at_70"), sort_keys=True))


class ConstraintTests(unittest.TestCase):

    def test_insurability_unknown_not_counted(self):
        for sc in (None, "sim_mr_dementia_at_70"):
            for s in plan(sc)["sets"]:
                for p in s["insurance_coverage"]["new_proposals"]:
                    self.assertFalse(p["counted"])
                    self.assertIsNone(p["premium_annual_twd"])
                    self.assertEqual(p["premium_status"], "requires_quote")
                for e in s["metrics"]["estate"]:
                    self.assertEqual(e["insurance_to_heirs_twd"], 0)

    def test_confirmed_insurability_and_willingness_counted(self):
        case = copy.deepcopy(ZHANG)
        case["insurance_eligibility"] = {"mr": {"status": "confirmed"}, "mrs": {"status": "confirmed"}}
        case["preferences"]["insurance_willingness"] = "yes"
        e = sset(plan(case=case), "E")
        counted = [p for p in e["insurance_coverage"]["new_proposals"] if p["counted"]]
        self.assertEqual(len(counted), 2)
        self.assertEqual(e["metrics"]["estate_tax_liquidity_coverage"], 1.0)
        self.assertTrue(all(x["insurance_to_heirs_twd"] > 0 for x in e["metrics"]["estate"]))
        self.assertTrue(check(e, "insurance_eligibility")["ok"])

    def test_kyc_missing_deposits_only(self):
        cl = ps.load_rules()["asset_classes"]
        for sc in (None, "sim_mr_dementia_at_70"):
            for s in plan(sc)["sets"]:
                new = [h for h in s["asset_allocation"]["holdings"] if h["new"]]
                self.assertFalse([h for h in new if cl[h["class"]]["kyc_required"]])
                self.assertTrue(check(s, "suitability_kyc")["ok"])

    def test_kyc_confirmed_allows_suitable_class(self):
        case = copy.deepcopy(ZHANG)
        case["risk_profile"] = {"tolerance": 3, "kyc_verified": True}
        d = sset(plan(case=case), "D")
        self.assertTrue(any(h["new"] and h["class"] == "bond_fund" for h in d["asset_allocation"]["holdings"]))
        self.assertTrue(check(d, "suitability_kyc")["ok"])

    def test_capacity_questioned_blocks_new_instructions(self):
        r = plan("sim_mr_diagnosed_now")
        self.assertEqual(r["frozen_owners"], ["mr"])
        for s in r["sets"]:
            self.assertFalse([m for m in s["asset_allocation"]["moves"] if m["owner"] == "mr"])
            for t in s["trust_structure"]["trusts"]:
                if "mr" in t["settlor"]:
                    self.assertNotEqual(t["status"], "proposal")
            self.assertFalse([p for p in s["insurance_coverage"]["new_proposals"] if p["insured"] == "mr" and p["counted"]])
            self.assertTrue(check(s, "capacity")["ok"])
        c = sset(r, "C")
        self.assertTrue(any("意思能力有疑義" in n for n in c["notes"]))
        care = next(e for e in c["asset_allocation"]["earmarks"] if e["goal_id"] == "ltc_trust")
        self.assertTrue(care["fully_funded"])  # topped up from the capable spouse, flagged for consent

    def test_capacity_check_detects_violation(self):
        r = plan("sim_mr_diagnosed_now")
        s = copy.deepcopy(sset(r, "D"))
        s["asset_allocation"]["moves"].append({"from": "mr_tw_stock", "from_class": "stock", "to_class": "time_deposit",
                                               "owner": "mr", "amount_twd": 1, "reason": "test"})
        ctx = ps._context(copy.deepcopy(ZHANG), "sim_mr_diagnosed_now", None)
        self.assertFalse(check({"checks": ps.check_set(s, ZHANG, ctx, s["metrics"])}, "capacity")["ok"])

    def test_catalog_only(self):
        names = ps._catalog_names()
        self.assertTrue(names)
        for s in plan("sim_mr_dementia_at_70")["sets"]:
            for t in s["trust_structure"]["trusts"]:
                if t["catalog_match"]:
                    self.assertIn(t["catalog_match"], names)
            self.assertTrue(check(s, "catalog_only")["ok"])
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        s["trust_structure"]["trusts"][0]["catalog_match"] = "不存在的華南信託商品"
        ctx = ps._context(copy.deepcopy(ZHANG), "sim_mr_dementia_at_70", None)
        self.assertFalse(check({"checks": ps.check_set(s, ZHANG, ctx, s["metrics"])}, "catalog_only")["ok"])

    def test_keep_home_never_used(self):
        for s in plan("sim_mr_dementia_at_70")["sets"]:
            self.assertFalse([m for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"])


class Step3IntegrationTests(unittest.TestCase):
    """STEP 4 uses the STEP 3 month-by-month cash flow, not an average gap."""

    def test_monthly_series_from_step3(self):
        ov = next(o for o in ZHANG["simulation_overlays"] if o["id"] == "sim_mr_dementia_at_70")
        g = ins.analyze_coverage_gap([], copy.deepcopy(ov["care_phases"]))
        care = plan("sim_mr_dementia_at_70")["needs"]["care"]
        self.assertEqual(care["monthly_net_cash_need_twd"], [r["net_cash_need_twd"] for r in g["baseline"]["monthly_cashflow"]])
        self.assertEqual(care["reserve_twd"], g["baseline"]["funding_gap_twd"])
        self.assertEqual(care["reserve_twd"], 120 * 100_000 + 60 * 120_000)

    def test_timeline_follows_monthly_timing(self):
        t = plan("sim_mr_dementia_at_70")["needs"]["timeline"]["years"]
        self.assertTrue(all(y["care_twd"] == 0 for y in t[:10]))  # healthy until 70 in the simulation
        self.assertEqual(t[10]["care_twd"], 12 * 100_000)
        self.assertEqual(t[20]["care_twd"], 12 * 120_000)
        self.assertEqual(t[0]["retirement_twd"], 0)              # retirement starts at 65 (year 6)
        self.assertGreater(t[5]["retirement_twd"], 0)
        self.assertEqual(t[0]["education_twd"], 1_500_000)

    def test_first_12_months_drive_hard_liquidity(self):
        n = plan("sim_mr_diagnosed_now")["needs"]
        self.assertEqual(n["care"]["first_12m_twd"], 12 * 30_000)
        self.assertEqual(n["hard_liquidity_twd"], n["committed_gap_12m_twd"] + 12 * 30_000)


class EngineReuseTests(unittest.TestCase):

    def test_retirement_pv_uses_planning(self):
        n = plan()["needs"]
        rate = (DEFAULT_ASSUMPTIONS["fund_return"] + DEFAULT_ASSUMPTIONS["cash_return"]) / 2
        at_ret = care_fund_requirement(3_000_000 / 12 * 1.02 ** 5, 25, 0.02, rate)
        self.assertEqual(n["retirement"]["pv_today_twd"], round(at_ret / (1 + rate) ** 5))

    def test_monte_carlo_uses_simulate_trust(self):
        s = sset(plan("sim_mr_dementia_at_70"), "C")
        mi = s["metrics"]["mc_inputs"]
        a = {**DEFAULT_ASSUMPTIONS, "care_inflation": 0.02, "sims": 500}
        r = simulate_trust(mi["cash_twd"], mi["fund_twd"], mi["monthly_with_care_twd"], a, mi["years"])
        self.assertEqual(r["success_prob"], s["metrics"]["care_stress_success_prob"])

    def test_estate_tax_source(self):
        r = plan()
        self.assertEqual(sset(r, "A")["metrics"]["estate_tax_liquidity_coverage"], 0.0)
        self.assertEqual(sset(r, "E")["metrics"]["estate_tax_liquidity_coverage"], 1.0)
        self.assertTrue(all(x["estimated_tax_twd"] > 0 for x in sset(r, "A")["metrics"]["estate"]))


class ReplanAndInfeasibleTests(unittest.TestCase):

    def test_replan_fixes_liquidity(self):
        case = copy.deepcopy(ZHANG)
        case["assets"] = [a for a in case["assets"] if a["owner"] == "mr"] + \
                         [a for a in case["assets"] if a["id"] == "mrs_rental_re"]
        for x in case["income_annual"]:
            x["reliable"] = False
        case["reported_totals"] = {}
        c = sset(plan(case=case), "C")
        self.assertEqual(c["replanning"][0]["hard_failures"], ["liquidity_committed_12m"])
        self.assertEqual(c["status"], "feasible")
        self.assertGreater(c["replanning"][-1]["options"]["extra_liquidity"], 0)
        self.assertTrue(check(c, "liquidity_committed_12m")["ok"])

    def test_no_feasible_solution_detected(self):
        case = copy.deepcopy(ZHANG)
        case["assets"] = [{"id": "dep", "owner": "mr", "class": "demand_deposit", "amount_twd": 1_000_000},
                          {"id": "home", "owner": "mr", "class": "real_estate_self", "amount_twd": 20_000_000}]
        case["income_annual"] = [{"id": "pension", "amount_twd": 600_000, "reliable": True}]
        case["reported_totals"] = {}
        r = plan("sim_mr_dementia_at_70", case=case)
        self.assertEqual(r["outcome"], "no_feasible_set")
        self.assertTrue(all(s["status"] == "infeasible" for s in r["sets"][1:]))
        codes = r["no_solution_reason"]["conflicting_constraints"]
        self.assertIn("resources_sufficient", codes)
        self.assertIn("hard_goals_funded", codes)
        self.assertTrue(r["no_solution_reason"]["message"])
        for s in r["sets"][1:]:  # the home is never sold to fill the gap
            self.assertFalse([m for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"])


class InterfaceTests(unittest.TestCase):

    def test_tool_specs_format(self):
        names = [t["toolSpec"]["name"] for t in ps.TOOL_SPECS]
        self.assertEqual(names, ["product_sets_plan", "product_sets_data_issues"])
        for t in ps.TOOL_SPECS:
            self.assertEqual(t["toolSpec"]["inputSchema"]["json"]["type"], "object")

    def test_dispatch(self):
        r = ps.dispatch("product_sets_plan", {"case_id": "zhang_handout_2026", "scenario_id": "sim_mr_dementia_at_70",
                                              "directions": ["A", "C"]})
        self.assertEqual([s["set_id"] for s in r["sets"]], ["A", "C"])
        json.dumps(r, ensure_ascii=False)
        self.assertIn("issues", ps.dispatch("product_sets_data_issues", {"case_id": "zhang_handout_2026"}))
        self.assertIn("error", ps.dispatch("product_sets_plan", {"case_id": "zhang_handout_2026", "scenario_id": "nope"}))
        self.assertIn("error", ps.dispatch("product_sets_plan", {"case_id": "zhang_handout_2026", "directions": ["Z"]}))
        self.assertIn("error", ps.dispatch("nope", {}))

    def test_params_override(self):
        r = plan(params={"emergency_months": 3})
        self.assertEqual(r["needs"]["emergency_reserve_twd"], 3 * r["needs"]["monthly_expense_twd"])
        self.assertEqual(plan()["needs"]["emergency_reserve_twd"], 6 * r["needs"]["monthly_expense_twd"])

    def test_validation(self):
        bad = copy.deepcopy(ZHANG)
        bad["assets"][0]["owner"] = "stranger"
        with self.assertRaises(ValueError):
            ps.validate_case(bad)
        bad = copy.deepcopy(ZHANG)
        usd = next(a for a in bad["assets"] if a.get("amount_ccy"))
        usd["amount_twd"] += 1
        with self.assertRaises(ValueError):
            ps.validate_case(bad)

    def test_comparison_and_explanation(self):
        r = plan("sim_mr_dementia_at_70")
        table = r["comparison"]["table"]
        self.assertEqual(len(table), 5)
        self.assertEqual(table[0]["dominated_by"], [])  # Set A is a reference, not ranked
        for s in r["sets"][1:]:
            self.assertTrue(s["explanation"])
        self.assertTrue(r["human_review_required"])
        self.assertIn("goal_protection", r["comparison"]["objectives"])


if __name__ == "__main__":
    unittest.main()
