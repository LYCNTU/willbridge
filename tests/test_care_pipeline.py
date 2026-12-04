"""care_pipeline 整合測試（第一批）。

張姓案例來自 data/case_zhang_handout.json（講義教學案例，虛構人物）。其餘家戶、保單與長照數值都是虛構測試資料，
只用來驗證計算規則，不代表任何客戶或商品。保單結構沿用 tests/test_insurance_analysis.py 已通過測試的寫法。
"""
import copy
import json
import unittest
from unittest import mock

from willbridge import care_pipeline as cp
from willbridge import client_profile
from willbridge import product_sets as ps
from willbridge.ltc_benefits import estimate_service

ZHANG = "zhang_handout_2026"
FIXTURE = "test_fixture_case"

LTC = {
    "policy_id": "P-LTC", "name": "測試長照險（虛構）", "policy_type": "long_term_care", "insurer": "測試人壽",
    "status": "in_force", "issue_date": "2015-01-01", "sum_insured_twd": 30000,
    "clause_source": {"document": "測試長照險條款", "version": "2014-12", "verified": True},
    "claim": {"claim_status": "not_filed", "exclusion_review": "none_apply"},
    "benefits": [
        {"benefit_id": "ltc_lump", "label": "長期照顧一次保險金", "clause_ref": "第10條",
         "trigger": {"logic": "any", "min_duration_months": 3, "permanent_waives_duration": True, "conditions": [
             {"kind": "adl_min_count", "min": 3,
              "adl_items": ["eating", "transferring", "toileting", "bathing", "walking", "dressing"]},
             {"kind": "cdr_min", "min": 2}]},
         "payment": {"mode": "lump_sum", "amount_twd": 300000, "max_payments": 1},
         "waiting_period_days": 0, "elimination_period_days": 0},
        {"benefit_id": "ltc_monthly", "label": "長期照顧分期保險金", "clause_ref": "第11條",
         "trigger": {"logic": "any", "min_duration_months": 3, "conditions": [
             {"kind": "adl_min_count", "min": 3,
              "adl_items": ["eating", "transferring", "toileting", "bathing", "walking", "dressing"]},
             {"kind": "cdr_min", "min": 2}]},
         "payment": {"mode": "monthly", "amount_twd": 30000, "max_payments": 120},
         "requires_status_continuation": True, "waiting_period_days": 0, "elimination_period_days": 0},
    ],
}
APPROVED = copy.deepcopy(LTC)
APPROVED["benefits"][0]["claim"] = {"status": "approved", "next_payment_month": 1, "approved_amount_twd": 300000}
APPROVED["benefits"][1]["claim"] = {"status": "approved", "next_payment_month": 1, "approved_amount_twd": 30000}
DOC = {"basis": "documented", "cdr": 2, "adl_dependent_items": [], "condition_duration_months": 6,
       "qualifying_date": "2026-06-01"}
ASSUMED = {"basis": "scenario_assumption"}


def household(policies=(), phases=None, two_clients=False, overlay_member="m1"):
    members = [{"id": "m1", "label": "測試客戶甲（虛構）", "age": 70, "role": "client"}]
    if two_clients:
        members.append({"id": "m2", "label": "測試客戶乙（虛構）", "age": 68, "role": "client_spouse"})
    return {"case_id": FIXTURE, "as_of": "2026-10-31", "members": members,
            "existing_policies": [copy.deepcopy(p) for p in policies],
            "simulation_overlays": [{"id": "s1", "label": "測試情境（虛構）", "member": overlay_member,
                                     "not_in_handout": True,
                                     "care_phases": phases or [{"phase_id": "a", "months": 6, "facts": ASSUMED,
                                                                "gross_care_monthly": 30000}]}]}


def build(case, **kw):
    kw.setdefault("care_cost_growth", 0.0)
    return cp.build_care_funding(case, client_id=FIXTURE, member_id="m1", scenario_id="s1", **kw)


def ltc_care_estimate(**kw):
    # 與 tests/test_ltc_benefits.py test_care 相同的虛構輸入；已知結果 estimated_offset_twd=20244
    args = dict(cms=5, identity=3, approved=True, approved_remaining=24100, eligible_tariff=25000,
                category_conditions_confirmed=True, restricted_care=False)
    args.update(kw)
    return estimate_service("care", 30000, **args)


