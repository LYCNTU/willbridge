import copy
import json
import unittest

from willbridge.insurance_analysis import (analyze_coverage_gap, dispatch, evaluate_policy,
                                           load_insurance_rules, validate_policy, TOOL_SPECS)

# All policies below are fictional test fixtures, not real products.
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
DOC = {"basis": "documented", "cdr": 2, "adl_dependent_items": [], "condition_duration_months": 6,
       "qualifying_date": "2026-06-01"}


APPROVED = copy.deepcopy(LTC)
# v1.2: baseline needs the insurer-approved amount, not only an approved status
APPROVED["benefits"][0]["claim"] = {"status": "approved", "next_payment_month": 1, "approved_amount_twd": 300000}
APPROVED["benefits"][1]["claim"] = {"status": "approved", "next_payment_month": 1, "approved_amount_twd": 30000}


def phase(pid, months, facts, gross=50000, living=0, offset=0):
    return {"phase_id": pid, "months": months, "gross_care_monthly": gross, "living_monthly": living,
            "confirmed_public_offset_monthly": offset, "facts": facts}


def status(policy, facts, bid):
    return next(b for b in evaluate_policy(policy, facts)["benefits"] if b["benefit_id"] == bid)


class StatusTests(unittest.TestCase):
    def test_reference_sources_complete(self):
        r = load_insurance_rules()
        for t in r["policy_types"].values():
            self.assertTrue(all(s in r["sources"] for s in t["source_ids"]))
        self.assertTrue(all(s.get("url") and s.get("accessed") for s in r["sources"].values()))

    def test_confirmed_requires_documents(self):
        self.assertEqual(status(LTC, DOC, "ltc_monthly")["status"], "confirmed")
        r = status(LTC, {**DOC, "basis": "scenario_assumption"}, "ltc_monthly")
        self.assertEqual(r["status"], "potentially_eligible")
        self.assertIn("documented medical evidence", r["missing"])

    def test_policy_specific_adl_definition(self):
        narrow = copy.deepcopy(LTC)
        narrow["benefits"][1]["trigger"]["conditions"] = [
            {"kind": "adl_min_count", "min": 3, "adl_items": ["eating", "bathing", "dressing"]}]
        facts = {**DOC, "cdr": None, "adl_dependent_items": ["bathing", "transferring", "toileting"]}
        self.assertEqual(status(LTC, {**facts, "cdr": 0}, "ltc_monthly")["status"], "confirmed")
        self.assertEqual(status(narrow, facts, "ltc_monthly")["status"], "not_eligible")

    def test_cdr_below_threshold_and_missing(self):
        self.assertEqual(status(LTC, {**DOC, "cdr": 1}, "ltc_monthly")["status"], "not_eligible")
        r = status(LTC, {**DOC, "cdr": None, "adl_dependent_items": None}, "ltc_monthly")
        self.assertEqual(r["status"], "unknown")
        self.assertIn("cdr", r["missing"])

    def test_duration_and_permanent_exception(self):
        short = {**DOC, "condition_duration_months": 1}
        self.assertEqual(status(LTC, short, "ltc_monthly")["status"], "not_eligible")
        self.assertEqual(status(LTC, {**short, "condition_permanent": True}, "ltc_lump")["status"], "confirmed")
        self.assertEqual(status(LTC, {**DOC, "condition_duration_months": None}, "ltc_monthly")["status"], "unknown")

    def test_lapsed_denied_exhausted_excluded(self):
        for change in ({"status": "lapsed"}, {"claim": {"claim_status": "denied", "exclusion_review": "none_apply"}},
                       {"claim": {"claim_status": "not_filed", "exclusion_review": "applies"}}):
            self.assertEqual(status({**LTC, **change}, DOC, "ltc_monthly")["status"], "not_eligible")
        used = copy.deepcopy(LTC)
        used["benefits"][0]["payments_made"] = 1
        used["benefits"][1]["payments_made"] = 120
        self.assertEqual(status(used, DOC, "ltc_lump")["status"], "not_eligible")
        self.assertEqual(status(used, DOC, "ltc_monthly")["status"], "not_eligible")

    def test_waiting_period(self):
        p = copy.deepcopy(LTC)
        p["issue_date"] = "2026-05-01"
        p["benefits"][1]["waiting_period_days"] = 90
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "not_eligible")
        p["benefits"][1]["waiting_period_days"] = None
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "potentially_eligible")

    def test_unverified_clause_and_unknown_amount(self):
        p = copy.deepcopy(LTC)
        p["clause_source"]["verified"] = False
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "potentially_eligible")
        p["claim"]["claim_status"] = "approved"
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "confirmed")
        p["benefits"][1]["payment"]["amount_twd"] = None
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "potentially_eligible")

    def test_reimbursement_never_confirmed(self):
        med = {"policy_id": "P-MED", "policy_type": "medical", "status": "in_force", "issue_date": "2010-01-01",
               "clause_source": {"document": "x", "version": "1", "verified": True},
               "claim": {"exclusion_review": "none_apply"},
               "benefits": [{"benefit_id": "reimb", "clause_ref": "第5條", "trigger": {"conditions": [{"kind": "hospitalized"}]},
                             "payment": {"mode": "reimbursement", "amount_twd": 100000},
                             "waiting_period_days": 0, "elimination_period_days": 0}]}
        self.assertEqual(status(med, {**DOC, "hospitalized": True}, "reimb")["status"], "potentially_eligible")
        g = analyze_coverage_gap([med], [phase("a", 12, {**DOC, "hospitalized": True})])
        self.assertEqual(g["with_potential"]["recurring_insurance_twd"], 0)

    def test_diagnosis_and_catastrophic(self):
        ci = {"policy_id": "P-CI", "policy_type": "specified_illness", "status": "in_force", "issue_date": "2010-01-01",
              "clause_source": {"document": "x", "version": "1", "verified": True}, "claim": {"exclusion_review": "none_apply"},
              "benefits": [{"benefit_id": "ci", "clause_ref": "第2條",
                            "trigger": {"conditions": [{"kind": "diagnosis_any", "icd_prefixes": ["I21"]}]},
                            "payment": {"mode": "lump_sum", "amount_twd": 500000},
                            "waiting_period_days": 0, "elimination_period_days": 0}]}
        dementia = {**DOC, "diagnoses": [{"icd": "G30.1", "term": "阿茲海默症", "specialist_confirmed": True}]}
        self.assertEqual(status(ci, dementia, "ci")["status"], "not_eligible")
        self.assertEqual(status(ci, DOC, "ci")["status"], "unknown")
        cat = copy.deepcopy(ci)
        cat["benefits"][0]["trigger"]["conditions"] = [{"kind": "nhi_catastrophic_certificate", "excluded_categories": ["職業病"]}]
        self.assertEqual(status(cat, {**DOC, "nhi_catastrophic_certificate": True}, "ci")["status"], "unknown")
        self.assertEqual(status(cat, {**DOC, "nhi_catastrophic_certificate": True,
                                      "nhi_catastrophic_categories": ["失智症（具器質性病態）"]}, "ci")["status"], "confirmed")

    def test_other_condition_needs_human(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["trigger"] = {"conditions": [{"kind": "other", "description": "需持續住院"}]}
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "unknown")


