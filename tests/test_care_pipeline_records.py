"""第二批：長照核定資料（public_benefit_records）進入 care_pipeline，以及 300 個月以上的限制標示。
家戶、核定資料與金額都是虛構測試資料；長照輸入與 tests/test_ltc_benefits.py 已通過的案例相同（抵減 20244）。"""
import copy
import unittest

from tests.test_care_pipeline import ASSUMED, FIXTURE, household
from willbridge import care_pipeline as cp

SERVICE_INPUTS = {"category": "care", "gross": 30000, "cms": 5, "identity": 3, "approved": True,
                  "approved_remaining": 24100, "eligible_tariff": 25000, "community": True,
                  "restricted_care": False, "category_conditions_confirmed": True}


def with_records(case, records):
    case = copy.deepcopy(case)
    case["public_benefit_records"] = records
    return case


def service(member="m1", status="approved", rid="LTC-1", **kw):
    rec = {"record_id": rid, "member": member, "type": "ltc_service", "approval_status": status,
           "approval_document": "長照核定通知（虛構）", "start_month": 1, "inputs": dict(SERVICE_INPUTS)}
    rec.update(kw)
    return rec


def residential(receipt_month, rid="RES-1"):
    return {"record_id": rid, "member": "m1", "type": "ltc_residential", "approval_status": "approved",
            "approval_document": "住宿式補助核定（虛構）",
            "receipts": [{"year": 2026, "month": 12, "days": 16, "gross": 60000, "approved_monthly": 15000,
                          "standard_conditions_confirmed": True, "receipt_month": receipt_month}]}


def phases(months, gross):
    return [{"phase_id": "a", "months": months, "facts": ASSUMED, "gross_care_monthly": gross}]


def build(case, **kw):
    kw.setdefault("care_cost_growth", 0.0)
    return cp.build_care_funding(case, client_id=FIXTURE, member_id="m1", scenario_id="s1", **kw)


class RecordTests(unittest.TestCase):
    def test_service_record_flows_from_approval_data(self):
        cf = build(with_records(household(), [service()]))
        self.assertEqual(cf["public_benefit_source"], "case.public_benefit_records")
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000 - 20244] * 6)
        self.assertEqual(cf["funding_gap_twd"], 6 * (30000 - 20244))

    def test_pending_record_not_in_baseline(self):
        cf = build(with_records(household(), [service(status="pending")]))
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000] * 6)
        self.assertEqual(cf["funding_gap_with_potential_twd"], 6 * (30000 - 20244))

    def test_record_and_argument_cannot_both_be_used(self):
        with self.assertRaises(ValueError):
            build(with_records(household(), [service()]), public_benefits=[])

    def test_other_member_record_excluded(self):
        cf = build(with_records(household(two_clients=True), [service(member="m2")]))
        self.assertEqual(cf["monthly_net_cash_need_twd"], [30000] * 6)
        self.assertEqual(cf["public_benefit_records_excluded_other_member"], ["LTC-1"])

    def test_unattributed_record_rejected_in_multi_client_household(self):
        rec = service()
        rec.pop("member")
        with self.assertRaises(ValueError):
            build(with_records(household(two_clients=True), [rec]))

    def test_incomplete_or_unknown_approval_data_rejected(self):
        for drop in ("community", "restricted_care", "approved_remaining"):
            rec = service()
            rec["inputs"].pop(drop)
            with self.assertRaises(ValueError, msg=drop):
                build(with_records(household(), [rec]))
        rec = service()
        rec["inputs"]["guess"] = 1
        with self.assertRaises(ValueError):
            build(with_records(household(), [rec]))
        with self.assertRaises(ValueError):  # 核定狀態必須明確
            build(with_records(household(), [service(status=None)]))
        with self.assertRaises(ValueError):
            build(with_records(household(), [{**service(), "type": "cash_gift"}]))

    def test_residential_subsidy_only_in_receipt_month(self):
        cf = build(with_records(household(phases=phases(6, 60000)), [residential(4)]))
        self.assertEqual(cf["monthly_net_cash_need_twd"], [60000, 60000, 60000, 45000, 60000, 60000])
        self.assertEqual(cf["funding_gap_twd"], 6 * 60000 - 15000)


class BeyondStep3Tests(unittest.TestCase):
    def test_benefits_not_extended_and_flagged(self):
        cf = build(with_records(household(phases=phases(310, 30000)), [service(end_month=310)]))
        net = cf["monthly_net_cash_need_twd"]
        self.assertEqual(net[:300], [30000 - 20244] * 300)
        self.assertEqual(net[300:], [30000] * 10)  # 不延長給付
        lim = next(x for x in cf["limitations"] if x["code"] == "beyond_step3_horizon")
        self.assertEqual((lim["from_month"], lim["months"]), (301, 10))
        self.assertEqual(lim["public_benefits_extending_beyond"], ["LTC-1"])
        self.assertIn("公共長照服務抵減", lim["benefits_active_at_boundary"])
        self.assertTrue(any("超出 STEP 3 已驗證期間" in w for w in cf["warnings"]))

    def test_cash_subsidy_after_step3_flagged_not_counted(self):
        cf = build(with_records(household(phases=phases(310, 60000)), [residential(305)]))
        self.assertEqual(cf["monthly_net_cash_need_twd"], [60000] * 310)
        lim = next(x for x in cf["limitations"] if x["code"] == "cash_subsidy_after_step3")
        self.assertEqual(lim["payments"][0]["month"], 305)

    def test_no_limitation_within_step3(self):
        self.assertEqual(build(household())["limitations"], [])


if __name__ == "__main__":
    unittest.main()
