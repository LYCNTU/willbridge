"""第二批：共同工具層（客戶識別、工具白名單、模式分離、詳細模式強制經過 care_pipeline、金額追溯、結構化錯誤）。
林董、陳董、張姓案例皆為虛構示範資料。"""
import json
import unittest
from unittest import mock

from willbridge import agent
from willbridge import care_pipeline as cp
from willbridge import insurance_analysis as ins
from willbridge import toolkit as tk

Z = {"client_id": "zhang_handout_2026", "member_id": "mr", "scenario_id": "sim_mr_dementia_at_70"}
LIN, CHEN = {"client_id": "C-0001"}, {"client_id": "C-0002"}


def session(ctx):
    return tk.ToolSession(tk.resolve_context(ctx.get("client_id"), ctx.get("member_id"), ctx.get("scenario_id")))


def run(name, args=None, ctx=LIN, channel="api"):
    s = session(ctx)
    return tk.execute_tool(name, args or {}, s, channel=channel), s


class ContextTests(unittest.TestCase):
    def test_missing_or_unknown_client_rejected(self):
        for cid in (None, "", "  ", "C-9999", 7):
            with self.assertRaises(tk.ToolError) as e:
                tk.resolve_context(cid)
            self.assertEqual(e.exception.code, "client_invalid")

    def test_quick_rejects_member_and_scenario(self):
        with self.assertRaises(tk.ToolError):
            tk.resolve_context("C-0001", "mr", None)
        with self.assertRaises(tk.ToolError):
            tk.resolve_context("C-0002", None, "sim_mr_dementia_at_70")

    def test_detailed_requires_matching_member_and_scenario(self):
        for m, sc in ((None, None), ("mr", None), (None, "sim_mr_dementia_at_70"), ("mrs", "sim_mr_dementia_at_70"),
                      ("grandson", "sim_mr_dementia_at_70"), ("mr", "nope")):
            with self.assertRaises(tk.ToolError, msg=f"{m}/{sc}") as e:
                tk.resolve_context("zhang_handout_2026", m, sc)
            self.assertEqual(e.exception.code, "context_invalid")
        ctx = tk.resolve_context(**Z)
        self.assertEqual((ctx["mode"], ctx["member_id"]), ("detailed", "mr"))


class ArgumentTests(unittest.TestCase):
    def test_identity_and_data_arguments_rejected(self):
        for args in ({"client_id": "C-0002"}, {"member_id": "mrs"}, {"case": {}}, {"policies": []},
                     {"care_funding": {"result_type": "CareFundingResult"}}, {"public_benefits": []}):
            out, s = run("care_funding_pipeline", args, Z)
            self.assertFalse(out["ok"], args)
            self.assertEqual(out["error"]["code"], "forbidden_argument")
            self.assertEqual(s.ctx, tk.resolve_context(**Z))
            self.assertEqual(out["amounts"], [])

    def test_unknown_bad_and_missing_arguments(self):
        self.assertEqual(run("plan_trust", {"care_years": 99})[0]["error"]["code"], "invalid_argument")
        self.assertEqual(run("plan_trust", {"foo": 1})[0]["error"]["code"], "invalid_argument")
        self.assertEqual(run("trigger_verify", {})[0]["error"]["code"], "invalid_argument")
        self.assertEqual(run("care_funding_pipeline", {"care_cost_growth": 0.5}, Z)[0]["error"]["code"], "invalid_argument")
        self.assertEqual(run("product_sets_plan", {"params": {"care_cost_growth": 0.0}}, Z)[0]["error"]["code"],
                         "invalid_argument")
        self.assertEqual(run("product_sets_plan", {"params": {"mc_sims": 100000}}, Z)[0]["error"]["code"],
                         "invalid_argument")


class ModeTests(unittest.TestCase):
    def test_quick_and_detailed_not_mixed(self):
        self.assertEqual(run("plan_trust", {}, Z)[0]["error"]["code"], "mode_mismatch")
        self.assertEqual(run("care_funding_pipeline", {}, LIN)[0]["error"]["code"], "mode_mismatch")
        self.assertEqual(run("product_sets_plan", {}, CHEN)[0]["error"]["code"], "mode_mismatch")

    def test_whitelist(self):
        self.assertEqual(run("rm_rf")[0]["error"]["code"], "unknown_tool")
        self.assertEqual(run("list_clients", channel="agent")[0]["error"]["code"], "tool_not_allowed")
        self.assertTrue(run("list_clients")[0]["ok"])

    def test_agent_specs_per_mode(self):
        quick = {t["toolSpec"]["name"] for t in tk.agent_tool_specs("quick")}
        detailed = {t["toolSpec"]["name"] for t in tk.agent_tool_specs("detailed")}
        self.assertTrue(set(tk.LEGACY_NAMES) <= quick)
        self.assertTrue({"care_funding_pipeline", "insurance_coverage_gap", "insurance_evaluate_policy",
                         "product_sets_plan", "product_sets_data_issues"} <= detailed)
        self.assertNotIn("plan_trust", detailed)
        self.assertNotIn("care_funding_pipeline", quick)
        self.assertNotIn("list_clients", quick | detailed)
        # 組員原本的 8 個工具規格保留
        self.assertEqual([t["toolSpec"]["name"] for t in agent.TOOL_SPECS],
                         ["plan_trust", "incapacity_stress_test", "estate_tax_estimate", "tax_risk_lint", "check_action",
                          "trigger_verify", "behavior_scan", "search_hua_nan_products"])