class GapTests(unittest.TestCase):
    def test_lump_sum_not_monthly_income(self):
        # v1.1: confirmed-but-not-approved claims are estimated income -> expected_claims, not baseline
        g = analyze_coverage_gap([LTC], [phase("a", 12, DOC)])
        b = g["expected_claims"]
        self.assertEqual(b["by_phase"][0]["monthly_shortfall_twd"], 20000)
        self.assertEqual(b["recurring_insurance_twd"], 360000)
        self.assertEqual(b["lump_sum_insurance_twd"], 300000)
        self.assertEqual(b["shortfall_before_lump_sums_twd"], 240000)
        self.assertEqual(b["funding_gap_twd"], 0)
        self.assertEqual(g["baseline"]["recurring_insurance_twd"] + g["baseline"]["lump_sum_insurance_twd"], 0)
        self.assertEqual(g["for_existing_engine"]["care_monthly"], 50000)
        g2 = analyze_coverage_gap([APPROVED], [phase("a", 12, DOC)])
        self.assertEqual(g2["for_existing_engine"]["care_monthly"], 20000)

    def test_scenario_only_excluded_from_baseline(self):
        g = analyze_coverage_gap([LTC], [phase("a", 12, {**DOC, "basis": "scenario_assumption"})])
        self.assertEqual(g["baseline"]["funding_gap_twd"], 600000)
        self.assertEqual(g["with_potential"]["funding_gap_twd"], 0)
        self.assertEqual(g["uncertainty"]["gap_difference_twd"], 600000)

    def test_public_offset_and_living(self):
        g = analyze_coverage_gap([], [phase("a", 2, DOC, gross=40000, living=30000, offset=20244)], one_off_costs_twd=50000)
        self.assertEqual(g["baseline"]["by_phase"][0]["net_need_monthly_twd"], 49756)
        self.assertEqual(g["baseline"]["funding_gap_twd"], 2 * 49756 + 50000)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 2, DOC, gross=10000, offset=20000)])

    def test_elimination_and_limits(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["elimination_period_days"] = 90
        p["benefits"][1]["elimination_requires_continuous_eligibility"] = True  # v1.1 required when elim > 0
        p["benefits"][1]["payment"]["max_payments"] = 6
        p["benefits"][1]["payments_made"] = 2
        g = analyze_coverage_gap([p], [phase("a", 24, DOC)])
        c = next(x for x in g["expected_claims"]["benefits_counted"] if x["benefit_id"] == "ltc_monthly")
        self.assertEqual((c["months"], c["total_twd"]), ([4, 7], 120000))

    def test_max_total_cap(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["payment"] = {"mode": "monthly", "amount_twd": 30000, "max_total_twd": 100000}
        p["benefits"][1]["paid_to_date_twd"] = 40000
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        c = next(x for x in g["expected_claims"]["benefits_counted"] if x["benefit_id"] == "ltc_monthly")
        self.assertEqual(c["total_twd"], 60000)

    def test_continuation_into_scenario_phase_and_stop(self):
        later = {"basis": "scenario_assumption", "cdr": 3, "adl_dependent_items": [], "condition_duration_months": 30}
        g = analyze_coverage_gap([APPROVED], [phase("now", 6, DOC), phase("later", 6, later)])
        self.assertEqual(g["baseline"]["recurring_insurance_twd"], 12 * 30000)
        recovered = {**later, "cdr": 0.5}
        g2 = analyze_coverage_gap([APPROVED], [phase("now", 6, DOC), phase("later", 6, recovered)])
        self.assertEqual(g2["baseline"]["recurring_insurance_twd"], 6 * 30000)

    def test_exclusive_and_terminating_benefits(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0]["exclusive_group"] = "g"
        p["benefits"][1]["exclusive_group"] = "g"
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertEqual(len(g["expected_claims"]["benefits_counted"]), 1)
        p2 = copy.deepcopy(LTC)
        p2["benefits"][0]["terminates_policy_on_payment"] = True
        g2 = analyze_coverage_gap([p2], [phase("a", 12, DOC)])
        self.assertEqual(g2["expected_claims"]["recurring_insurance_twd"], 30000)

    def test_surplus_not_carried(self):
        p = copy.deepcopy(LTC)
        p["benefits"] = [p["benefits"][1]]
        g = analyze_coverage_gap([p], [phase("a", 3, DOC, gross=10000)])
        self.assertEqual(g["expected_claims"]["unused_recurring_surplus_twd"], 60000)
        self.assertEqual(g["expected_claims"]["funding_gap_twd"], 0)


class InterfaceTests(unittest.TestCase):
    def test_invalid_inputs(self):
        bad = [{**LTC, "policy_type": "pet"}, {**LTC, "policy_id": ""}, {**LTC, "status": "ok"},
               {**LTC, "benefits": [LTC["benefits"][0], LTC["benefits"][0]]}]
        for p in bad:
            with self.assertRaises(ValueError):
                validate_policy(p)
        neg = copy.deepcopy(LTC)
        neg["benefits"][1]["payment"]["amount_twd"] = -1
        for p, f in ((neg, DOC), (LTC, {**DOC, "cdr": 1.5}), (LTC, {**DOC, "adl_dependent_items": ["flying"]}),
                     (LTC, {**DOC, "basis": "guess"})):
            with self.assertRaises(ValueError):
                evaluate_policy(p, f)
        for ph in ([], [phase("a", 0, DOC)], [phase("a", 301, DOC)], [phase("a", 1, DOC), phase("a", 1, DOC)],
                   [phase("a", 1, DOC, gross=True)]):
            with self.assertRaises(ValueError):
                analyze_coverage_gap([LTC], ph)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([LTC, LTC], [phase("a", 1, DOC)])

    def test_missing_fields_reported(self):
        sparse = {"policy_id": "P-X", "policy_type": "disability", "benefits": [
            {"benefit_id": "b", "trigger": {"conditions": [{"kind": "disability_grade_max"}]}, "payment": {"mode": "monthly"}}]}
        v = validate_policy(sparse)
        for f in ("status", "clause_source.document", "b.payment.amount_twd", "b.elimination_period_days",
                  "b.requires_status_continuation"):
            self.assertIn(f, v["missing_fields"])
        r = evaluate_policy(sparse, {**DOC, "disability_grade": 2})
        self.assertEqual(r["benefits"][0]["status"], "unknown")

    def test_dispatch_json_and_errors(self):
        out = dispatch("insurance_coverage_gap", {"policies": [LTC], "phases": [phase("a", 12, DOC)]})
        json.dumps(out)
        self.assertIn("missing_data", out)
        self.assertIn("human_review_required", out)
        self.assertIn("error", dispatch("insurance_coverage_gap", {"policies": [LTC], "phases": []}))
        self.assertIn("error", dispatch("nope", {}))
        self.assertEqual(dispatch("insurance_reference_rules", {"policy_type": "life"})["policy_type"], "life")
        names = {t["toolSpec"]["name"] for t in TOOL_SPECS}
        self.assertEqual(names, {"insurance_evaluate_policy", "insurance_coverage_gap", "insurance_reference_rules"})

    def test_integration_with_existing_modules(self):
        from willbridge.care_costs import estimate_monthly
        from willbridge.ltc_benefits import estimate_service
        from willbridge.care_scenarios import care_budget
        from willbridge.planning import care_fund_requirement
        cost = estimate_monthly([{"id": "BB07", "quantity": 22}])
        ltc = estimate_service("care", int(cost["gross_care_monthly"]), cms=5, identity=3, approved=True,
                               approved_remaining=24100, eligible_tariff=22990, restricted_care=False,
                               category_conditions_confirmed=True)
        self.assertEqual(ltc["status"], "estimate_from_confirmed_inputs")
        ph = phase("a", 24, {**DOC, "basis": "scenario_assumption"}, gross=int(cost["gross_care_monthly"]),
                   living=30000, offset=ltc["estimated_offset_twd"])
        g = analyze_coverage_gap([LTC], [ph])
        e = g["for_existing_engine"]
        self.assertEqual(e["care_monthly"], 22990 + 30000 - ltc["estimated_offset_twd"])
        r = care_budget("moderate_dementia", living_monthly=0, care_monthly=e["care_monthly"], years=e["care_years"])
        self.assertEqual(r["net_monthly"], e["care_monthly"])
        self.assertGreater(care_fund_requirement(e["care_monthly"], e["care_years"], 0.03, 0.03), 0)


def counted(g, case, bid):
    return next((x for x in g[case]["benefits_counted"] if x["benefit_id"] == bid), None)


def only(policy, idx):
    p = copy.deepcopy(policy)
    p["benefits"] = [p["benefits"][idx]]
    return p


class V11UnverifiedFieldTests(unittest.TestCase):
    """P0-1: unverified_fields must change eligibility and cash flow, not only validation."""

    def test_unverified_amount_blocks_confirmed_and_baseline(self):
        p = copy.deepcopy(APPROVED)
        p["unverified_fields"] = ["benefits[1].payment.amount_twd"]
        r = status(p, DOC, "ltc_monthly")
        self.assertEqual(r["status"], "potentially_eligible")
        self.assertIn("unverified:amount", r["missing"])
        self.assertEqual(status(p, DOC, "ltc_lump")["status"], "confirmed")  # other benefit unaffected
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "baseline", "ltc_monthly"))
        self.assertIsNone(counted(g, "expected_claims", "ltc_monthly"))
        self.assertEqual(counted(g, "with_potential", "ltc_monthly")["total_twd"], 360000)
        self.assertIsNotNone(counted(g, "baseline", "ltc_lump"))

    def test_each_critical_category(self):
        cases = {"clause_source.version": "clause", "ltc_monthly.payment.max_payments": "limits",
                 "benefits[1].elimination_period_days": "elimination", "claim.claim_status": "claim",
                 "benefits[1].paid_to_date_twd": "remaining", "ltc_monthly.payments_made": "remaining",
                 "benefits[1].requires_status_continuation": "continuation", "status": "policy_status",
                 "benefits[1].claim.approved_amount_twd": "amount"}
        for path, cat in cases.items():
            p = copy.deepcopy(LTC)
            p["unverified_fields"] = [path]
            r = status(p, DOC, "ltc_monthly")
            self.assertEqual(r["status"], "potentially_eligible", path)
            self.assertIn(cat, r["unverified"], path)

    def test_unrecognized_path_blocks_whole_policy(self):
        p = copy.deepcopy(LTC)
        p["unverified_fields"] = ["某個看不懂的欄位"]
        self.assertTrue(all(b["status"] == "potentially_eligible" for b in evaluate_policy(p, DOC)["benefits"]))
        self.assertTrue(validate_policy(p)["warnings"])


