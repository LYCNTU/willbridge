"""STEP 4 v1.2 tests: product Set generation, constraints, replanning, monthly cash flow, Zhang case."""
import copy
import json
import unittest

from tests.test_insurance_analysis import DOC, LTC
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


def recheck(s, case, scenario=None):
    ctx = ps._context(copy.deepcopy(case), scenario, None)
    return {"checks": ps.check_set(s, case, ctx, s["metrics"])}


def single_case(**over):
    """A single client without children: deposits, stocks, a retirement goal."""
    c = {"case_id": "single_test", "as_of": "2026-10-31", "assumptions": {"inflation": 0.02},
         "members": [{"id": "me", "age": 60, "role": "client"}],
         "assets": [{"id": "dep", "owner": "me", "class": "demand_deposit", "amount_twd": 8_000_000},
                    {"id": "td", "owner": "me", "class": "time_deposit", "amount_twd": 6_000_000, "available_month": 3},
                    {"id": "stk", "owner": "me", "class": "stock", "amount_twd": 20_000_000},
                    {"id": "home", "owner": "me", "class": "real_estate_self", "amount_twd": 30_000_000}],
         "income_annual": [{"id": "salary", "type": "salary_bonus", "amount_twd": 1_500_000, "reliable": True,
                            "ends_at_retirement": True}],
         "expenses_annual": [{"id": "living", "amount_twd": 1_200_000}],
         "goals": [{"id": "retire", "type": "retirement_income", "annual_twd": 1_200_000, "start_age": 65,
                    "years": 25, "flexibility": "hard"},
                   {"id": "care", "type": "care_reserve", "flexibility": "hard"},
                   {"id": "estate", "type": "estate_tax_liquidity", "flexibility": "soft"}],
         "risk_profile": {"tolerance": None, "kyc_verified": False},
         "preferences": {"keep_home": True, "insurance_willingness": "unknown", "trust_willingness": "yes"},
         "capacity": {"me": {"status": "capable", "basis": "confirmed_by_advisor"}},
         "insurance_eligibility": {"me": {"status": "unknown"}},
         "existing_policies": [], "insurance_quotes": [],
         "simulation_overlays": [{"id": "care_y10", "label": "模擬假設：第 11 年起居家照護", "not_in_handout": True,
                                  "member": "me", "capacity_now": "capable",
                                  "care_phases": [{"phase_id": "healthy", "months": 120, "gross_care_monthly": 0,
                                                   "facts": {"basis": "scenario_assumption"}},
                                                  {"phase_id": "home", "months": 60,
                                                   "care_cost_items": [{"id": "migrant_wage_total", "quantity": 1},
                                                                       {"id": "migrant_employment_fee", "quantity": 1}],
                                                   "facts": {"basis": "scenario_assumption", "cdr": 2}}]}]}
    c.update(over)
    return c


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
        self.assertEqual(c["planning_value_twd"], 1_500_000)

    def test_expense_total_mismatch(self):
        t = next(i for i in self.issues if i["code"] == "total_mismatch" and i["field"] == "expenses_twd")
        self.assertIn("12,300,000", t["detail"])
        self.assertIn("與報表一致", t["detail"])

    def test_missing_inputs_flagged(self):
        for code in ("kyc_missing", "policy_details_missing", "insurability_unknown", "insurance_willingness_unconfirmed",
                     "capacity_assumed", "compliance_question", "taxable_value_unknown", "single_source",
                     "maturity_unknown", "trust_willingness", "goal_amount_missing", "asset_derived_income"):
            self.assertIn(code, self.codes)
        self.assertEqual(self.codes.count("insurability_unknown"), 2)

    def test_owner_and_currency_kept(self):
        self.assertEqual({a["owner"] for a in ZHANG["assets"]}, {"mr", "mrs"})
        usd = [a for a in ZHANG["assets"] if a.get("currency") == "USD"]
        self.assertTrue(usd and all(a["amount_ccy"] * a["fx_to_twd"] == a["amount_twd"] for a in usd))

    def test_simulation_overlays_marked(self):
        for o in ZHANG["simulation_overlays"]:
            self.assertTrue(o["not_in_handout"])
            self.assertTrue(o["label"].startswith(("模擬假設", "壓力測試假設")))
        self.assertIn("照護情境為模擬假設，非講義原始資料。", plan("sim_mr_dementia_at_70")["warnings"])
        self.assertNotIn("照護情境為模擬假設，非講義原始資料。", plan()["warnings"])

    def test_sources_labelled(self):
        n = plan("sim_mr_dementia_at_70")["needs"]
        self.assertEqual(n["retirement"][0]["value_basis"], "today_value_assumed")
        self.assertIn("P.61", n["retirement"][0]["source"])
        self.assertIn("care_costs_tw.json", n["care"]["cost_basis"])