class RoundingTests(unittest.TestCase):
    def test_half_up(self):
        self.assertEqual(cp.to_twd(12.5), 13)
        self.assertEqual(cp.to_twd(12.4), 12)
        self.assertEqual(cp.to_twd(2.5), 3)  # Python round(2.5) 會得 2；這裡明確採 ROUND_HALF_UP
        self.assertEqual(cp.to_twd("100"), 100)

    def test_invalid(self):
        for v in (-1, True, float("nan"), float("inf"), None, "abc"):
            with self.assertRaises(ValueError):
                cp.to_twd(v)


class ZhangEquivalenceTests(unittest.TestCase):
    """CareFundingResult 與 product_sets 原有計算結果逐月一致，且 product_sets 不再重算 STEP 3。"""

    @classmethod
    def setUpClass(cls):
        cls.case = client_profile.load_household_case(ZHANG)
        cls.cf0 = {s: cp.build_care_funding_for_client(ZHANG, member_id="mr", scenario_id=s,
                                                       care_cost_growth=0.0, care_growth_stress_rate=0.03)
                   for s in ("sim_mr_dementia_at_70", "sim_mr_dementia_at_70_to_90")}
        cls.default = {s: ps.assess_needs(cls.case, scenario_id=s) for s in cls.cf0}

    def test_same_series_as_product_sets_default(self):
        for s, cf in self.cf0.items():
            d = self.default[s]["care"]
            self.assertEqual(cf["monthly_net_cash_need_twd"], d["monthly_net_cash_need_twd"], s)
            self.assertEqual(cf["funding_gap_twd"], d["reserve_twd"], s)
            self.assertEqual(cf["approximation"]["constant_monthly_twd"], d["monthly_engine_input_twd"], s)
            self.assertGreaterEqual(cf["funding_gap_twd"], 0)
        self.assertEqual(self.cf0["sim_mr_dementia_at_70_to_90"]["months_beyond_step3"], 60)

    def test_product_sets_uses_result_without_recomputing(self):
        for s, cf in self.cf0.items():
            with mock.patch.object(ps.ins, "analyze_coverage_gap", side_effect=AssertionError("STEP 3 重算")):
                n = ps.assess_needs(self.case, care_funding=cf)
            d = self.default[s]
            self.assertEqual(n["monthly"], d["monthly"], s)
            self.assertEqual(n["horizon_months"], d["horizon_months"], s)
            self.assertEqual(n["care_growth_stress"]["care"], d["care_growth_stress"]["care"], s)
            self.assertEqual(n["care"]["reserve_twd"], d["care"]["reserve_twd"], s)
            self.assertEqual(n["care"]["care_funding_id"], cf["result_id"])

    def test_growth_2pct_base_and_3pct_stress(self):
        cf = cp.build_care_funding_for_client(ZHANG, member_id="mr", scenario_id="sim_mr_dementia_at_70")
        self.assertEqual((cf["assumptions"]["care_cost_growth"], cf["assumptions"]["care_growth_stress_rate"]), (0.02, 0.03))
        self.assertEqual(cf["assumptions"]["basis"], "model_assumption")
        with mock.patch.object(ps.ins, "analyze_coverage_gap", side_effect=AssertionError("STEP 3 重算")):
            n = ps.assess_needs(self.case, care_funding=cf)
        k = cf["months_total"]
        self.assertEqual(n["monthly"]["care"][:k], cf["nominal"]["base_twd"])
        self.assertEqual(n["care_growth_stress"]["care"][:k], cf["nominal"]["stress_twd"])
        self.assertEqual(n["care_growth_stress"]["rate"], 0.03)
        # 今日幣值序列不受成長率影響
        self.assertEqual(cf["monthly_net_cash_need_twd"], self.cf0["sim_mr_dementia_at_70"]["monthly_net_cash_need_twd"])

    def test_conflicts_rejected(self):
        cf = cp.build_care_funding_for_client(ZHANG, member_id="mr", scenario_id="sim_mr_dementia_at_70")
        with self.assertRaises(ValueError):
            ps.assess_needs(self.case, care_funding=cf, params={"care_cost_growth": 0.0})
        with self.assertRaises(ValueError):
            ps.assess_needs(self.case, scenario_id="sim_mr_diagnosed_now", care_funding=cf)
        other = copy.deepcopy(self.case)
        other["case_id"] = "another_case"
        with self.assertRaises(ValueError):
            ps.assess_needs(other, care_funding=cf)
        with self.assertRaises(ValueError):
            ps.assess_needs(self.case, care_funding={"result_type": "something_else"})

    def test_member_and_scenario_must_match(self):
        with self.assertRaises(ValueError):  # 情境屬於張先生，不可用在張太太
            cp.build_care_funding_for_client(ZHANG, member_id="mrs", scenario_id="sim_mr_dementia_at_70")
        with self.assertRaises(ValueError):  # 孫子不是客戶成員
            cp.build_care_funding_for_client(ZHANG, member_id="grandson", scenario_id="sim_mr_dementia_at_70")

    def test_plan_set_a_with_care_funding(self):
        cf = self.cf0["sim_mr_dementia_at_70"]
        with mock.patch.object(ps.ins, "analyze_coverage_gap", side_effect=AssertionError("STEP 3 重算")):
            r = cp.plan_with_care_funding(self.case, cf, directions=("A",))
        self.assertEqual([s["set_id"] for s in r["sets"]], ["A"])
        self.assertEqual(r["scenario"]["care_funding_id"], cf["result_id"])
        self.assertEqual(r["scenario"]["reserve_twd"], cf["funding_gap_twd"])
        json.dumps(r)