class V11TerminationTests(unittest.TestCase):
    """P0-2: month-by-month termination and exclusive groups."""

    def test_reported_case_terminates_after_month_4(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0].update(elimination_period_days=90, elimination_requires_continuous_eligibility=True,
                                terminates_policy_on_payment=True)
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        e = g["expected_claims"]
        self.assertEqual(counted(g, "expected_claims", "ltc_lump")["months"], [4, 4])
        self.assertEqual(e["recurring_insurance_twd"], 120000)  # months 1-4, same-month payment kept
        self.assertEqual(e["lump_sum_insurance_twd"], 300000)
        self.assertTrue(all(d["month"] > 4 for d in e["benefits_dropped_by_policy_rules"]))
        self.assertEqual(len(e["benefits_dropped_by_policy_rules"]), 8)

    def test_exclusive_group_won_by_first_payer(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0].update(elimination_period_days=90, elimination_requires_continuous_eligibility=True,
                                exclusive_group="g")
        p["benefits"][1]["exclusive_group"] = "g"
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "expected_claims", "ltc_lump"))
        self.assertEqual(g["expected_claims"]["recurring_insurance_twd"], 360000)

    def test_termination_does_not_cross_policies(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0]["terminates_policy_on_payment"] = True
        other = copy.deepcopy(LTC)
        other["policy_id"] = "P-LTC-2"
        g = analyze_coverage_gap([p, other], [phase("a", 6, DOC, gross=100000)])
        e = g["expected_claims"]
        self.assertEqual(e["recurring_insurance_twd"], 30000 + 6 * 30000)
        self.assertEqual(e["lump_sum_insurance_twd"], 600000)


