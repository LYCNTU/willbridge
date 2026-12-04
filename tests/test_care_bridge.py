"""Python 照護引擎橋接（willbridge/care_bridge.py、api/care.py）的回歸測試。

- 不連外部網路、不呼叫 Bedrock、不需要 AWS 憑證。
- 跨語言端到端測試用 node 執行 tests/e2e_care_schedule.js（健康資料 → 情境 → 套用 Python 費率 → 逐年現金流），再把它的照護時間軸
  交給 Python 的 care_pipeline；沒有安裝 Node.js 時略過（SKIPPED，不是通過）。
- 範圍：沒有已核定的政府給付與條款層級的保單資料，Python 端不抵扣任何給付或理賠；這裡也驗證這個限制有被如實回傳。
客戶皆為虛構示範資料。
"""
import importlib.util
import json
import os
import shutil
import subprocess
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from willbridge import api_service as svc, care_bridge, care_costs, client_profile as cpf, ltc_benefits

ROOT = Path(__file__).resolve().parent.parent
ARN = "arn:aws:iam::123456789012:role/secret-demo-role"
HAS_NODE = shutil.which("node") is not None


def sched(*pairs):
    return [{"months": m, "grossMonthly": g} for m, g in pairs]


def pipeline(schedule, growth=0.04, sid="D", cms=5):
    return care_bridge.run_pipeline({"scenarioId": sid, "careGrowth": growth, "cms": cms, "schedule": schedule})


class PriceRatesTests(unittest.TestCase):
    def test_rates_equal_database_sums_and_carry_sources(self):
        db = {r["id"]: r for r in care_costs.load_costs()["items"]}
        r = care_bridge.price_rates()
        self.assertEqual(r["value_basis"], "today_value")
        self.assertEqual(r["rates"]["live_in_caregiver"]["monthly_twd"], db["migrant_wage_total"]["amount_twd"] + db["migrant_employment_fee"]["amount_twd"])
        self.assertEqual(r["rates"]["institution"]["monthly_twd"], db[care_bridge.DEFAULT_ROOM]["amount_twd"])
        for rate in r["rates"].values():
            self.assertTrue(rate["items"])
            for it in rate["items"]:
                self.assertTrue(it["source"]["url"].startswith("https://"), it["id"])
        self.assertIn("示範假設", r["unmapped_note"])  # 沒有對應項目的費用如實說明
        self.assertIn("通膨只在瀏覽器", r["not_applied"])

    def test_every_room_priced_from_database_and_unknown_room_rejected(self):
        db = {r["id"]: r for r in care_costs.load_costs()["items"]}
        for room in care_bridge.ROOMS:
            self.assertEqual(care_bridge.price_rates(room)["rates"]["institution"]["monthly_twd"], db[room]["amount_twd"], room)
        for bad in ("BA01", "facility_deposit", "migrant_wage_total", "", "no_such_room"):
            with self.assertRaises(ValueError):
                care_bridge.price_rates(bad)

    def test_ltc_reference_table_matches_browser_table(self):
        """瀏覽器 care.js 的法定額度表必須與 Python 的 ltc_benefits_tw.json 相同；不同代表兩邊資料漂移。"""
        import re
        src = (ROOT / "public" / "care.js").read_text(encoding="utf-8")
        js = {int(k): int(v) for k, v in re.findall(r"(\d):\s*(\d+)", re.search(r"CARE_MONTHLY\s*=\s*\{([^}]*)\}", src).group(1))}
        py = {int(k): v for k, v in ltc_benefits.load_benefits()["care_monthly"].items()}
        self.assertEqual(js, {k: py.get(k) for k in js})   # JS 表格的每個等級都要與 Python 資料檔相同
        ref = care_bridge.ltc_reference(5)
        self.assertEqual(ref["monthly_cap_twd"], py[5])
        self.assertIn("不計算任何抵扣", ref["note"])      # 只是法定上限的對照，不是抵扣金額
        self.assertIsNone(care_bridge.ltc_reference(None))