class MonthlyCashflowTests(unittest.TestCase):
    """P0-1: month-by-month cash flow over the full horizon, not a fixed maximum monthly amount."""

    def test_thirty_year_horizon_retirement_after_five_years(self):
        n = plan("sim_mr_dementia_at_70")["needs"]
        self.assertEqual(n["horizon_months"], 360)                 # age 60 to 90
        ret = n["monthly"]["retirement"]
        self.assertTrue(all(x == 0 for x in ret[:60]))             # retirement starts at 65
        self.assertGreater(ret[60], 0)
        self.assertGreater(ret[359], ret[60])                      # inflated to the last month
        self.assertEqual(len(n["timeline"]["years"]), 30)
        self.assertEqual(plan("sim_mr_dementia_at_70")["sets"][0]["metrics"]["monthly_simulation"]["months"], 360)

    def test_care_starts_in_year_eleven(self):
        n = plan("sim_mr_dementia_at_70_upper")["needs"]
        care = n["monthly"]["care"]
        self.assertTrue(all(x == 0 for x in care[:120]))
        self.assertEqual(care[120], 100_000)
        self.assertEqual(care[240], 120_000)
        # v1.2: the scenario ends at 85; undefined months are not "no care" -> last phase carried, flagged
        self.assertTrue(all(x == 120_000 for x in care[300:]))
        self.assertEqual(n["care"]["coverage"]["status"], "incomplete_requires_confirmation")
        self.assertTrue(any("未定義" in x for x in n["assumption_notes"]))

    def test_monthly_simulation_differs_from_fixed_stress(self):
        s = sset(plan("sim_mr_dementia_at_70_upper"), "C")
        m = s["metrics"]
        self.assertEqual(m["monthly_simulation"]["mode"], "monthly_cashflow")
        self.assertEqual(m["fixed_monthly_stress"]["mode"], "fixed_monthly_stress_test")
        self.assertIn("不是逐月情境模擬", m["fixed_monthly_stress"]["note"])
        # the stress test uses the highest care month from today; the monthly series starts at 0
        self.assertEqual(m["fixed_monthly_stress"]["monthly_twd"] - plan("sim_mr_dementia_at_70_upper")["needs"]["monthly"]["retirement"][60], 120_000)

    def test_monthly_mc_reuses_engine_rng_and_assumptions(self):
        s = sset(plan("sim_mr_dementia_at_70"), "C")
        mi = s["metrics"]["mc_inputs"]
        self.assertEqual(mi["assumptions"]["seed"], DEFAULT_ASSUMPTIONS["seed"])
        self.assertEqual(mi["assumptions"]["fund_return"], DEFAULT_ASSUMPTIONS["fund_return"])
        a = {**DEFAULT_ASSUMPTIONS, "sims": 500}
        flows = plan("sim_mr_dementia_at_70")["needs"]["monthly"]["total"]
        r = ps.simulate_cashflow(mi["cash_twd"], mi["fund_twd"], flows, a)
        self.assertEqual(r["success_prob"], s["metrics"]["plan_success_prob"])

    def test_constant_series_matches_original_engine_logic(self):
        a = {**DEFAULT_ASSUMPTIONS, "sims": 200, "care_inflation": 0.0}
        r1 = ps.simulate_cashflow(3_000_000, 2_000_000, [50_000] * 120, a)
        r2 = simulate_trust(3_000_000, 2_000_000, 50_000, {**a, "horizon_years": 10}, 10)
        self.assertEqual(r1["success_prob"], r2["success_prob"])

    def test_components_separated_and_no_double_count(self):
        n = plan("sim_mr_dementia_at_70")["needs"]
        m = n["monthly"]
        for i in (0, 60, 130, 250):
            self.assertEqual(m["total"][i], m["committed"][i] + m["retirement"][i] + m["education"][i] + m["care"][i])
        self.assertTrue(all(x == 0 for x in m["committed"]))       # salaries cover pre-retirement spending
        self.assertTrue(all(x == 0 for x in m["committed"][60:]))  # retirement goal replaces living cost
        det = sset(plan("sim_mr_dementia_at_70"), "A")["metrics"]["deterministic"]["years"][0]
        for k in ("committed_twd", "retirement_twd", "education_twd", "care_twd", "asset_return_twd"):
            self.assertIn(k, det)

    def test_interest_income_not_counted_twice(self):
        n = plan()["needs"]
        self.assertEqual(n["reliable_non_asset_income_twd"], 30_000_000 + 10_000_000 + 2_000_000)

    def test_step3_insurance_not_added_again(self):
        ov = next(o for o in ZHANG["simulation_overlays"] if o["id"] == "sim_mr_dementia_at_70_upper")
        g = ins.analyze_coverage_gap([], copy.deepcopy(ov["care_phases"]))
        care = plan("sim_mr_dementia_at_70_upper")["needs"]["care"]
        self.assertEqual(care["monthly_net_cash_need_twd"], [r["net_cash_need_twd"] for r in g["baseline"]["monthly_cashflow"]])
        self.assertEqual(care["reserve_twd"], 120 * 100_000 + 60 * 120_000)

    def test_care_costs_database_used(self):
        care = plan("sim_mr_dementia_at_70")["needs"]["care"]
        self.assertEqual(care["phases_gross_twd"]["moderate_70_80"], 26_000)   # migrant wage + employment fee
        self.assertEqual(care["phases_gross_twd"]["facility_80_85"], 43_000)   # nursing home double room
        self.assertEqual(care["reserve_twd"], 120 * 26_000 + 60 * 43_000)

    def test_scenario_living_cost_not_added(self):
        case = copy.deepcopy(ZHANG)
        next(o for o in case["simulation_overlays"] if o["id"] == "sim_mr_dementia_at_70_upper"
             )["care_phases"][1]["living_monthly"] = 30_000
        n = ps.assess_needs(case, scenario_id="sim_mr_dementia_at_70_upper")
        self.assertEqual(n["monthly"]["care"][120], 100_000)
        self.assertTrue(any("不併入" in x for x in n["assumption_notes"]))

    def test_early_shortfall_later_insurance_uses_peak(self):
        pol = copy.deepcopy(LTC)
        pol["benefits"] = [pol["benefits"][0]]
        pol["benefits"][0]["claim"] = {"status": "approved", "next_payment_month": 10, "approved_amount_twd": 300_000}
        case = single_case(existing_policies=[pol])
        case["simulation_overlays"] = [{"id": "now", "label": "模擬假設", "not_in_handout": True, "member": "me",
                                        "care_phases": [{"phase_id": "a", "months": 24, "gross_care_monthly": 50_000,
                                                         "facts": DOC}]}]
        n = ps.assess_needs(case, scenario_id="now")
        self.assertEqual(n["care"]["first_12m_sum_twd"], 12 * 50_000 - 300_000)
        self.assertEqual(n["care"]["first_12m_peak_twd"], 9 * 50_000)       # month 9, before the lump arrives
        self.assertGreaterEqual(n["hard_liquidity_twd"], 9 * 50_000)