class V11EliminationTests(unittest.TestCase):
    """P0-3: eligibility must hold through the elimination period when the clause says so."""

    def lump(self, rule):
        p = only(LTC, 0)
        p["benefits"][0].update(elimination_period_days=90, elimination_requires_continuous_eligibility=rule)
        return p

    def test_continuous_requirement_broken(self):
        phases = [phase("a", 2, DOC), phase("b", 10, {**DOC, "cdr": 1})]
        g = analyze_coverage_gap([self.lump(True)], phases)
        for case in ("expected_claims", "with_potential"):
            self.assertIsNone(counted(g, case, "ltc_lump"), case)
        self.assertIn("未持續符合", g["policies"][0]["benefits"][0]["cashflow"]["expected_claims"]["note"])

    def test_right_vested_at_qualifying_date(self):
        phases = [phase("a", 2, DOC), phase("b", 10, {**DOC, "cdr": 1})]
        g = analyze_coverage_gap([self.lump(False)], phases)
        self.assertEqual(counted(g, "expected_claims", "ltc_lump")["months"], [4, 4])

    def test_rule_unknown_is_not_confirmed_and_conservative(self):
        p = self.lump(None)
        self.assertEqual(status(p, DOC, "ltc_lump")["status"], "potentially_eligible")
        phases = [phase("a", 2, DOC), phase("b", 10, {**DOC, "cdr": 1})]
        self.assertIsNone(counted(analyze_coverage_gap([p], phases), "with_potential", "ltc_lump"))
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertEqual(counted(g, "with_potential", "ltc_lump")["months"], [4, 4])

    def test_elapsed_elimination_credited(self):
        p = self.lump(True)
        f = {**DOC, "qualifying_date": "2026-10-02"}
        g = analyze_coverage_gap([p], [phase("a", 12, f)], as_of="2026-12-01")  # 60 days elapsed -> 30 left
        self.assertEqual(counted(g, "expected_claims", "ltc_lump")["months"], [2, 2])
        p["benefits"][0]["elimination_elapsed_days"] = 90
        g2 = analyze_coverage_gap([p], [phase("a", 12, f)])
        self.assertEqual(counted(g2, "expected_claims", "ltc_lump")["months"], [1, 1])

    def test_scenario_phase_gets_no_elapsed_credit(self):
        p = self.lump(True)
        f = {**DOC, "basis": "scenario_assumption", "qualifying_date": "2026-10-02"}
        g = analyze_coverage_gap([p], [phase("a", 12, f)], as_of="2026-12-01")
        self.assertEqual(counted(g, "with_potential", "ltc_lump")["months"], [4, 4])


