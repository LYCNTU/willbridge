"""第三批：前端所需的後端欄位、收益口徑、客戶資料一致性、dev_server 路由、AI 建檔未知欄位，以及前端頁面靜態檢查。
客戶皆為虛構示範資料。"""
import copy
import importlib.util
import json
import math
import re
import unittest
from dataclasses import asdict
from pathlib import Path

from tests.test_api_agent import FakeBedrock, amount, clean_env, final, last_result, tool_use
from tests.test_care_pipeline_records import build, household, service, with_records
from willbridge import api_service as svc
from willbridge import client_profile as cpf
from willbridge import toolkit as tk

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
Z = {"client_id": "zhang_handout_2026", "member_id": "mr", "scenario_id": "sim_mr_dementia_at_70"}


def run(name, args=None, ctx=Z, detail="full"):
    s = tk.ToolSession(tk.resolve_context(ctx.get("client_id"), ctx.get("member_id"), ctx.get("scenario_id")))
    return tk.execute_tool(name, args or {}, s, detail=detail)


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def peak(xs):
    cum = top = 0
    for x in xs:
        cum += x
        top = max(top, cum)
    return top


class CareSummaryTests(unittest.TestCase):
    def test_yearly_and_nominal_are_backend_aggregates(self):
        out = run("care_funding_pipeline")
        self.assertTrue(out["ok"], out.get("error"))
        d, cf = out["data"], out["full_result"]
        m = cf["monthly"]
        self.assertEqual(len(d["yearly"]), math.ceil(len(m) / 12))
        self.assertEqual(sum(y["net_twd"] for y in d["yearly"]), sum(r["net_cash_need_twd"] for r in m))
        self.assertEqual(sum(y["gross_twd"] for y in d["yearly"]), sum(r["gross_care_twd"] for r in m))
        self.assertEqual(sum(y["nominal_base_twd"] for y in d["yearly"]), sum(cf["nominal"]["base_twd"]))
        ns = d["nominal_summary"]
        self.assertEqual((ns["base"]["rate"], ns["stress"]["rate"]), (0.02, 0.03))
        self.assertEqual(ns["base"]["total_twd"], sum(cf["nominal"]["base_twd"]))
        self.assertEqual(ns["stress"]["peak_cumulative_twd"], peak(cf["nominal"]["stress_twd"]))
        self.assertGreater(ns["stress"]["total_twd"], ns["base"]["total_twd"])

    def test_no_approval_data_is_not_ineligibility(self):
        d = run("care_funding_pipeline")["data"]
        self.assertEqual(d["public_benefit_status"]["code"], "none_provided")
        self.assertIn("尚未確認給付，本次未納入", d["public_benefit_status"]["message"])
        self.assertIn("不代表不符合長照資格", d["public_benefit_status"]["message"])
        self.assertEqual(d["insurance_status"]["code"], "none_provided")

    def test_status_with_approved_or_pending_records(self):
        ok = tk._cf_summary(build(with_records(household(), [service()])))
        self.assertEqual(ok["public_benefit_status"]["code"], "confirmed_included")
        pend = tk._cf_summary(build(with_records(household(), [service(status="pending")])))
        self.assertEqual(pend["public_benefit_status"]["code"], "pending_not_included")

    def test_beyond_300_months_flagged_in_summary(self):
        d = run("care_funding_pipeline", ctx={**Z, "scenario_id": "sim_mr_dementia_at_70_to_90"})["data"]
        self.assertEqual(d["months_beyond_step3"], 60)
        self.assertTrue(d["yearly"][-1]["beyond_step3_months"] > 0)
        self.assertIn("beyond_step3_horizon", {x["code"] for x in d["limitations"]})


class RevenueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = run("product_sets_plan", {"directions": ["A", "C"]}, detail="summary")

    def test_breakdown_reconciles_and_retained_not_new(self):
        self.assertTrue(self.out["ok"], self.out.get("error"))
        for s in self.out["data"]["sets"]:
            rb, bre = s["revenue_breakdown"], s["bank_revenue_estimate"]
            self.assertTrue(rb["reconciles_with_product_sets"], s["set_id"])
            self.assertEqual(rb["product_sets_fund_distribution_twd"], bre["fund_distribution_twd"])
            self.assertEqual(rb["bank_new_revenue_annual_twd"], rb["trust_management_fee_twd"] + rb["new_fund_distribution_twd"])
            self.assertEqual(rb["trust_management_fee_twd"], bre["trust_fee_twd"])
            self.assertIn("示範估算", rb["basis"])

    def test_set_a_has_no_new_fund_revenue(self):
        a = next(s for s in self.out["data"]["sets"] if s["set_id"] == "A")
        self.assertEqual(a["revenue_breakdown"]["new_fund_holdings_twd"], 0)
        self.assertEqual(a["revenue_breakdown"]["new_fund_distribution_twd"], 0)

    def test_client_trust_fee_quote_is_same_amount_not_added(self):
        for s in self.out["data"]["sets"]:
            rb = s["revenue_breakdown"]
            for q in rb["client_cost_requires_quote"]:
                if q["kind"] == "trust_management_fee":
                    self.assertEqual(q["indicative_twd"], rb["trust_management_fee_twd"])