class DeductOnceTests(unittest.TestCase):
    def test_public_service_offset_deducted_once(self):
        est = ltc_care_estimate()
        self.assertEqual(est["estimated_offset_twd"], 20244)
        pb = cp.service_offset_entry(est, benefit_id="ltc_care", approval_status="approved")
        cf = build(household(), public_benefits=[pb])
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000 - 20244] * 6)
        self.assertEqual(cf["funding_gap_twd"], 6 * (30000 - 20244))
        self.assertTrue(cf["deductions_applied"]["public_service_offset"])

    def test_pending_benefit_not_in_baseline(self):
        pb = cp.service_offset_entry(ltc_care_estimate(), benefit_id="ltc_care", approval_status="pending")
        cf = build(household(), public_benefits=[pb])
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000] * 6)
        self.assertEqual(cf["funding_gap_twd"], 180000)
        self.assertEqual(cf["funding_gap_with_potential_twd"], 6 * (30000 - 20244))

    def test_unconfirmed_ltc_module_not_in_baseline(self):
        est = ltc_care_estimate(approved=False)
        self.assertEqual(est["status"], "pending_confirmation")
        pb = cp.service_offset_entry(est, benefit_id="ltc_care", approval_status="approved")
        cf = build(household(), public_benefits=[pb])
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000] * 6)

    def test_second_deduction_path_rejected(self):
        pb = cp.service_offset_entry(ltc_care_estimate(), benefit_id="ltc_care", approval_status="approved")
        for extra in ({"confirmed_public_offset_monthly": 20244}, {"care_cost_basis": "net_of_public"},
                      {"confirmed_service_offset": 20244}, {"confirmed_monthly_insurance": 10000}):
            ph = [{"phase_id": "a", "months": 6, "facts": ASSUMED, "gross_care_monthly": 30000, **extra}]
            with self.assertRaises(ValueError, msg=str(extra)):
                build(household(phases=ph), public_benefits=[pb])

    def test_non_monthly_ltc_category_rejected(self):
        est = estimate_service("respite", 50000, cms=6, identity=3, approved=True, approved_remaining=50000,
                               eligible_tariff=50000, category_conditions_confirmed=True)
        with self.assertRaises(ValueError):
            cp.service_offset_entry(est, benefit_id="respite", approval_status="approved")
        with self.assertRaises(ValueError):
            cp.service_offset_entry(ltc_care_estimate(), benefit_id="x", approval_status=None)

    def test_insurance_counted_once(self):
        ph = [{"phase_id": "a", "months": 12, "facts": DOC, "gross_care_monthly": 50000}]
        pol = {**copy.deepcopy(APPROVED), "insured_member": "m1"}
        cf = build(household(policies=[pol], phases=ph))
        rows = cf["monthly"]
        self.assertEqual(rows[0]["net_cash_need_twd"], 50000 - 30000 - 300000)
        self.assertEqual([r["net_cash_need_twd"] for r in rows[1:]], [20000] * 11)
        self.assertEqual(sum(r["recurring_insurance_used_twd"] for r in rows), 12 * 30000)
        self.assertEqual(sum(r["lump_and_annual_insurance_twd"] for r in rows), 300000)
        self.assertEqual(cf["months_with_net_inflow"], [1])
        self.assertEqual(cf["funding_gap_twd"], 0)  # 一次金足以支應，缺口不得為負數

    def test_one_off_counted_once(self):
        cf = build(household(), one_off_costs=[{"month": 1, "amount_twd": 50000, "label": "輔具（虛構）"}])
        self.assertEqual(cf["monthly"][0]["net_cash_need_twd"], 80000)
        self.assertEqual(cf["funding_gap_twd"], 6 * 30000 + 50000)
        self.assertTrue(cf["one_off"]["included_in_monthly_series"])
        self.assertEqual(cf["one_off"]["total_twd"], 50000)
        self.assertIn("近似估算", cf["approximation"]["label"])
        with self.assertRaises(ValueError):
            build(household(), one_off_costs=[{"month": 7, "amount_twd": 1}])

    def test_growth_not_applied_to_fixed_benefit(self):
        ph = [{"phase_id": "a", "months": 24, "facts": DOC, "gross_care_monthly": 50000}]
        pol = {**copy.deepcopy(APPROVED), "insured_member": "m1"}
        cf = build(household(policies=[pol], phases=ph), care_cost_growth=0.02)
        self.assertEqual(cf["monthly"][12]["net_cash_need_twd"], 20000)
        # 只放大毛照護費：20000 + 50000 × 2% = 21000；若把淨額一起放大會得 20400
        self.assertEqual(cf["nominal"]["base_twd"][12], 21000)