class V11ClaimStatusTests(unittest.TestCase):
    """P1-4: clause match vs insurer approval, per benefit."""

    def test_cases_by_claim_status(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0]["claim"] = {"status": "denied"}
        p["benefits"][1]["claim"] = {"status": "approved", "approved_amount_twd": 25000, "next_payment_month": 3}
        r = evaluate_policy(p, DOC)["benefits"]
        self.assertEqual([(b["status"], b["claim_status"]) for b in r],
                         [("not_eligible", "denied"), ("confirmed", "approved")])
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertEqual(counted(g, "baseline", "ltc_monthly"), {"policy_id": "P-LTC", "benefit_id": "ltc_monthly",
                         "mode": "monthly", "total_twd": 250000, "months": [3, 12]})
        self.assertIsNone(counted(g, "with_potential", "ltc_lump"))

    def test_approved_without_payment_month_not_baseline(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["claim"] = {"status": "approved", "approved_amount_twd": 30000}
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "baseline", "ltc_monthly"))
        self.assertIsNotNone(counted(g, "expected_claims", "ltc_monthly"))

    def test_in_review_and_paid(self):
        p = copy.deepcopy(LTC)
        p["benefits"][0]["claim"] = {"status": "paid"}
        p["benefits"][1]["claim"] = {"status": "in_review"}
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "baseline", "ltc_monthly"))
        self.assertIsNotNone(counted(g, "expected_claims", "ltc_monthly"))
        for case in ("baseline", "expected_claims", "with_potential"):
            self.assertIsNone(counted(g, case, "ltc_lump"))  # already received, not future income
        self.assertGreater(g["uncertainty"]["pending_claims_effect_twd"], 0)


class V11CashflowTests(unittest.TestCase):
    """P1-5: month-by-month cash flow and timing-aware funding gap."""

    def test_monthly_rows(self):
        g = analyze_coverage_gap([APPROVED], [phase("a", 3, DOC, gross=40000, living=20000)],
                                 one_off_costs_twd=[{"month": 2, "amount_twd": 50000, "label": "輔具"}])
        rows = g["baseline"]["monthly_cashflow"]
        self.assertEqual(rows[0]["lump_and_annual_insurance_twd"], 300000)
        self.assertEqual(rows[1]["one_off_expense_twd"], 50000)
        self.assertEqual([r["net_cash_need_twd"] for r in rows], [30000 - 300000, 80000, 30000])
        self.assertEqual(rows[-1]["cumulative_net_need_twd"], -160000)
        for k in ("gross_care_twd", "living_twd", "public_service_offset_twd", "public_cash_subsidy_twd",
                  "recurring_insurance_twd", "recurring_surplus_twd", "required_capital_to_date_twd"):
            self.assertIn(k, rows[0])
        self.assertEqual(len(g["for_existing_engine"]["monthly_net_cash_need_twd"]), 3)

    def test_future_lump_cannot_fund_earlier_months(self):
        p = only(LTC, 0)
        p["benefits"][0].update(elimination_period_days=270, elimination_requires_continuous_eligibility=True)
        g = analyze_coverage_gap([p], [phase("a", 12, DOC, gross=20000)])
        e = g["expected_claims"]
        self.assertEqual(counted(g, "expected_claims", "ltc_lump")["months"], [10, 10])
        self.assertEqual(e["funding_gap_ignoring_timing_twd"], 0)
        self.assertEqual(e["funding_gap_twd"], 9 * 20000)

    def test_surplus_policy(self):
        p = only(LTC, 1)
        phases = [phase("a", 2, DOC, gross=10000), phase("b", 2, DOC, gross=50000)]
        keep = analyze_coverage_gap([p], phases)["expected_claims"]
        carry = analyze_coverage_gap([p], phases, surplus_policy="carry_forward")["expected_claims"]
        self.assertEqual(keep["funding_gap_twd"], 40000)
        self.assertEqual(carry["funding_gap_twd"], 0)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([p], phases, surplus_policy="spend")

    def test_multiple_policies_pay_together(self):
        ltc2 = copy.deepcopy(APPROVED)
        ltc2["policy_id"] = "P-LTC-2"
        dis = {"policy_id": "P-DIS", "name": "測試失能扶助（虛構）", "policy_type": "disability", "insurer": "測試",
               "status": "in_force", "issue_date": "2012-01-01",
               "clause_source": {"document": "x", "version": "1", "verified": True},
               "claim": {"exclusion_review": "none_apply"},
               "benefits": [{"benefit_id": "dis", "clause_ref": "第8條",
                             "trigger": {"conditions": [{"kind": "disability_grade_max", "max_grade": 6}]},
                             "payment": {"mode": "monthly", "amount_twd": 10000, "max_payments": 120},
                             "requires_status_continuation": True, "waiting_period_days": 0,
                             "elimination_period_days": 0,
                             "claim": {"status": "approved", "next_payment_month": 1,
                                       "amount_verified_equals_clause": True}}]}  # v1.2 human-verified flag
        g = analyze_coverage_gap([APPROVED, ltc2, dis], [phase("a", 6, {**DOC, "disability_grade": 3}, gross=100000)])
        self.assertEqual(g["baseline"]["recurring_insurance_twd"], 6 * 70000)
        self.assertEqual(g["baseline"]["lump_sum_insurance_twd"], 600000)