class ProfileTests(unittest.TestCase):
    def test_client_record_is_the_data_file(self):
        for cid, f in (("C-0001", "demo_client.json"), ("C-0002", "demo_client_chen.json")):
            out = run("get_client_profile", ctx={"client_id": cid})
            self.assertEqual(out["data"]["client_record"], json.loads((ROOT / "data" / f).read_text(encoding="utf-8")))

    def test_chen_supervisor_absent_means_unknown(self):
        out = run("get_client_profile", ctx={"client_id": "C-0002"})
        self.assertNotIn("trust_supervisor", out["data"]["client_record"]["wishes"])
        self.assertIn("wishes.trust_supervisor", out["data"]["unknown_fields"])

    def test_list_clients_has_members_and_scenarios(self):
        z = next(c for c in cpf.list_clients() if c["client_id"] == "zhang_handout_2026")
        self.assertEqual({m["id"] for m in z["members"]}, {"mr", "mrs"})
        self.assertIn({"id": "sim_mr_dementia_at_70", "member": "mr"},
                      [{k: s[k] for k in ("id", "member")} for s in z["scenarios"]])
        _, idx = 200, svc.tool_index()
        self.assertIn("scenarios", next(c for c in idx["clients"] if c["client_id"] == "zhang_handout_2026"))


class AgentBodyTests(unittest.TestCase):
    def setUp(self):
        clean_env(self)

    def test_agent_body_carries_pending_review_and_limitations(self):
        def script(n, kw):
            if n == 1:
                return tool_use("care_funding_pipeline", {})
            a = amount(last_result(kw)[0], "funding_gap_twd")
            return final(f"缺口 {a['value']:,} 元 [{a['ref']}]。")
        st, b = svc.handle_agent_request({"message": "缺口？", **Z, "scenario_id": "sim_mr_dementia_at_70_to_90"},
                                         bedrock=FakeBedrock(script))
        self.assertEqual(st, 200, b)
        self.assertIsInstance(b["human_review_required"], list)
        self.assertTrue(b["human_review_required"])
        self.assertIn("beyond_step3_horizon", {x["code"] for x in b["limitations"]})

    def test_lin_pending_discrepancies_reach_agent_body(self):
        def script(n, kw):
            return tool_use("get_client_profile", {}) if n == 1 else final("請顧問確認資料差異。")
        st, b = svc.handle_agent_request({"message": "資料？", "client_id": "C-0001"}, bedrock=FakeBedrock(script))
        self.assertTrue(any("待組員確認" in x for x in b["pending_confirmation"]))


class DevServerAndExtractTests(unittest.TestCase):
    def test_dev_server_routes_extract(self):
        mod = load_module(ROOT / "scripts" / "dev_server.py", "dev_server_under_test")
        required = {"/api/tool", "/api/agent", "/api/extract"}                     # 第二、三批的必要端點：不得消失
        self.assertTrue(required <= set(mod.APIS), required - set(mod.APIS))
        # 目前完整的路由（V3 的 /api/plan、V6 的 /api/assist、照護引擎橋接的 /api/care）；新增或移除端點時要同步更新這裡與 vercel 的 api/*.py
        self.assertEqual(set(mod.APIS), required | {"/api/plan", "/api/assist", "/api/care"})
        for path in mod.APIS:                                                      # 每個路由都要有對應的 Vercel 函式檔
            self.assertTrue((ROOT / "api" / f"{path.rsplit('/', 1)[1]}.py").exists(), path)

    def test_extract_keeps_unknown_policy_fields_null(self):
        ex = load_module(ROOT / "api" / "extract.py", "extract_under_test")
        out = ex.normalize({"type": "policy", "items": [], "policies": [{"name": "測試保單（虛構）", "sum_assured": 1000000,
                                                                          "single_premium": False}],
                            "fields": {}, "checks": [], "warnings": []}, "x.pdf", "model", False)
        p = out["policies"][0]
        for k in ("premium_paid", "issue_date", "insured_age_at_issue", "beneficiaries", "ill_at_issue", "financed_by_loan"):
            self.assertIsNone(p[k], k)
            self.assertIn(k, p["unknown_fields"])
        self.assertIs(p["single_premium"], False)  # 文件有寫的值保留
        self.assertNotIn("single_premium", p["unknown_fields"])


