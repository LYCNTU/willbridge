import unittest
from datetime import date
from pathlib import Path

from willbridge import estate, incapacity, tax_risk, trigger
from willbridge.agent import dispatch, load_client
from willbridge.models import TriggerEvent, Approval


class EstateTaxTest(unittest.TestCase):
    def test_brackets(self):
        self.assertEqual(estate.progressive_tax(0)[0], 0)
        self.assertEqual(estate.progressive_tax(56_210_000)[0], 5_621_000)
        # 1 億 7,864 萬：17,864 萬 × 20% − 843.15 萬
        self.assertEqual(estate.progressive_tax(178_640_000)[0], 27_296_500)

    def test_demo_client(self):
        c = load_client()
        r = estate.estimate_estate_tax(c, date(2027, 3, 1))
        self.assertEqual(r.gross_estate, 205_000_000)
        self.assertEqual(r.deemed_gifts_added, 2_440_000)  # 2025-06 贈與在 2 年內
        self.assertEqual(r.net_taxable, 205_000_000 + 2_440_000 - 5_000_000 - 13_330_000 - 5_530_000 - 1_120_000 - 1_380_000)

    def test_gift_outside_lookback(self):
        c = load_client()
        r = estate.estimate_estate_tax(c, date(2027, 7, 1))
        self.assertEqual(r.deemed_gifts_added, 0)


class IncapacityTest(unittest.TestCase):
    def test_plan_reduces_affected_share(self):
        c = load_client()
        before = incapacity.stress_test(c)["affected_share"]
        after = incapacity.stress_test(incapacity.apply_plan(c, {"A1": 10_000_000, "A2": 40_000_000}))["affected_share"]
        self.assertLess(after, before)

    def test_values_preserved(self):
        c = load_client()
        p = incapacity.apply_plan(c, {"A2": 40_000_000})
        self.assertEqual(sum(a.market_value for a in c.assets), sum(a.market_value for a in p.assets))


class TriggerTest(unittest.TestCase):
    def test_behavior_never_activates(self):
        ev = [TriggerEvent("E", "behavior", "異常", "system", "2026-12-01")]
        ap = [Approval(r, "x", True, "2026-12-01") for r in trigger.DEFAULT_REQUIRED_ROLES]
        self.assertEqual(trigger.evaluate(ev, ap).state, "CARE_CHECK")

    def test_uploader_cannot_self_approve(self):
        ev = [TriggerEvent("E", "medical", "診斷證明", "長子", "2026-12-01", True)]
        ap = [Approval("designated_contact", "長子", True, "2026-12-01"),
              Approval("trust_supervisor", "S", True, "2026-12-01"),
              Approval("bank_trust_officer", "B", True, "2026-12-01")]
        self.assertEqual(trigger.evaluate(ev, ap).state, "VERIFYING")

    def test_activated(self):
        self.assertEqual(dispatch("trigger_verify", {"scenario": "activated"})["decision"]["state"], "ACTIVATED")


class TaxRiskTest(unittest.TestCase):
    def test_gift_blocked_after_incapacity(self):
        self.assertFalse(tax_risk.check_action("gift", incapacitated=True)["allowed"])

    def test_single_premium_flagged(self):
        flags = {p["policy"]: p["risk"] for p in tax_risk.lint_policies(load_client(), date(2026, 12, 1))}
        self.assertEqual(flags["投資型保單（躉繳）"], "高")
        self.assertEqual(flags["定期壽險（期繳）"], "低")


class BehaviorTest(unittest.TestCase):
    def test_signal_found(self):
        self.assertGreaterEqual(len(dispatch("behavior_scan", {})["signals"]), 1)


if __name__ == "__main__":
    unittest.main()