class V11PublicBenefitTests(unittest.TestCase):
    """P1-6: service offset vs after-the-fact cash subsidy, approval status and period."""

    def test_service_offset_approval_and_period(self):
        pb = [{"benefit_id": "care", "kind": "service_offset", "source": "ltc_benefits.estimate_service",
               "approval_status": "approved", "module_status": "estimate_from_confirmed_inputs",
               "monthly_amount_twd": 20000, "start_month": 2, "end_month": 3},
              {"benefit_id": "respite", "kind": "service_offset", "approval_status": "pending",
               "monthly_amount_twd": 5000}]
        g = analyze_coverage_gap([], [phase("a", 4, DOC, gross=40000)], public_benefits=pb)
        self.assertEqual([r["public_service_offset_twd"] for r in g["baseline"]["monthly_cashflow"]], [0, 20000, 20000, 0])
        self.assertEqual([r["public_service_offset_twd"] for r in g["with_potential"]["monthly_cashflow"]],
                         [5000, 25000, 25000, 5000])

    def test_unapproved_module_status_downgraded(self):
        pb = [{"benefit_id": "care", "kind": "service_offset", "source": "ltc_benefits.estimate_service",
               "approval_status": "approved", "module_status": "pending_confirmation", "monthly_amount_twd": 20000}]
        g = analyze_coverage_gap([], [phase("a", 2, DOC, gross=40000)], public_benefits=pb)
        self.assertEqual(g["baseline"]["monthly_cashflow"][0]["public_service_offset_twd"], 0)

    def test_residential_subsidy_is_cash_at_receipt(self):
        pb = [{"benefit_id": "res", "kind": "cash_subsidy", "source": "ltc_benefits.residential_month",
               "approval_status": "approved", "module_status": "estimate_from_confirmed_inputs",
               "payments": [{"month": 6, "amount_twd": 90000}]}]
        g = analyze_coverage_gap([], [phase("a", 6, DOC, gross=60000)], public_benefits=pb)
        rows = g["baseline"]["monthly_cashflow"]
        self.assertEqual([r["public_cash_subsidy_twd"] for r in rows], [0, 0, 0, 0, 0, 90000])
        self.assertEqual(g["baseline"]["funding_gap_twd"], 5 * 60000)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 6, DOC, gross=60000)], public_benefits=[
                {"benefit_id": "res", "kind": "service_offset", "source": "ltc_benefits.residential_month",
                 "approval_status": "approved", "monthly_amount_twd": 15000}])
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 6, DOC, gross=60000)], public_benefits=[
                {"benefit_id": "res", "kind": "cash_subsidy", "approval_status": "approved"}])

    def test_double_deduction_rejected(self):  # v1.2: legacy + structured now rejected even below gross
        net = {**phase("a", 2, DOC, gross=10000), "care_cost_basis": "net_of_public"}
        pb = [{"benefit_id": "care", "kind": "service_offset", "approval_status": "approved", "monthly_amount_twd": 5000}]
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [net], public_benefits=pb)
        with self.assertRaises(ValueError):  # v1 field plus structured entry exceed gross
            analyze_coverage_gap([], [phase("a", 2, DOC, gross=10000, offset=8000)], public_benefits=pb)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 2, DOC)], public_benefits=[
                {"benefit_id": "x", "kind": "cash_subsidy", "source": "ltc_benefits.estimate_service",
                 "approval_status": "approved", "payments": [{"month": 1, "amount_twd": 1}]}])
        self.assertEqual(analyze_coverage_gap([], [net])["baseline"]["funding_gap_twd"], 20000)