class SetGenerationTests(unittest.TestCase):

    def test_five_sets_and_four_layers(self):
        r = plan("sim_mr_dementia_at_70")
        self.assertEqual([s["set_id"] for s in r["sets"]], list("ABCDE"))
        for s in r["sets"]:
            for layer in ("asset_allocation", "insurance_coverage", "trust_structure", "estate_planning"):
                self.assertIn(layer, s)
        self.assertEqual(r["outcome"], "feasible_sets_available")

    def test_set_a_no_trades(self):
        a = sset(plan("sim_mr_dementia_at_70"), "A")
        self.assertTrue(a["is_baseline"])
        self.assertEqual(a["asset_allocation"]["moves"], [])
        self.assertEqual(a["trust_structure"]["trusts"], [])
        self.assertEqual(a["insurance_coverage"]["new_proposals"], [])
        got = {h["holding_id"]: h["amount_twd"] for h in a["asset_allocation"]["holdings"]}
        self.assertEqual(got, {x["id"]: x["amount_twd"] for x in ZHANG["assets"]})

    def test_set_a_is_judged_for_feasibility(self):
        r = plan(directions=["A"])
        self.assertEqual(r["outcome"], "feasible_sets_available")
        self.assertEqual(r["feasible_sets"], ["A"])
        a = sset(plan("sim_mr_dementia_at_70_upper"), "A")
        self.assertEqual(a["status"], "feasible")                    # existing deposits cover both hard goals
        self.assertTrue(any("配偶" in n for n in a["notes"]))        # partly from the spouse's deposits, flagged

    def test_set_a_only_feasible(self):
        case = single_case(capacity={"me": {"status": "unknown"}})
        for a in case["assets"]:
            a["amount_twd"] = {"dep": 2_000_000, "td": 1_000_000, "stk": 40_000_000}.get(a["id"], a["amount_twd"])
        case["goals"].append({"id": "edu", "type": "education", "beneficiary": "niece", "annual_twd": 200_000,
                              "years": 5, "flexibility": "hard"})
        case["members"].append({"id": "niece", "age": 15, "role": "dependent"})
        r = plan("care_y10", case=case)
        self.assertEqual(r["feasible_sets"], ["A"])
        self.assertEqual(r["candidates"], ["A"])
        for s in r["sets"][1:]:
            self.assertIn("capacity", [c["code"] for c in s["conflicts"]])

    def test_conservation_trusts_not_additive(self):
        for sc in (None, "sim_mr_dementia_at_70", "sim_mr_diagnosed_now"):
            for s in plan(sc)["sets"]:
                hs = {h["holding_id"]: h for h in s["asset_allocation"]["holdings"]}
                self.assertEqual(sum(h["amount_twd"] for h in hs.values()), TOTAL, (sc, s["set_id"]))
                for c in ("conservation", "cross_goal_reuse", "ownership"):
                    self.assertTrue(check(s, c)["ok"], (sc, s["set_id"], c))
                for t in s["trust_structure"]["trusts"]:
                    if t["amount_twd"] is not None:
                        self.assertLessEqual(t["amount_twd"], sum(f["amount_twd"] for f in t["funded_from"]))

    def test_conservation_check_catches_double_count(self):
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        t = next(t for t in s["trust_structure"]["trusts"] if t["amount_twd"])
        t["amount_twd"] += 1
        self.assertFalse(check(recheck(s, ZHANG, "sim_mr_dementia_at_70"), "conservation")["ok"])

    def test_same_asset_reused_by_several_goals(self):
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        ems = s["asset_allocation"]["earmarks"]
        hid = ems[0]["funded_by"][0]["holding_id"]
        amount = next(h["amount_twd"] for h in s["asset_allocation"]["holdings"] if h["holding_id"] == hid)
        ems.append({"goal_id": "extra", "purpose": "education", "required_twd": amount, "amount_twd": amount,
                    "vehicle": "test", "funded_by": [{"holding_id": hid, "amount_twd": amount}], "fully_funded": True})
        c = check(recheck(s, ZHANG, "sim_mr_dementia_at_70"), "cross_goal_reuse")
        self.assertFalse(c["ok"])
        self.assertIn(hid, c["detail"])
        s2 = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        t = copy.deepcopy(next(t for t in s2["trust_structure"]["trusts"] if t["purpose"] == "care"))
        t["trust_id"] = "T-copy"
        s2["trust_structure"]["trusts"].append(t)                  # same holdings in two trusts
        self.assertFalse(check(recheck(s2, ZHANG, "sim_mr_dementia_at_70"), "cross_goal_reuse")["ok"])

    def test_trust_settlor_must_own_assets(self):
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        t = next(t for t in s["trust_structure"]["trusts"] if t["purpose"] == "care")
        t["settlor"] = ["mrs"]
        self.assertFalse(check(recheck(s, ZHANG, "sim_mr_dementia_at_70"), "ownership")["ok"])

    def test_sets_depend_on_client_conditions(self):
        c = sset(plan("sim_mr_dementia_at_70"), "C")
        self.assertTrue(any(t["trust_id"].startswith("T-re-") for t in c["trust_structure"]["trusts"]))
        no_rental = copy.deepcopy(ZHANG)
        next(a for a in no_rental["assets"] if a["class"] == "real_estate_invest")["class"] = "real_estate_self"
        c2 = sset(plan("sim_mr_dementia_at_70", case=no_rental), "C")
        self.assertFalse(any(t["trust_id"].startswith("T-re-") for t in c2["trust_structure"]["trusts"]))
        self.assertLessEqual(sset(plan(), "D")["metrics"]["weighted_risk"], 2.5)

    def test_single_client_without_children(self):
        r = plan("care_y10", case=single_case())
        self.assertEqual(r["outcome"], "feasible_sets_available")
        for s in r["sets"]:
            trusts = s["trust_structure"]["trusts"]
            self.assertFalse([t for t in trusts if t["purpose"] in ("education", "asset_protection")])
            self.assertFalse([e for e in s["asset_allocation"]["earmarks"] if e["purpose"] in ("education", "estate_tax")])
            self.assertFalse([a for a in s["estate_planning"]["actions"] if a["type"] == "estate_action"])
        e = sset(r, "E")
        self.assertTrue(any("無配偶" in n for n in e["notes"]))
        self.assertEqual(e["metrics"]["estate_tax_liquidity_coverage"], 0.0)
        self.assertFalse(e["metrics"]["estate"][0]["notes"] is None)

    def test_multiple_goals_of_same_type(self):
        case = copy.deepcopy(ZHANG)
        case["members"].append({"id": "granddaughter", "age": 1, "role": "dependent"})
        case["goals"].append({"id": "granddaughter_education", "type": "education", "beneficiary": "granddaughter",
                              "annual_twd": 800_000, "until_age": 22, "flexibility": "hard"})
        r = plan("sim_mr_dementia_at_70", case=case)
        self.assertEqual(len(r["needs"]["education"]), 2)
        c = sset(r, "C")
        goals = {e["goal_id"] for e in c["asset_allocation"]["earmarks"]}
        self.assertTrue({"grandson_education", "granddaughter_education"} <= goals)
        ben = {tuple(t["beneficiary"]) for t in c["trust_structure"]["trusts"] if t["purpose"] == "education"}
        self.assertEqual(ben, {("grandson",), ("granddaughter",)})
        self.assertEqual(r["needs"]["monthly"]["education"][0],
                         round(1_500_000 / 12) + round(800_000 / 12))

    def test_no_care_scenario_trust_not_quantified(self):
        t = next(t for t in sset(plan(), "C")["trust_structure"]["trusts"] if t["trust_id"] == "T-ltc_trust")
        self.assertIsNone(t["amount_twd"])
        self.assertEqual(t["status"], "requires_care_scenario")

    def test_deterministic(self):
        a = ps.plan_product_sets(copy.deepcopy(ZHANG), scenario_id="sim_mr_dementia_at_70")
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(plan("sim_mr_dementia_at_70"), sort_keys=True))