# 公開檔案（public/）的憑證掃描。要分清楚三種東西：
#   1) 環境變數名稱（WILLBRIDGE_API_TOKEN）與 HTTP header 名稱（X-WillBridge-Token）：只是名稱，前端需要它們來傳遞「使用者執行時輸入」的權杖，可以出現。
#   2) AWS 憑證名稱（AWS_SECRET_ACCESS_KEY 等）與金鑰格式（AKIA／ASIA、Bearer、私鑰區塊）：前端完全不需要，一律禁止。
#   3) 寫死的權杖值（名稱後面直接接字串常值）：禁止；名稱後面接變數或樣板（例如 "X-WillBridge-Token": t）才允許。
FORBIDDEN_AWS_NAMES = ("AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID", "AWS_SESSION_TOKEN")
SECRET_PATTERNS = (
    ("AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("aws_secret", re.compile(r"aws_secret", re.I)),
    ("寫死的權杖值", re.compile(r"""(?:WILLBRIDGE_API_TOKEN|X-WillBridge-Token)["']?\s*[:=]\s*["'`][^"'`$\s]{4,}""", re.I)),
    ("Bearer 權杖", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    ("私鑰區塊", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


def secret_violations(text):
    return [n for n in FORBIDDEN_AWS_NAMES if n in text] + [name for name, rx in SECRET_PATTERNS if rx.search(text)]


class StaticFrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = (PUBLIC / "index.html").read_text(encoding="utf-8")
        cls.hncb = (PUBLIC / "hncb.html").read_text(encoding="utf-8")

    def test_hncb_no_longer_embeds_client_data(self):
        for s in ("長子接班", '"ill_at_issue":true', '"market_value":90000000', "const CLIENTS"):
            self.assertNotIn(s, self.hncb, s)
        self.assertIn("get_client_profile", self.hncb)
        self.assertIn('src="workbench.js"', self.hncb)

    def test_index_uses_shared_client_context(self):
        self.assertIn('src="workbench.js"', self.index)
        self.assertIn('data-tab="tHouse"', self.index)
        self.assertIn("api.agent(c, q", self.index)
        self.assertNotIn("JSON.stringify({ message: q })", self.index)
        self.assertNotIn("已連上 Amazon Bedrock\" :", self.index)

    def test_inline_quick_mode_data_matches_backend(self):
        m = re.search(r"const CHEN = (\{.*?\});\n", self.index)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads(m.group(1)), json.loads((ROOT / "data" / "demo_client_chen.json").read_text(encoding="utf-8")))
        snap = (PUBLIC / "snapshot.js").read_text(encoding="utf-8")
        client = json.loads(snap[snap.index("=") + 1:].strip().rstrip(";"))["client"]
        self.assertEqual(client, asdict(cpf.load_quick_client("C-0001")))

    def test_no_secrets_or_tokens_in_public_files(self):
        files = list(PUBLIC.glob("*.js")) + list(PUBLIC.glob("*.html"))
        self.assertTrue(files)
        for f in files:
            self.assertEqual(secret_violations(f.read_text(encoding="utf-8")), [], f.name)

    def test_secret_scanner_flags_real_credentials_and_hardcoded_tokens(self):
        bad = [
            'const AWS_SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY";',
            "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE", "ASIAIOSFODNN7EXAMPLE", "AWS_SESSION_TOKEN=IQoJb3JpZ2luX2Vj",
            'fetch(u, { headers: { "X-WillBridge-Token": "prod-secret-123" } })',
            "headers: { 'X-WillBridge-Token': 'prod-secret-123' }",
            'const WILLBRIDGE_API_TOKEN = "abcd1234";', "WILLBRIDGE_API_TOKEN='abcd1234'",
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345", "-----BEGIN RSA PRIVATE KEY-----",
        ]
        for text in bad:
            self.assertTrue(secret_violations(text), text)

    def test_secret_scanner_allows_names_and_runtime_supplied_tokens(self):
        ok = [
            'headers: { ...h, "X-WillBridge-Token": t }',                      # header 名稱＋變數
            "headers: { 'X-WillBridge-Token': `${tok}` }",                     # header 名稱＋樣板
            "// 伺服器設定 WILLBRIDGE_API_TOKEN 時，/api/plan 需要 X-WillBridge-Token",   # 環境變數名稱出現在說明
            "const t = sessionStorage.getItem(TOKEN_KEY);",
            "這個伺服器需要存取權杖（X-WillBridge-Token）",
        ]
        for text in ok:
            self.assertEqual(secret_violations(text), [], text)

    def test_front_end_token_comes_from_user_input_not_source(self):
        hn = (PUBLIC / "huanan.html").read_text(encoding="utf-8")
        self.assertIn('"X-WillBridge-Token": t', hn)                           # 值來自變數
        self.assertIn("sessionStorage.getItem(TOKEN_KEY)", hn)
        self.assertIn("window.prompt(", hn)                                    # 權杖由使用者在執行時輸入，只存在該分頁


if __name__ == "__main__":
    unittest.main()