class V11ValidationTests(unittest.TestCase):
    """P1-7: remaining input-validation and cross-policy cases."""

    def test_missing_gross_care_cost(self):
        ph = phase("a", 2, DOC)
        del ph["gross_care_monthly"]
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [ph])
        self.assertIn("error", dispatch("insurance_coverage_gap", {"policies": [], "phases": [ph]}))

    def test_amount_unknown(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["payment"]["amount_twd"] = None
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "potentially_eligible")
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "with_potential", "ltc_monthly"))

    def test_limit_unknown_vs_unlimited(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["payment"] = {"mode": "monthly", "amount_twd": 30000}
        r = status(p, DOC, "ltc_monthly")
        self.assertEqual(r["status"], "potentially_eligible")
        self.assertIn("benefit period / remaining limit", r["missing"])
        p["benefits"][1]["payment"]["unlimited_while_eligible"] = True
        self.assertEqual(status(p, DOC, "ltc_monthly")["status"], "confirmed")

    def test_specialist_requirement(self):
        p = copy.deepcopy(LTC)
        p["benefits"][1]["trigger"]["conditions"][1]["requires_specialist"] = True
        r = status(p, DOC, "ltc_monthly")
        self.assertEqual(r["status"], "potentially_eligible")
        self.assertIn("specialist confirmation (cdr_min)", r["missing"])
        self.assertEqual(status(p, {**DOC, "assessed_by_specialist": True}, "ltc_monthly")["status"], "confirmed")
        both = {**DOC, "adl_dependent_items": ["bathing", "dressing", "walking"]}  # ADL path has no specialist flag
        self.assertEqual(status(p, both, "ltc_monthly")["status"], "confirmed")
        ci = copy.deepcopy(LTC)
        ci["benefits"][1]["trigger"] = {"conditions": [{"kind": "diagnosis_any", "icd_prefixes": ["G30"],
                                                         "requires_specialist": True}]}
        dx = {**DOC, "diagnoses": [{"icd": "G30.1", "specialist_confirmed": False}]}
        self.assertEqual(status(ci, dx, "ltc_monthly")["status"], "potentially_eligible")

    def test_new_invalid_inputs(self):
        for b_change in ({"claim": {"status": "maybe"}}, {"claim": {"next_payment_month": 0}},
                         {"elimination_requires_continuous_eligibility": "yes"}):
            p = copy.deepcopy(LTC)
            p["benefits"][1].update(b_change)
            with self.assertRaises(ValueError):
                validate_policy(p)
        with self.assertRaises(ValueError):
            validate_policy({**LTC, "unverified_fields": "amount"})
        for bad in ([{"month": 99, "amount_twd": 1}], [{"month": 1, "amount_twd": -1}]):
            with self.assertRaises(ValueError):
                analyze_coverage_gap([], [phase("a", 2, DOC)], one_off_costs_twd=bad)
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 2, DOC)], as_of="12/01/2026")

    def test_integration_public_benefits_from_modules(self):
        from willbridge.ltc_benefits import estimate_service, residential_month
        svc = estimate_service("care", 22990, cms=5, identity=3, approved=True, approved_remaining=24100,
                               eligible_tariff=22990, restricted_care=False, category_conditions_confirmed=True)
        res = residential_month(2026, 12, 31, 60000, approved_monthly=15000, standard_conditions_confirmed=True)
        pb = [{"benefit_id": "care", "kind": "service_offset", "source": "ltc_benefits.estimate_service",
               "approval_status": "approved", "module_status": svc["status"],
               "monthly_amount_twd": svc["estimated_offset_twd"], "end_month": 6},
              {"benefit_id": "res", "kind": "cash_subsidy", "source": "ltc_benefits.residential_month",
               "approval_status": "approved", "module_status": res["status"],
               "payments": [{"month": 12, "amount_twd": res["recognized_offset_twd"] * 6}]}]
        phases = [phase("home", 6, DOC, gross=22990, living=30000), phase("facility", 6, DOC, gross=60000)]
        g = analyze_coverage_gap([], phases, public_benefits=pb)
        rows = g["baseline"]["monthly_cashflow"]
        self.assertEqual(rows[0]["net_cash_need_twd"], 22990 + 30000 - 19312)
        self.assertEqual(rows[11]["public_cash_subsidy_twd"], 90000)


class V12AnchorTests(unittest.TestCase):
    """v1.2: a confirmed phase after an assumed phase still enters baseline/expected from that phase."""

    def test_confirmed_phase_after_assumed_phase(self):
        assumed = {**DOC, "basis": "scenario_assumption"}
        g = analyze_coverage_gap([only(LTC, 1)], [phase("assumed", 3, assumed), phase("documented", 3, DOC)])
        c = counted(g, "expected_claims", "ltc_monthly")
        self.assertEqual((c["months"], c["total_twd"]), ([4, 6], 90000))  # v1.1 counted nothing here
        self.assertEqual(counted(g, "with_potential", "ltc_monthly")["months"], [1, 6])


if __name__ == "__main__":
    unittest.main()