class TrustPreferenceTests(unittest.TestCase):
    """P0-2: an explicit refusal is a constraint; interest or unknown is not consent."""

    def test_refusal_generates_no_trust(self):
        case = copy.deepcopy(ZHANG)
        case["preferences"]["trust_willingness"] = "no"
        r = plan("sim_mr_dementia_at_70", case=case)
        for s in r["sets"]:
            self.assertEqual(s["trust_structure"]["trusts"], [], s["set_id"])
            self.assertTrue(check(s, "trust_preference")["ok"])
        c = sset(r, "C")
        self.assertEqual(c["status"], "feasible")
        care = next(e for e in c["asset_allocation"]["earmarks"] if e["purpose"] == "care")
        self.assertTrue(care["fully_funded"])
        self.assertIn("拒絕信託", care["vehicle"])
        self.assertEqual(c["metrics"]["goal_protection"], 0.0)
        self.assertFalse(check(c, "asset_protection_unmet")["ok"])
        self.assertTrue(any("無法達到信託的財產隔離" in n for n in c["notes"]))

    def test_check_rejects_trust_when_refused(self):
        case = copy.deepcopy(ZHANG)
        case["preferences"]["trust_willingness"] = "no"
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))   # a set built while trusts were allowed
        self.assertFalse(check(recheck(s, case, "sim_mr_dementia_at_70"), "trust_preference")["ok"])

    def test_interested_or_unknown_is_not_consent(self):
        for pref in ("interested", "unknown"):
            case = copy.deepcopy(ZHANG)
            case["preferences"]["trust_willingness"] = pref
            c = sset(plan("sim_mr_dementia_at_70", case=case), "C")
            st = {t["status"] for t in c["trust_structure"]["trusts"] if t["amount_twd"] is not None}
            self.assertEqual(st, {"pending_client_consent"})
            self.assertEqual(c["metrics"]["goal_protection_consented"], 0.0)
            self.assertFalse(check(c, "willingness_unknown")["ok"])

    def test_yes_gives_proposal_for_review(self):
        case = copy.deepcopy(ZHANG)
        case["preferences"]["trust_willingness"] = "yes"
        c = sset(plan("sim_mr_dementia_at_70", case=case), "C")
        self.assertIn("proposal", {t["status"] for t in c["trust_structure"]["trusts"]})
        self.assertEqual(c["metrics"]["goal_protection_consented"], 1.0)