class MemberIsolationTests(unittest.TestCase):
    def test_other_member_policy_not_used(self):
        ph = [{"phase_id": "a", "months": 12, "facts": DOC, "gross_care_monthly": 50000}]
        pol = {**copy.deepcopy(APPROVED), "insured_member": "m2"}
        cf = build(household(policies=[pol], phases=ph, two_clients=True))
        self.assertEqual(cf["policies_used"], [])
        self.assertEqual(cf["policies_excluded_other_member"], ["P-LTC"])
        self.assertEqual(cf["monthly_net_cash_need_twd"], [50000] * 12)

    def test_unattributed_policy_rejected_in_multi_client_household(self):
        with self.assertRaises(ValueError):
            build(household(policies=[APPROVED], two_clients=True))

    def test_overlay_member_and_client_id_must_match(self):
        with self.assertRaises(ValueError):
            build(household(two_clients=True, overlay_member="m2"))
        with self.assertRaises(ValueError):
            cp.build_care_funding(household(), client_id=ZHANG, member_id="m1", scenario_id="s1")

    def test_quick_mode_clients_not_auto_generated(self):
        for cid in ("C-0001", "C-0002"):
            with self.assertRaises(ValueError):
                cp.build_care_funding_for_client(cid, member_id="x", scenario_id="y")
        with self.assertRaises(ValueError):
            cp.build_care_funding_for_client("", member_id="mr", scenario_id="sim_mr_dementia_at_70")


class TraceabilityTests(unittest.TestCase):
    def test_json_and_cite(self):
        cf = build(household(), care_cost_growth=0.02)
        json.dumps(cf)
        c = cp.cite(cf, "funding_gap_twd")
        self.assertEqual((c["value"], c["unit"], c["client_id"], c["member_id"], c["scenario_id"]),
                         (cf["funding_gap_twd"], "TWD", FIXTURE, "m1", "s1"))
        self.assertEqual(c["value_basis"], "today_value")
        n = cp.cite(cf, "nominal.base_twd.0")
        self.assertEqual(n["value_basis"], "nominal_with_care_cost_growth")
        self.assertEqual(n["assumptions"]["care_cost_growth"], 0.02)
        self.assertEqual(cp.cite(cf, "approximation.constant_monthly_twd")["value_basis"], "approximation_not_detailed")
        for bad in ("nope", "monthly.99", "scenario.label"):
            with self.assertRaises(ValueError):
                cp.cite(cf, bad)

    def test_same_inputs_same_id(self):
        a, b = build(household()), build(household())
        self.assertEqual(a["result_id"], b["result_id"])
        self.assertNotEqual(a["result_id"], build(household(), care_cost_growth=0.02)["result_id"])


if __name__ == "__main__":
    unittest.main()