class V12PublicOffsetDedupTests(unittest.TestCase):
    """v1.2 fix 1: legacy phase offset and structured service_offset never stack; module_status gate."""

    SVC = {"benefit_id": "svc", "kind": "service_offset", "source": "ltc_benefits.estimate_service",
           "approval_status": "approved", "module_status": "estimate_from_confirmed_inputs",
           "monthly_amount_twd": 10000}

    def test_legacy_and_structured_same_month_rejected(self):
        # reviewer case: gross 50,000, legacy 10,000 + structured 10,000 for the same period
        with self.assertRaises(ValueError) as cm:
            analyze_coverage_gap([], [phase("a", 6, DOC, gross=50000, offset=10000)], public_benefits=[self.SVC])
        self.assertIn("重複", str(cm.exception))

    def test_overlap_rejected_even_if_structured_is_pending(self):
        pb = [{**self.SVC, "approval_status": "pending"}]
        with self.assertRaises(ValueError):
            analyze_coverage_gap([], [phase("a", 6, DOC, gross=50000, offset=10000)], public_benefits=pb)

    def test_non_overlapping_periods_allowed_and_counted_once(self):
        phases = [phase("legacy", 3, DOC, gross=50000, offset=10000), phase("new", 3, DOC, gross=50000)]
        g = analyze_coverage_gap([], phases, public_benefits=[{**self.SVC, "start_month": 4}])
        self.assertEqual([r["public_service_offset_twd"] for r in g["baseline"]["monthly_cashflow"]], [10000] * 6)
        self.assertEqual(g["baseline"]["funding_gap_twd"], 6 * 40000)
        with self.assertRaises(ValueError):  # one month of overlap is enough to reject
            analyze_coverage_gap([], phases, public_benefits=[{**self.SVC, "start_month": 3}])

    def test_single_source_each(self):
        legacy = analyze_coverage_gap([], [phase("a", 6, DOC, gross=50000, offset=10000)])
        new = analyze_coverage_gap([], [phase("a", 6, DOC, gross=50000)], public_benefits=[self.SVC])
        for g in (legacy, new):
            self.assertEqual(g["baseline"]["monthly_cashflow"][0]["public_service_offset_twd"], 10000)
            self.assertEqual(g["baseline"]["funding_gap_twd"], 6 * 40000)

    def test_estimate_service_without_module_status_not_in_baseline(self):
        pb = [{k: v for k, v in self.SVC.items() if k != "module_status"}]
        g = analyze_coverage_gap([], [phase("a", 2, DOC, gross=50000)], public_benefits=pb)
        self.assertEqual(g["baseline"]["monthly_cashflow"][0]["public_service_offset_twd"], 0)
        self.assertEqual(g["expected_claims"]["monthly_cashflow"][0]["public_service_offset_twd"], 0)
        self.assertEqual(g["with_potential"]["monthly_cashflow"][0]["public_service_offset_twd"], 10000)
        self.assertTrue(any("svc" in w and "estimate_from_confirmed_inputs" in w for w in g["warnings"]))

    def test_residential_without_module_status_not_in_baseline(self):
        pb = [{"benefit_id": "res", "kind": "cash_subsidy", "source": "ltc_benefits.residential_month",
               "approval_status": "approved", "payments": [{"month": 2, "amount_twd": 90000}]}]
        g = analyze_coverage_gap([], [phase("a", 2, DOC, gross=60000)], public_benefits=pb)
        self.assertEqual(g["baseline"]["monthly_cashflow"][1]["public_cash_subsidy_twd"], 0)
        self.assertEqual(g["with_potential"]["monthly_cashflow"][1]["public_cash_subsidy_twd"], 90000)

    def test_missing_approval_status_not_in_baseline(self):
        pb = [{k: v for k, v in self.SVC.items() if k != "approval_status"}]
        g = analyze_coverage_gap([], [phase("a", 2, DOC, gross=50000)], public_benefits=pb)
        self.assertEqual(g["baseline"]["monthly_cashflow"][0]["public_service_offset_twd"], 0)
        self.assertEqual(g["with_potential"]["monthly_cashflow"][0]["public_service_offset_twd"], 10000)
        with self.assertRaises(ValueError):  # an invalid value is still an error
            analyze_coverage_gap([], [phase("a", 2, DOC)], public_benefits=[{**self.SVC, "approval_status": "ok"}])


class V12ApprovedAmountTests(unittest.TestCase):
    """v1.2 fix 2: baseline needs a confirmed approved amount (or a human-verified clause amount)."""

    def _policy(self, claim):
        p = copy.deepcopy(LTC)
        for b in p["benefits"]:
            b["claim"] = dict(claim)
        return p

    def test_approved_status_without_amount_goes_to_expected(self):
        p = self._policy({"status": "approved", "next_payment_month": 1})
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertIsNone(counted(g, "baseline", "ltc_monthly"))
        self.assertIsNone(counted(g, "baseline", "ltc_lump"))
        self.assertEqual(g["baseline"]["recurring_insurance_twd"], 0)
        self.assertEqual(g["baseline"]["lump_sum_insurance_twd"], 0)
        self.assertEqual(counted(g, "expected_claims", "ltc_monthly")["total_twd"], 360000)
        self.assertEqual(counted(g, "expected_claims", "ltc_lump")["total_twd"], 300000)
        self.assertEqual(g["baseline"]["funding_gap_twd"], 12 * 50000)

    def test_paid_status_without_amount_not_in_baseline(self):
        p = only(self._policy({"status": "paid", "next_payment_month": 2}), 1)
        g = analyze_coverage_gap([p], [phase("a", 6, DOC)])
        self.assertIsNone(counted(g, "baseline", "ltc_monthly"))
        self.assertIsNotNone(counted(g, "expected_claims", "ltc_monthly"))

    def test_approved_amount_used_in_baseline(self):
        p = only(self._policy({"status": "approved", "next_payment_month": 1, "approved_amount_twd": 25000}), 1)
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertEqual(counted(g, "baseline", "ltc_monthly")["total_twd"], 12 * 25000)  # approved, not clause 30,000

    def test_verified_flag_allows_clause_amount(self):
        p = only(self._policy({"status": "approved", "next_payment_month": 1,
                               "amount_verified_equals_clause": True}), 1)
        g = analyze_coverage_gap([p], [phase("a", 12, DOC)])
        self.assertEqual(counted(g, "baseline", "ltc_monthly")["total_twd"], 360000)

    def test_flag_false_or_missing_schedule_not_enough(self):
        for claim in ({"status": "approved", "next_payment_month": 1, "amount_verified_equals_clause": False},
                      {"status": "approved", "approved_amount_twd": 30000},
                      {"status": "in_review", "approved_amount_twd": 30000, "next_payment_month": 1}):
            g = analyze_coverage_gap([only(self._policy(claim), 1)], [phase("a", 6, DOC)])
            self.assertIsNone(counted(g, "baseline", "ltc_monthly"), claim)

    def test_flag_must_be_boolean(self):
        with self.assertRaises(ValueError):
            validate_policy(self._policy({"status": "approved", "amount_verified_equals_clause": "yes"}))

    def test_baseline_note_explains_exclusion(self):
        p = only(self._policy({"status": "approved", "next_payment_month": 1}), 1)
        g = analyze_coverage_gap([p], [phase("a", 3, DOC)])
        text = json.dumps(g, ensure_ascii=False)
        self.assertIn("核准金額未確認", text)