class QuickModeTests(unittest.TestCase):
    def test_plan_trust_matches_original_engine(self):
        out, _ = run("plan_trust", {"health": "early_cognitive"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"]["trust_total"], agent.dispatch("plan_trust", {"health": "early_cognitive"})["trust_total"])
        self.assertTrue(any("情境試算" in x for x in out["human_review_required"]))  # 健康狀態非客戶資料

    def test_lin_and_chen_not_mixed(self):
        lin, s1 = run("estate_tax_estimate", {"death_date": "2027-03-01"}, LIN)
        chen, s2 = run("estate_tax_estimate", {"death_date": "2027-03-01"}, CHEN)
        self.assertEqual(lin["data"]["estate_tax"]["gross_estate"], 205_000_000)
        self.assertEqual(chen["data"]["estate_tax"]["gross_estate"], 275_000_000)
        self.assertEqual({e["client_id"] for e in s1.ledger}, {"C-0001"})
        self.assertEqual({e["client_id"] for e in s2.ledger}, {"C-0002"})
        self.assertTrue(any("wishes.trust_supervisor" in x for x in chen["pending_confirmation"]))
        self.assertTrue(any("待組員確認" in x for x in lin["pending_confirmation"]))

    def test_demo_files_not_borrowed_from_lin(self):
        for name, args in (("trigger_verify", {"scenario": "activated"}), ("behavior_scan", {}),
                           ("incapacity_stress_test", {"with_plan": True})):
            out, _ = run(name, args, CHEN)
            self.assertEqual(out["error"]["code"], "missing_data", name)
        self.assertEqual(run("trigger_verify", {"scenario": "activated"})[0]["data"]["decision"]["state"], "ACTIVATED")

    def test_move_to_trust_must_use_own_assets(self):
        self.assertEqual(run("incapacity_stress_test", {"move_to_trust": {"Z9": 100}})[0]["error"]["code"],
                         "invalid_argument")


class DetailedModeTests(unittest.TestCase):
    def test_pipeline_tool_is_the_care_pipeline(self):
        out, _ = run("care_funding_pipeline", {}, Z)
        cf = cp.build_care_funding_for_client("zhang_handout_2026", member_id="mr", scenario_id="sim_mr_dementia_at_70")
        self.assertTrue(out["ok"])
        self.assertEqual(out["result_id"], cf["result_id"])
        self.assertEqual(out["data"]["funding_gap_twd"], cf["funding_gap_twd"])
        self.assertEqual((out["context"]["member_id"], out["context"]["scenario_id"]), ("mr", "sim_mr_dementia_at_70"))

    def test_product_sets_uses_the_single_care_funding_result(self):
        with mock.patch.object(cp, "build_care_funding", wraps=cp.build_care_funding) as b, \
                mock.patch.object(ins, "analyze_coverage_gap", wraps=ins.analyze_coverage_gap) as g:
            s = session(Z)
            o1 = tk.execute_tool("care_funding_pipeline", {}, s)
            o2 = tk.execute_tool("insurance_coverage_gap", {}, s)
            o3 = tk.execute_tool("product_sets_plan", {"directions": ["A"]}, s)
        self.assertTrue(o1["ok"] and o2["ok"] and o3["ok"], (o1.get("error"), o2.get("error"), o3.get("error")))
        self.assertEqual(b.call_count, 1)
        self.assertEqual(g.call_count, 1)  # STEP 3 只算一次
        self.assertEqual(o2["result_id"], o1["result_id"])
        self.assertEqual(o3["data"]["care"]["care_funding_id"], o1["result_id"])
        self.assertEqual(o3["data"]["care"]["reserve_twd"], o1["data"]["funding_gap_twd"])
        self.assertEqual(o3["data"]["care"]["care_source"], "care_pipeline")

    def test_no_policy_data_is_reported_not_invented(self):
        out, _ = run("insurance_evaluate_policy", {"policy_id": "P1", "phase_id": "moderate_70_80"}, Z)
        self.assertEqual(out["error"]["code"], "missing_data")

    def test_data_issues(self):
        out, _ = run("product_sets_data_issues", {}, Z)
        self.assertIn("kyc_missing", {i["code"] for i in out["data"]["issues"]})

    def test_ltc_reference_estimate_not_used_in_care_funding(self):
        s = session(Z)
        ref = tk.execute_tool("ltc_benefit_estimate", {"kind": "service", "category": "care", "gross": 30000, "cms": 5,
                                                       "identity": 3, "approved": True, "approved_remaining": 24100,
                                                       "eligible_tariff": 25000, "restricted_care": False,
                                                       "category_conditions_confirmed": True}, s)
        self.assertEqual(ref["data"]["estimated_offset_twd"], 20244)
        self.assertEqual((ref["data"]["status"], ref["data"]["used_in_care_funding"]),
                         ("reference_only_unverified_inputs", False))
        cf_out = tk.execute_tool("care_funding_pipeline", {}, s)
        cf = cp.build_care_funding_for_client("zhang_handout_2026", member_id="mr", scenario_id="sim_mr_dementia_at_70")
        self.assertEqual(cf_out["data"]["funding_gap_twd"], cf["funding_gap_twd"])
        self.assertEqual(cf_out["data"]["public_benefit_source"], "none")


class TraceTests(unittest.TestCase):
    def test_every_amount_traceable(self):
        out, s = run("care_funding_pipeline", {}, Z)
        led = s.ledger
        self.assertTrue(led)
        self.assertEqual([a["ref"] for a in out["amounts"]], [e["ref"] for e in led])
        for e in led:
            self.assertEqual((e["client_id"], e["member_id"], e["scenario_id"], e["unit"], e["result_id"]),
                             ("zhang_handout_2026", "mr", "sim_mr_dementia_at_70", "TWD", out["result_id"]))
            self.assertTrue(e["field"] and e["version"] and e["value_basis"])
        fields = {e["field"]: e for e in led}
        self.assertEqual(fields["funding_gap_twd"]["value_basis"], "today_value")
        self.assertEqual(fields["approximation.constant_monthly_twd"]["value_basis"], "approximation_not_detailed")

    def test_answer_amount_verification(self):
        out, s = run("care_funding_pipeline", {}, Z)
        e = next(x for x in s.ledger if x["field"] == "funding_gap_twd")
        v, r = e["value"], e["ref"]
        self.assertGreater(v, 0)
        ok = lambda t: tk.verify_answer_amounts(t, s.ledger)
        self.assertEqual(ok(f"資金缺口 {v:,} 元 [{r}]")["status"], "passed")
        self.assertEqual(ok(f"約 {round(v / 10000):,} 萬元 [{r}]")["status"], "passed")
        self.assertEqual(ok("請顧問確認補件。")["status"], "passed")
        for text, reason in ((f"資金缺口 {v:,} 元", "missing_citation"), (f"{v + 100000:,} 元 [{r}]", "value_mismatch"),
                             (f"{v:,} 元 [R99999]", "unknown_reference"), (f"合計 {2 * v:,} 元 [{r}]", "value_mismatch"),
                             (f"NT$ {v:,} [{r}] 另需 300 萬", "missing_citation")):
            c = ok(text)
            self.assertEqual(c["status"], "failed", text)
            self.assertIn(reason, {i["reason"] for i in c["issues"]}, text)

    def test_errors_structured_and_sanitized(self):
        with mock.patch.object(cp, "build_care_funding", side_effect=RuntimeError("secret arn:aws:iam::123456789012:role/x")):
            out, _ = run("care_funding_pipeline", {}, Z)
        self.assertEqual(out["error"]["code"], "internal_error")
        self.assertNotIn("arn:aws", json.dumps(out, ensure_ascii=False))
        self.assertEqual(out["amounts"], [])
        with mock.patch.object(cp, "build_care_funding", side_effect=ValueError("資料不完整")):
            self.assertEqual(run("care_funding_pipeline", {}, Z)[0]["error"]["code"], "invalid_input")

    def test_sessions_do_not_share_ledgers(self):
        _, s1 = run("estate_tax_estimate", {"death_date": "2027-03-01"}, LIN)
        _, s2 = run("estate_tax_estimate", {"death_date": "2027-03-01"}, CHEN)
        self.assertEqual(s2.ledger[0]["ref"], "R1")
        self.assertFalse({e["result_id"] for e in s1.ledger} & {e["result_id"] for e in s2.ledger})


if __name__ == "__main__":
    unittest.main()
