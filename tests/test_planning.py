import unittest
from datetime import date

from willbridge.agent import load_client
from willbridge.planning import care_fund_requirement, simulate_trust, plan, DEFAULT_ASSUMPTIONS


class PlanningTest(unittest.TestCase):
    def test_pv_no_growth_no_return(self):
        self.assertEqual(care_fund_requirement(100_000, 10, 0.0, 0.0), 12_000_000)

    def test_pv_rises_with_inflation(self):
        self.assertGreater(care_fund_requirement(100_000, 10, 0.03, 0.02), care_fund_requirement(100_000, 10, 0.0, 0.02))

    def test_cash_only_lasts_exactly(self):
        a = {**DEFAULT_ASSUMPTIONS, "care_inflation": 0.0, "cash_return": 0.0, "sims": 50}
        r = simulate_trust(1_200_000, 0, 100_000, a, 1)
        self.assertEqual(r["success_prob"], 1.0)
        self.assertEqual(simulate_trust(1_100_000, 0, 100_000, a, 1)["success_prob"], 0.0)

    def test_plan_meets_target_and_reduces_freeze(self):
        r = plan(load_client(), as_of=date(2026, 12, 1))
        self.assertTrue(r["met"])
        self.assertGreaterEqual(r["simulation"]["success_prob"], 0.9)
        self.assertLess(r["stress_after"]["affected_share"], r["stress_before"]["affected_share"])
        self.assertEqual(r["trust_total"], r["cash"] + r["fund"] + r["reserve"])

    def test_no_new_insurance_after_diagnosis(self):
        r = plan(load_client(), goals={"care_monthly": 100_000}, health="early_cognitive", as_of=date(2026, 12, 1))
        self.assertEqual(r["tax"]["new_policy"], 0)

    def test_unreachable_goal_flagged(self):
        r = plan(load_client(), goals={"care_monthly": 1_000_000, "care_years": 25}, assumptions={"sims": 100},
                 as_of=date(2026, 12, 1), include_tax=False)
        self.assertFalse(r["met"])


if __name__ == "__main__":
    unittest.main()