class ConstraintTests(unittest.TestCase):

    def test_insurability_unknown_not_counted(self):
        for s in plan("sim_mr_dementia_at_70")["sets"]:
            for p in s["insurance_coverage"]["new_proposals"]:
                self.assertFalse(p["counted"])
                self.assertEqual(p["premium_status"], "requires_quote")
            for e in s["metrics"]["estate"]:
                self.assertEqual(e["insurance_to_heirs_twd"], 0)

    def test_underwritten_without_quote_not_counted(self):
        case = copy.deepcopy(ZHANG)
        case["insurance_eligibility"] = {"mr": {"status": "underwritten"}, "mrs": {"status": "underwritten"}}
        case["preferences"]["insurance_willingness"] = "yes"
        e = sset(plan(case=case), "E")
        props = e["insurance_coverage"]["new_proposals"]
        self.assertTrue(props and not any(p["counted"] for p in props))
        self.assertTrue(all(p["stages"]["quote"] == "requires_quote" for p in props))
        self.assertTrue(all(x["insurance_to_heirs_twd"] == 0 for x in e["metrics"]["estate"]))
        self.assertIn("新保單保費待報價", e["metrics"]["cost_unknown_items"])

    def test_quoted_policy_counted_with_premium(self):
        case = copy.deepcopy(ZHANG)
        case["insurance_eligibility"] = {"mr": {"status": "underwritten"}, "mrs": {"status": "preliminary"}}
        case["preferences"]["insurance_willingness"] = "yes"
        case["insurance_quotes"] = [{"insured": "mr", "purpose": "estate_tax", "label": "測試終身壽險（虛構報價）",
                                     "sum_assured_twd": 60_000_000, "premium_annual_twd": 3_000_000, "premium_years": 10}]
        e = sset(plan(case=case), "E")
        mr = next(p for p in e["insurance_coverage"]["new_proposals"] if p["insured"] == "mr")
        mrs = next(p for p in e["insurance_coverage"]["new_proposals"] if p["insured"] == "mrs")
        self.assertTrue(mr["counted"])
        self.assertFalse(mrs["counted"])                           # preliminary is not underwriting
        self.assertEqual(e["metrics"]["mc_inputs"]["premiums_total_twd"], 120 * 250_000)
        self.assertGreaterEqual(e["metrics"]["annual_cost_known_twd"], 3_000_000)
        mr_tax = next(x for x in e["metrics"]["estate"] if x["member"] == "mr")
        self.assertEqual(mr_tax["insurance_to_heirs_twd"], 60_000_000)
        self.assertTrue(check(e, "insurance_eligibility")["ok"])

    def test_kyc_missing_deposits_only(self):
        cl = ps.load_rules()["asset_classes"]
        for s in plan("sim_mr_dementia_at_70")["sets"]:
            self.assertFalse([h for h in s["asset_allocation"]["holdings"] if h["new"] and cl[h["class"]]["kyc_required"]])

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
                    self.assertEqual(t["status"], "cannot_be_signed_by_settlor")
            self.assertTrue(check(s, "capacity")["ok"])
        care = next(e for e in sset(r, "C")["asset_allocation"]["earmarks"] if e["purpose"] == "care")
        self.assertTrue(care["fully_funded"])

    def test_capacity_unknown_blocks_execution(self):
        r = plan("care_y10", case=single_case(capacity={"me": {"status": "unknown"}}))
        c = sset(r, "C")
        self.assertIn("requires_capacity_confirmation", {t["status"] for t in c["trust_structure"]["trusts"]})
        self.assertFalse(check(c, "capacity")["ok"])
        self.assertIn("capacity_unknown", [i["code"] for i in r["data_issues"]])

    def test_catalog_only(self):
        names = ps._catalog_names()
        for s in plan("sim_mr_dementia_at_70")["sets"]:
            for t in s["trust_structure"]["trusts"]:
                if t["catalog_match"]:
                    self.assertIn(t["catalog_match"], names)
        s = copy.deepcopy(sset(plan("sim_mr_dementia_at_70"), "C"))
        s["trust_structure"]["trusts"][0]["catalog_match"] = "不存在的華南信託商品"
        self.assertFalse(check(recheck(s, ZHANG, "sim_mr_dementia_at_70"), "catalog_only")["ok"])

    def test_keep_home_never_used(self):
        for s in plan("care_y10", case=single_case())["sets"]:
            self.assertFalse([m for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"])


class LiquidityTests(unittest.TestCase):
    """P1-1/2: maturity, redemption and FX limits; 12-month need is the cumulative peak."""

    def test_locked_deposit_not_counted_and_replanned(self):
        case = single_case()
        for a in case["assets"]:
            if a["id"] == "dep":
                a["amount_twd"] = 500_000
            if a["id"] == "td":
                a["available_month"] = 24                          # locked beyond 12 months
            if a["id"] == "stk":
                a["amount_twd"] = 60_000_000
        case["income_annual"] = []
        r = plan("care_y10", case=case)
        a = sset(r, "A")
        self.assertEqual(a["status"], "infeasible")
        self.assertIn("liquidity_committed_12m", [c["code"] for c in a["conflicts"]])
        self.assertTrue(any("第 24 個月才到期" in x for x in a["metrics"]["liquidity_restrictions"]))
        b = sset(r, "B")
        self.assertEqual(b["status"], "feasible")
        self.assertTrue(check(b, "liquidity_committed_12m")["ok"])

    def test_fx_and_bond_haircuts(self):
        m = sset(plan(), "A")["metrics"]
        bond = next(a for a in ZHANG["assets"] if a["id"] == "mrs_usd_bond")
        fx = next(a for a in ZHANG["assets"] if a["id"] == "mrs_usd_td")
        dep = sum(a["amount_twd"] for a in ZHANG["assets"] if a["class"] in ("demand_deposit", "time_deposit"))
        self.assertEqual(m["available_12m_twd"], dep + fx["amount_twd"] - round(fx["amount_twd"] * 0.05)
                         + bond["amount_twd"] - round(bond["amount_twd"] * 0.10))
        self.assertTrue(any("到期日未知" in x for x in m["liquidity_restrictions"]))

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


class EngineReuseTests(unittest.TestCase):

    def test_retirement_pv_uses_planning(self):
        n = plan()["needs"]
        rate = (DEFAULT_ASSUMPTIONS["fund_return"] + DEFAULT_ASSUMPTIONS["cash_return"]) / 2
        at_ret = care_fund_requirement(3_000_000 / 12 * 1.02 ** 5, 25, 0.02, rate)
        self.assertEqual(n["retirement"][0]["pv_today_twd"], round(at_ret / (1 + rate) ** 5))

    def test_fixed_stress_uses_simulate_trust(self):
        s = sset(plan("sim_mr_dementia_at_70"), "C")
        mi, fs = s["metrics"]["mc_inputs"], s["metrics"]["fixed_monthly_stress"]
        a = {**DEFAULT_ASSUMPTIONS, "care_inflation": 0.02, "sims": 500}
        r = simulate_trust(mi["cash_twd"], mi["fund_twd"], fs["monthly_twd"], a, fs["years"])
        self.assertEqual(r["success_prob"], s["metrics"]["fixed_stress_success_prob"])

    def test_estate_tax_source(self):
        r = plan()
        self.assertEqual(sset(r, "A")["metrics"]["estate_tax_liquidity_coverage"], 0.0)
        self.assertEqual(sset(r, "E")["metrics"]["estate_tax_liquidity_coverage"], 1.0)


class InfeasibleTests(unittest.TestCase):

    def test_no_feasible_solution_detected(self):
        case = copy.deepcopy(ZHANG)
        case["assets"] = [{"id": "dep", "owner": "mr", "class": "demand_deposit", "amount_twd": 1_000_000},
                          {"id": "home", "owner": "mr", "class": "real_estate_self", "amount_twd": 20_000_000}]
        case["income_annual"] = [{"id": "pension", "amount_twd": 600_000, "reliable": True}]
        case["reported_totals"] = {}
        r = plan("sim_mr_dementia_at_70", case=case)
        self.assertEqual(r["outcome"], "no_feasible_set")
        self.assertTrue(all(s["status"] == "infeasible" for s in r["sets"]))
        codes = r["no_solution_reason"]["conflicting_constraints"]
        self.assertIn("hard_goals_funded", codes)
        self.assertIn("A", codes["hard_goals_funded"])
        for s in r["sets"]:
            self.assertFalse([m for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"])


class InterfaceTests(unittest.TestCase):

    def test_tool_specs_format(self):
        self.assertEqual([t["toolSpec"]["name"] for t in ps.TOOL_SPECS], ["product_sets_plan", "product_sets_data_issues"])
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
        r = plan(params={"emergency_months": 3, "plan_end_age": 95})
        self.assertEqual(r["needs"]["emergency_reserve_twd"], 3 * r["needs"]["monthly_expense_twd"])
        self.assertEqual(r["needs"]["horizon_months"], 420)

    def test_validation(self):
        for mutate in (lambda c: c["assets"][0].update(owner="stranger"),
                       lambda c: next(a for a in c["assets"] if a.get("amount_ccy")).update(amount_twd=1),
                       lambda c: c["preferences"].update(trust_willingness="maybe"),
                       lambda c: c["goals"].append({"id": "x", "type": "education", "beneficiary": "nobody"}),
                       lambda c: c["members"].__setitem__(0, {**c["members"][0], "role": "other"}) or
                       c["members"].__setitem__(1, {**c["members"][1], "role": "other"})):
            bad = copy.deepcopy(ZHANG)
            mutate(bad)
            with self.assertRaises(ValueError):
                ps.validate_case(bad)

    def test_comparison_and_cost_completeness(self):
        r = plan("sim_mr_dementia_at_70")
        table = r["comparison"]["table"]
        self.assertEqual(len(table), 5)
        self.assertTrue(table[0]["is_baseline"])
        for row in table:
            if not row["cost_complete"]:
                self.assertEqual(row["dominated_by"], [])           # no dominance claim with unknown costs
                self.assertIn("cost_incomplete", row["soft_warnings"])
        self.assertTrue(any("equity_etf 內扣費率待揭露" in x for x in sset(r, "A")["metrics"]["cost_unknown_items"]))
        self.assertIn("模型風險分數", sset(r, "A")["metrics"]["weighted_risk_note"])
        for s in r["sets"]:
            self.assertTrue(s["explanation"])
        self.assertTrue(r["human_review_required"])


# ---------------------------------------------------------------- v1.2 regression tests
def td_only_case(**over):
    """Review case: one 10,000,000 time deposit usable from month 12, no cash, no income,
    retirement from 60 at 1,200,000 a year."""
    c = single_case()
    c["assets"] = [{"id": "td", "owner": "me", "class": "time_deposit", "amount_twd": 10_000_000, "available_month": 12}]
    c["income_annual"], c["expenses_annual"] = [], []
    c["goals"] = [{"id": "retire", "type": "retirement_income", "annual_twd": 1_200_000, "start_age": 60,
                   "years": 30, "flexibility": "hard"}]
    c.update(over)
    return c


class AvailabilityTests(unittest.TestCase):
    """v1.2 item 1: an asset is not spendable before the month it becomes available."""

    def test_review_case_td_month_12_is_infeasible(self):
        r = plan(None, case=td_only_case(), directions=("A",))
        a = sset(r, "A")
        self.assertEqual(r["needs"]["monthly"]["total"][0], 100_000)
        self.assertEqual(a["status"], "infeasible")
        self.assertEqual(a["metrics"]["plan_success_prob"], 0.0)
        self.assertEqual(a["metrics"]["mc_inputs"]["cash_twd"], 0)
        rel = a["metrics"]["mc_inputs"]["locked_releases"]
        self.assertEqual([(x["holding_id"], x["available_month"], x["early_net"]) for x in rel], [("td", 12, None)])
        self.assertEqual(a["metrics"]["deterministic"]["depleted_month"], 1)
        liq = check(a, "liquidity_committed_12m")
        self.assertFalse(liq["ok"])
        self.assertEqual(a["metrics"]["liquidity_by_month"][0]["usable_twd"], 0)
        self.assertEqual(a["metrics"]["liquidity_by_month"][11]["usable_twd"], 10_000_000)

    def test_locked_asset_released_at_maturity(self):
        case = td_only_case()
        case["assets"].append({"id": "dep", "owner": "me", "class": "demand_deposit", "amount_twd": 1_500_000})
        case["goals"][0]["years"] = 5
        a = sset(plan(None, case=case, directions=("A",)), "A")
        self.assertEqual(a["metrics"]["mc_inputs"]["cash_twd"], 1_500_000)
        self.assertEqual(a["status"], "feasible")
        self.assertEqual(a["metrics"]["plan_success_prob"], 1.0)
        self.assertEqual(a["metrics"]["deterministic"]["years"][0]["released_locked_twd"], 10_000_000)
        self.assertTrue(check(a, "liquidity_committed_12m")["ok"])

    def test_early_redemption_with_stated_cost(self):
        case = td_only_case()
        case["goals"][0]["years"] = 5
        case["assets"][0]["early_redemption"] = {"allowed": True, "cost_rate": 0.01, "source": "客戶定存條件（測試）"}
        a = sset(plan(None, case=case, directions=("A",)), "A")
        self.assertEqual(a["metrics"]["mc_inputs"]["locked_releases"][0]["early_net"], 9_900_000)
        self.assertEqual(a["status"], "feasible")
        self.assertEqual(a["metrics"]["monthly_simulation"]["early_redemption_used_share"], 1.0)
        self.assertEqual(a["metrics"]["deterministic"]["early_redeemed"], ["td"])
        self.assertEqual(a["metrics"]["liquidity_by_month"][0]["usable_twd"], 9_900_000)
        self.assertTrue(any("提前解約" in x for x in a["metrics"]["cost_unknown_items"]))

    def test_early_redemption_terms_unknown_not_used(self):
        for er in ({"allowed": True}, {"allowed": "unknown"}, {"allowed": False, "cost_rate": 0.01}):
            case = td_only_case()
            case["goals"][0]["years"] = 5
            case["assets"][0]["early_redemption"] = er
            a = sset(plan(None, case=case, directions=("A",)), "A")
            self.assertEqual(a["status"], "infeasible", er)
            self.assertEqual(a["metrics"]["plan_success_prob"], 0.0)
        codes = [i["code"] for i in ps.detect_data_issues(td_only_case(assets=[
            {"id": "td", "owner": "me", "class": "time_deposit", "amount_twd": 1, "available_month": 6,
             "early_redemption": {"allowed": "unknown"}}]))]
        self.assertIn("early_redemption_terms_unknown", codes)

    def test_generator_does_not_sell_locked_holdings(self):
        case = single_case()
        case["assets"].append({"id": "locked_fund", "owner": "me", "class": "equity_fund", "amount_twd": 5_000_000,
                               "available_month": 36})
        for s_ in plan("care_y10", case=case)["sets"]:
            self.assertNotIn("locked_fund", [m["from"] for m in s_["asset_allocation"]["moves"]])

    def test_invalid_early_redemption_rejected(self):
        case = td_only_case()
        case["assets"][0]["early_redemption"] = {"allowed": True, "cost_rate": 1.5}
        with self.assertRaises(ValueError):
            ps.validate_case(case)


class CareHorizonTests(unittest.TestCase):
    """v1.2 item 2: full-horizon care scenario, undefined months flagged, care-cost growth stress."""

    def test_full_scenario_to_90(self):
        r = plan("sim_mr_dementia_at_70_to_90")
        care = r["needs"]["care"]
        self.assertTrue(care["not_in_handout"])
        self.assertIn("模擬假設", care["label"])
        self.assertEqual(care["coverage"]["status"], "complete")
        self.assertEqual(r["care_scenario_status"], "complete")
        self.assertEqual(r["needs"]["monthly"]["care"][359], 43_000)
        self.assertEqual(care["reserve_twd"], 120 * 26_000 + 120 * 43_000)
        self.assertNotIn("care_scenario_complete", r["comparison"]["table"][0]["soft_warnings"])

    def test_original_scenario_kept_and_flagged(self):
        r = plan("sim_mr_dementia_at_70")
        cov = r["needs"]["care"]["coverage"]
        self.assertEqual((cov["defined_months"], cov["undefined_months"]), (300, 60))
        self.assertEqual(r["care_scenario_status"], "incomplete_requires_confirmation")
        self.assertTrue(all(x == 43_000 for x in r["needs"]["monthly"]["care"][300:]))
        self.assertIn("care_scenario_complete", r["comparison"]["table"][0]["soft_warnings"])
        self.assertTrue(any("未定義" in w for w in r["warnings"]))
        z = ps.assess_needs(copy.deepcopy(ZHANG), scenario_id="sim_mr_dementia_at_70",
                            params={"undefined_care_policy": "zero_for_comparison"})
        self.assertTrue(all(x == 0 for x in z["monthly"]["care"][300:]))
        self.assertEqual(z["care"]["coverage"]["status"], "incomplete_requires_confirmation")
        with self.assertRaises(ValueError):
            ps.assess_needs(copy.deepcopy(ZHANG), scenario_id="sim_mr_dementia_at_70",
                            params={"undefined_care_policy": "ignore"})

    def test_care_growth_applies_to_gross_not_fixed_benefits(self):
        pol = copy.deepcopy(LTC)
        pol["benefits"] = [pol["benefits"][0]]
        pol["benefits"][0]["claim"] = {"status": "approved", "next_payment_month": 10, "approved_amount_twd": 300_000}
        case = single_case(existing_policies=[pol])
        case["simulation_overlays"] = [{"id": "now", "label": "模擬假設", "not_in_handout": True, "member": "me",
                                        "care_phases": [{"phase_id": "a", "months": 360, "gross_care_monthly": 50_000,
                                                         "facts": DOC}]}]
        base = ps.assess_needs(case, scenario_id="now")["monthly"]["care"]
        grown = ps.assess_needs(case, scenario_id="now", params={"care_cost_growth": 0.03})["monthly"]["care"]
        self.assertEqual(base[9], 50_000 - 300_000)                 # lump benefit in month 10
        for m in (9, 120, 359):                                     # only the 50,000 gross grows
            self.assertEqual(grown[m] - base[m], round(50_000 * (1.03 ** (m / 12) - 1)))

    def test_care_growth_stress_reported(self):
        r = plan("sim_mr_dementia_at_70_upper")
        for s_ in r["sets"]:
            m = s_["metrics"]
            self.assertEqual(m["care_growth_stress"]["rate"], 0.03)
            self.assertLessEqual(m["care_growth_stress_success_prob"], m["plan_success_prob"])
            self.assertIn("care_growth_stress", [c["code"] for c in s_["checks"]])
        self.assertIn("care_growth_stress_success_prob", r["comparison"]["objectives"])
        self.assertEqual(r["needs"]["care"]["growth_rate"], 0.0)


class ClientCostTests(unittest.TestCase):
    """v1.2 item 3: client costs, trust fees, premiums and bank revenue are separate."""

    def test_fund_fee_rate_is_bank_revenue_not_client_cost(self):
        a = sset(plan("sim_mr_dementia_at_70"), "A")["metrics"]
        funds = sum(x["amount_twd"] for x in ZHANG["assets"] if x["class"] in ("equity_fund", "equity_etf"))
        self.assertEqual(a["annual_cost_known_twd"], 0)              # v1.1 counted 250,000 of bank revenue
        self.assertEqual(a["bank_revenue_estimate"]["fund_distribution_twd"],
                         round(funds * DEFAULT_ASSUMPTIONS["fund_fee_rate"]))
        self.assertEqual(a["deterministic"]["years"][0]["client_costs_twd"], 0)

    def test_trust_fee_requires_quote(self):
        c = sset(plan("sim_mr_dementia_at_70"), "C")["metrics"]
        fee = next(i for i in c["client_costs"]["items"] if i["kind"] == "trust_management_fee")
        self.assertEqual(fee["status"], "requires_quote")
        self.assertFalse(fee["in_cashflow"])
        self.assertIsNone(fee["annual_twd"])
        self.assertIn("信託管理費待報價", c["cost_unknown_items"])

    def test_confirmed_trust_fee_enters_cash_flow(self):
        case = copy.deepcopy(ZHANG)
        case["client_cost_quotes"] = [{"kind": "trust_management_fee", "applies_to": "trust", "annual_rate": 0.002,
                                       "status": "confirmed", "source": "測試報價"}]
        c = sset(plan("sim_mr_dementia_at_70", case=case, directions=("C",)), "C")["metrics"]
        fee = next(i for i in c["client_costs"]["items"] if i["kind"] == "trust_management_fee")
        self.assertTrue(fee["in_cashflow"])
        self.assertEqual(fee["annual_twd"], round(fee["base_twd"] * 0.002))
        self.assertEqual(c["annual_cost_known_twd"], fee["annual_twd"])
        self.assertEqual(c["deterministic"]["years"][0]["client_costs_twd"], 12 * round(fee["annual_twd"] / 12))
        self.assertNotIn("信託管理費待報價", c["cost_unknown_items"])

    def test_embedded_fund_fee_not_deducted_again(self):
        base = sset(plan("sim_mr_dementia_at_70"), "A")["metrics"]
        case = copy.deepcopy(ZHANG)
        case["client_cost_quotes"] = [{"kind": "fund_expense_ratio", "applies_to": "equity_fund", "annual_rate": 0.015,
                                       "status": "confirmed", "source": "測試公開說明書"}]
        a = sset(plan("sim_mr_dementia_at_70", case=case, directions=("A",)), "A")["metrics"]
        self.assertEqual(a["mc_inputs"]["client_costs_total_twd"], 0)
        self.assertEqual(a["plan_success_prob"], base["plan_success_prob"])
        self.assertEqual(a["deterministic"]["years"][-1]["end_twd"], base["deterministic"]["years"][-1]["end_twd"])
        item = next(i for i in a["client_costs"]["items"] if i["kind"] == "fund_expense_ratio")
        self.assertFalse(item["in_cashflow"])
        self.assertFalse(any("equity_fund 內扣" in x for x in a["cost_unknown_items"]))

    def test_one_time_fee_on_new_purchases_and_indicative_ignored(self):
        case = single_case(risk_profile={"tolerance": 3, "kyc_verified": True})
        case["client_cost_quotes"] = [{"kind": "subscription_fee", "applies_to": "bond_fund", "one_time_rate": 0.01,
                                       "status": "confirmed", "source": "測試"},
                                      {"kind": "custody_fee", "applies_to": "stock", "annual_rate": 0.001,
                                       "status": "indicative", "source": "測試"}]
        r = plan("care_y10", case=case)
        hit = False
        for s_ in r["sets"]:
            m = s_["metrics"]
            new_bf = sum(h["amount_twd"] for h in s_["asset_allocation"]["holdings"]
                         if h["new"] and h["class"] == "bond_fund")
            sub = [i for i in m["client_costs"]["items"] if i["kind"] == "subscription_fee"]
            if new_bf:
                hit = True
                self.assertEqual(sub[0]["one_time_twd"], round(new_bf * 0.01))
            cust = [i for i in m["client_costs"]["items"] if i["kind"] == "custody_fee"]
            for i in cust:
                self.assertFalse(i["in_cashflow"])
        self.assertTrue(hit)

    def test_invalid_cost_quote_rejected(self):
        for q in ({"kind": "made_up", "applies_to": "trust", "annual_rate": 0.01, "status": "confirmed"},
                  {"kind": "trust_management_fee", "applies_to": "trust", "status": "confirmed"},
                  {"kind": "trust_management_fee", "applies_to": "trust", "annual_rate": 0.01, "status": "guess"}):
            with self.assertRaises(ValueError):
                ps.validate_case(single_case(client_cost_quotes=[q]))


if __name__ == "__main__":
    unittest.main()
