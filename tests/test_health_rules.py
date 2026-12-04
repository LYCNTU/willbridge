"""健康判讀來源、接線與下游失效的回歸測試（P0）。

- JS 行為檢查在 tests/health_rules_check.js，這裡用 node 執行；沒有 Node.js 時略過（SKIPPED，不是通過）。
- 其餘是對 huanan.html／runtime.js／prompts 的靜態檢查：確認未查證的門檻已移除、判讀規則真的被載入並接進分析、
  下游結果會失效、報告有七個區塊、A～H 全部情境都有程式規則說明。
- 瀏覽器畫面本身沒有自動化測試（NOT TESTED），需要手動驗收。
"""
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HN = (ROOT / "public" / "huanan.html").read_text(encoding="utf-8")
RT = (ROOT / "public" / "runtime.js").read_text(encoding="utf-8")
HEALTH = (ROOT / "public" / "health.js").read_text(encoding="utf-8")
RULES = (ROOT / "public" / "health_rules.js").read_text(encoding="utf-8")


class HealthRulesJs(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "需要 Node.js（node 不在 PATH）")
    def test_rules_boundaries_and_integration(self):
        p = subprocess.run(["node", str(ROOT / "tests" / "health_rules_check.js")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class HealthRulesWiring(unittest.TestCase):
    def test_rules_are_loaded_before_health_js_and_unverified_hints_removed(self):
        self.assertLess(HN.index('src="health_rules.js'), HN.index('src="health.js'))
        self.assertNotIn("const HINTS", HN)
        self.assertNotIn("f: (v) => v >= 140", HN)           # 舊的未查證門檻表
        self.assertIn("HR.verifiedHints", HN)
        self.assertIn("HR.pendingHints", HN)
        self.assertIn("待查證", HN)

    def test_source_urls_and_status_are_in_one_place(self):
        for url in ("https://www.hpa.gov.tw/221/s", "https://www.hpa.gov.tw/Pages/Detail.aspx?nodeid=542&pid=9737"):
            self.assertIn(url, RULES)
        self.assertIn('verification: "official_page_read"', RULES)
        self.assertIn('verification: "pending"', RULES)

    def test_metabolic_result_reaches_profile_risk_report_and_ai(self):
        self.assertIn("evalMetabolicSyndrome", HEALTH)
        self.assertIn("hp.metabolic", HEALTH)
        self.assertIn("metabolic: inp.metabolic", RT)                        # AI 工具使用同一份輸入
        self.assertIn("metabolicSyndrome:", RT)                              # AI 看得到判讀結果與來源
        self.assertIn("metabolic: input.metabolic", HN)                      # 輸入頁即時分析
        self.assertIn("metabolic: readMetabolic()", HN)
        self.assertIn("function metabolicCard", HN)
        self.assertIn("metabolicCard(hp)", HN)
        for ui in ('id="i_fast"', 'id="i_mbp"', 'id="i_mglu"', 'id="i_mlip"'):
            self.assertIn(ui, HN)

    def test_missing_values_are_never_shown_as_normal(self):
        self.assertIn("資料不足", RULES)
        self.assertIn("缺少的數值一律列為「資料不足」，不當成正常", HN)
        self.assertNotIn("目前填入的數值沒有超過上述界線", HN)

    def test_footnote_no_longer_claims_unverified_thresholds_are_official(self):
        self.assertNotIn("健康數值閾值參考國健署成人預防保健常用判讀", HN)
        self.assertNotIn("門檻參考國健署成人預防保健常用判讀", HEALTH)


class StaleResultsAndConsistency(unittest.TestCase):
    def test_input_hash_covers_lifestyle_family_and_metabolic_context(self):
        for key in ("l: input.lifestyle", "f: input.familyHistory", "mt: input.metabolic", "o: input.costOpts"):
            self.assertIn(key, RT)

    def test_recalculating_cashflow_clears_downstream_results(self):
        body = RT.split("calculateCashflow(st, a) {", 1)[1].split("runMonteCarlo(st, a)", 1)[0]
        for field in ("c.stress = null", "c.real = null", "c.withdrawal = null", "c.estate = null"):
            self.assertIn(field, body)
        self.assertIn("cfStamp: c.cfStamp", RT)                               # 報告可判斷壓力測試是否過期

    def test_trust_and_liquidity_overlap_is_checked_and_rule_flow_respects_it(self):
        self.assertIn('add("trustLiquidityOverlap"', RT)
        self.assertIn("trustCap", RT)
        self.assertIn("trustLiquidityOverlap", (ROOT / "prompts" / "financial-planning.md").read_text(encoding="utf-8"))

    def test_prompts_describe_the_actual_calculation_rules(self):
        fp = (ROOT / "prompts" / "financial-planning.md").read_text(encoding="utf-8")
        ins = (ROOT / "prompts" / "insurance.md").read_text(encoding="utf-8")
        for needle in ("careRateSource", "假設性給付估算", "不代表康復", "已確認適用", "套用一次"):
            self.assertIn(needle, fp, needle)
        for needle in ("已持有", "理賠條件可能符合", "輔具", "華南通路的商品資料庫沒有收錄"):
            self.assertIn(needle, ins, needle)
        self.assertIn("careRateSource", RT)
        self.assertIn("Python 照護費用資料庫", RT)


class IntegrationWiring(unittest.TestCase):
    def test_front_end_calls_care_engine_with_token_aware_fetch_and_shows_failure_honestly(self):
        self.assertIn('authFetch("api/care"', HN)
        self.assertIn("costOpts: careOverrides()", HN)
        self.assertIn("Python 照護引擎未連線", HN)
        self.assertIn("沒有產生數字，也不以示意金額取代", HN)
        self.assertIn("function pyCareBlock", HN)
        self.assertIn("與瀏覽器今日幣值照護費合計的差", HN)
        self.assertIn("pyCareBlock(S, c, sc)", HN)

    def test_python_rates_flow_through_existing_cost_overrides_only(self):
        self.assertIn("costOverrides", HEALTH)
        self.assertIn("Object.entries(c.rates.rates)", HN)
        self.assertNotIn("netIf", HN)


class ReportStructure(unittest.TestCase):
    def test_seven_blocks_and_original_sections_kept(self):
        body = HN.split("function consultSummary", 1)[1].split("RENDER.report = ()", 1)[0]
        for h in ("① 健康證據與管理重點", "② 健康情境及選擇理由", "③ 醫療照護費用與自付缺口", "④ 對退休現金流的影響",
                  "⑤ 金融商品及信託配置理由", "⑥ 個人化後續行動與專業轉介", "⑦ 資料來源及計算假設"):
            self.assertIn(h, body, h)
        self.assertIn("${consultSummary(S, st, f, rep)}", HN)
        self.assertIn('sec(22, "執行紀錄、資料來源、假設與限制"', HN)       # 原報告 22 節保留

    def test_report_reuses_existing_results_and_discloses_limits(self):
        body = HN.split("function consultSummary", 1)[1].split("RENDER.report = ()", 1)[0]
        for reuse in ("careBridge(S, f, cf, cost, base)", "scenarioOverview(S)", "metabolicCard(hp)", "fanChart(f.mc", "stressChart(S)"):
            self.assertIn(reuse, body, reuse)
        for disclose in ("不代表市場上沒有", "不代表適合這位客戶", "不是疾病發生機率", "沒有已核定的政府給付", "與引擎數字對帳"):
            self.assertIn(disclose, body.replace("不代表市場上沒有這類商品", "不代表市場上沒有"), disclose)
        self.assertNotIn("Math.random", body)

    def test_all_eight_scenarios_have_program_rules_and_care_end_is_not_recovery(self):
        rules = HN.split("const SC_RULE = {", 1)[1].split("};", 1)[0]
        for sid in "ABCDEFGH":
            self.assertRegex(rules, rf"\b{sid}:")
        self.assertIn("不代表康復", HN)
        self.assertIn("ICOPE 認知「未評估」最多只到「低」，不會納入 E", HN)
        self.assertIn("可追加模擬", HN)
        self.assertIn("尚未估算", HN)
        self.assertIn("未計算", HN)

    def test_scenario_rules_match_generateLifeScenarios_skip_reasons(self):
        # SC_RULE 是對 health.js 實際判斷的說明；health.js 的 SKIP 表若改了，這裡要一起檢查
        skip = HEALTH.split("const SKIP = {", 1)[1].split("};", 1)[0]
        for sid in "BCDEFGH":
            self.assertRegex(skip, rf"\b{sid}:")
        self.assertTrue(re.search(r"P\(\"R-COG\"\) >= 2", HEALTH))


if __name__ == "__main__":
    unittest.main()