class PipelineTests(unittest.TestCase):
    def test_no_benefit_or_insurance_is_deducted_without_documents(self):
        r = pipeline(sched((36, 26000), (12, 49000)))
        gross = 36 * 26000 + 12 * 49000
        self.assertEqual(r["gross_total_today_twd"], gross)
        self.assertEqual(r["net_need_total_today_twd"], gross)               # 沒有給付、沒有理賠：淨需求＝毛費用
        self.assertEqual(r["months_total"], 48)
        self.assertGreater(r["funding_gap_today_twd"], 0)
        self.assertLessEqual(r["funding_gap_today_twd"], gross)
        self.assertEqual(r["first_12m_peak_today_twd"], 12 * 26000)
        self.assertEqual(r["public_benefit_status"]["code"], "none_provided")
        self.assertEqual(r["insurance_status"]["code"], "none_provided")
        self.assertEqual(r["value_basis"], "today_value")
        self.assertTrue(r["deductions_applied"]["consumers_must_not_deduct_again"])

    def test_nominal_is_a_separate_basis_and_not_added_to_today_value(self):
        zero = pipeline(sched((24, 50000)), growth=0)
        grown = pipeline(sched((24, 50000)), growth=0.04)
        self.assertEqual(zero["nominal"]["total_twd"], zero["gross_total_today_twd"])    # 成長率 0：名目＝今日幣值
        self.assertGreater(grown["nominal"]["total_twd"], grown["gross_total_today_twd"])
        self.assertEqual(grown["gross_total_today_twd"], zero["gross_total_today_twd"])  # 今日幣值不隨成長率改變
        self.assertIn("不回填", grown["nominal"]["note"])

    def test_result_depends_on_the_request_not_a_fixed_case(self):
        a, b = pipeline(sched((36, 26000))), pipeline(sched((60, 49000)), sid="G")
        self.assertNotEqual(a["result_id"], b["result_id"])
        self.assertNotEqual(a["gross_total_today_twd"], b["gross_total_today_twd"])
        self.assertEqual(b["scenario_id"], "G")
        self.assertNotIn(care_bridge.CASE_ID, cpf.REGISTRY)   # 合成案例識別碼不是任何已登錄客戶
        self.assertIn("不是已登錄案例", a["scope_note"])

    def test_invalid_requests_are_rejected(self):
        bad = [
            {"scenarioId": "Z", "careGrowth": 0.04, "schedule": sched((12, 1000))},
            {"scenarioId": "D", "careGrowth": -0.1, "schedule": sched((12, 1000))},
            {"scenarioId": "D", "careGrowth": 0.5, "schedule": sched((12, 1000))},
            {"scenarioId": "D", "careGrowth": True, "schedule": sched((12, 1000))},
            {"scenarioId": "D", "careGrowth": float("nan"), "schedule": sched((12, 1000))},
            {"scenarioId": "D", "schedule": sched((12, 1000))},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": []},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": "x"},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": [1]},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": sched((0, 1000))},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": sched((12, -1))},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": sched((12, 1.5))},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": sched((12, 3_000_000))},
            {"scenarioId": "D", "careGrowth": 0.04, "schedule": sched((200, 1000), (200, 1000))},   # 總月數超過 300
            {"scenarioId": "D", "careGrowth": 0.04, "cms": 1, "schedule": sched((12, 1000))},
        ]
        for req in bad:
            with self.assertRaises(ValueError, msg=str(req)[:80]):
                care_bridge.run_pipeline(req)


@unittest.skipUnless(HAS_NODE, "需要 Node.js（node 不在 PATH）")
class EndToEndTests(unittest.TestCase):
    """健康資料 → 情境 D → 費用（套用 Python 費率）→ 逐年現金流（JS）→ 照護時間軸 → care_pipeline（Python）。"""

    def js(self, capacity):
        p = subprocess.run(["node", str(ROOT / "tests" / "e2e_care_schedule.js"), capacity], input=json.dumps(care_bridge.price_rates()),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def check(self, js):
        r = pipeline(js["schedule"], growth=js["ltcInflation"], cms=js["cms"])
        # 前後端一致：Python 的毛照護費合計＝瀏覽器今日幣值照護費合計（月費取整的誤差內）
        self.assertLessEqual(abs(r["gross_total_today_twd"] - js["todayCareTotal"]), 6 * len(js["schedule"]))
        self.assertEqual(r["months_total"], sum(p["months"] for p in js["schedule"]))
        # 通膨只在瀏覽器現金流套用一次：名目＝今日幣值 ×（1＋長照成本成長率）^年數
        for row in js["rows"]:
            self.assertLessEqual(abs(row["nominalCare"] - round(row["todayCare"] * (1 + js["ltcInflation"]) ** row["t"])), 1, row)
        self.assertEqual(r["net_need_total_today_twd"], r["gross_total_today_twd"])   # 沒有給付資料：不扣
        return r

    def test_limited_family_care_uses_live_in_caregiver_rate_from_python(self):
        js = self.js("limited")
        live = care_bridge.price_rates()["rates"]["live_in_caregiver"]["monthly_twd"]
        self.assertEqual(js["careMode"], "home+caregiver")
        self.assertEqual(js["costTable"]["live_in_caregiver"], live)                 # 看護費率來自 Python 資料庫，不是示範假設
        self.assertEqual(js["schedule"][0]["grossMonthly"], js["costTable"]["home_care"] + live)   # 居家照護維持示範假設；兩者各算一次
        self.check(js)

    def test_no_family_care_uses_institution_rate_and_results_differ(self):
        limited, none = self.js("limited"), self.js("none")
        inst = care_bridge.price_rates()["rates"]["institution"]["monthly_twd"]
        self.assertEqual(none["careMode"], "institution")
        self.assertEqual(none["costTable"]["institution"], inst)
        self.assertEqual(none["schedule"][0]["grossMonthly"], inst)
        a, b = self.check(limited), self.check(none)
        self.assertNotEqual(a["result_id"], b["result_id"])                           # 不同客戶 → 不同結果，不是固定案例
        self.assertNotEqual(a["gross_total_today_twd"], b["gross_total_today_twd"])


# ---------------------------------------------------------------- HTTP
def load_handler():
    spec = importlib.util.spec_from_file_location("api_care_test", ROOT / "api" / "care.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.handler


class CareApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        quiet = type("Quiet", (load_handler(),), {"log_message": lambda self, *a: None})
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), quiet)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(svc.TOKEN_ENV, None)

    def call(self, method="POST", body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_address[1]}/api/care", data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_describe_rates_and_pipeline(self):
        st, b = self.call("GET")
        self.assertEqual(st, 200)
        self.assertEqual(set(b["mapped_cost_ids"]), {"live_in_caregiver", "institution"})
        st, b = self.call(body={"action": "rates"})
        self.assertEqual((st, b["ok"]), (200, True))
        st, b = self.call(body={"action": "pipeline", "scenarioId": "D", "careGrowth": 0.04, "cms": 5, "schedule": sched((12, 26000))})
        self.assertEqual((st, b["ok"], b["gross_total_today_twd"]), (200, True, 12 * 26000))

    def test_validation_errors_are_400_with_fixed_codes(self):
        for body in ({"action": "nope"}, {"action": "pipeline", "scenarioId": "Z", "careGrowth": 0.04, "schedule": sched((12, 1))},
                     {"action": "rates", "room": "no_such_room"}, {"action": "rates", "room": 5}):
            st, b = self.call(body=body)
            self.assertEqual((st, b["ok"]), (400, False), body)
        self.assertEqual(self.call(raw=b"{x")[0], 400)

    def test_token_is_enforced_when_configured(self):
        os.environ[svc.TOKEN_ENV] = "secret-token"
        self.assertEqual(self.call("GET")[0], 401)
        self.assertEqual(self.call(body={"action": "rates"})[0], 401)
        self.assertEqual(self.call(body={"action": "rates"}, headers={svc.TOKEN_HEADER: "secret-token"})[0], 200)

    def test_unexpected_exception_text_is_hidden(self):
        with mock.patch.object(care_bridge, "run_pipeline", side_effect=RuntimeError(f"boom {ARN}")):
            st, b = self.call(body={"action": "pipeline", "scenarioId": "D", "careGrowth": 0.04, "schedule": sched((12, 1))})
        self.assertEqual(st, 500)
        text = json.dumps(b, ensure_ascii=False)
        self.assertNotIn("123456789012", text)
        self.assertNotIn("arn:aws", text)

    def test_source_does_not_call_bedrock_or_read_credentials(self):
        src = (ROOT / "api" / "care.py").read_text(encoding="utf-8") + (ROOT / "willbridge" / "care_bridge.py").read_text(encoding="utf-8")
        for needle in ("import boto3", "bedrock.converse", "get_session", "AWS_ACCESS_KEY", "AWS_SECRET", "os.environ", "os.getenv"):
            self.assertNotIn(needle, src, needle)


if __name__ == "__main__":
    unittest.main()
