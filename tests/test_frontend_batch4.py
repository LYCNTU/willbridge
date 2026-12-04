"""第四批：hncb.html 功能整合進 WillBridge 的靜態檢查（分頁、流程導覽錨點、基金與預留資金用語、健康階段、AI 架構、備份頁）。"""
import re
import unittest
from pathlib import Path

PUBLIC = Path(__file__).resolve().parent.parent / "public"


class Batch4StaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = (PUBLIC / "index.html").read_text(encoding="utf-8")
        cls.hncb = (PUBLIC / "hncb.html").read_text(encoding="utf-8")
        cls.wb = (PUBLIC / "workbench.js").read_text(encoding="utf-8")

    def test_tab_order_and_names(self):
        tabs = re.findall(r'role="tab" aria-selected="(?:true|false)" data-tab="(t\w+)">([^<]+)<', self.index)
        self.assertEqual([t for t, _ in tabs], ["tAgent", "tPlan", "tHouse", "tMatch", "tFlow", "tROI", "tAI"])
        names = dict(tabs)
        self.assertEqual(names["tMatch"], "需求分析與金融配置")
        self.assertNotIn("需求媒合與轉介", "".join(names.values()))
        # 既有需求辨識、勾選、承接單位與轉介功能保留
        for s in ('id="mNeeds"', 'id="mTodo"', 'id="mSend"', 'id="mOk"'):
            self.assertIn(s, self.index)

    def test_flow_targets_exist(self):
        self.assertIn('id="wbFlow"', self.index)
        targets = set(re.findall(r'"([a-zA-Z]+)"', re.search(r"const FLOW = \{(.*?)\n  \};", self.wb, re.S).group(1)))
        dynamic = {"hGapStatus", "hPsSets", "hPsRevenue", "hReview"}  # 計算結果出現後由 index.html 指定
        for t in targets - dynamic - {"quick", "detailed"}:
            if t.startswith("t") and t[1:2].isupper():
                continue  # 分頁 id
            self.assertIn(f'id="{t}"', self.index, t)
        for d in dynamic:
            self.assertIn(f'"{d}"', self.index, d)

    def test_fund_display_fixed_and_labelled(self):
        self.assertNotIn("b.product ? b.product.name", self.index)
        self.assertIn("MP.subscriptionPlan(fp)", self.index)
        self.assertIn("示意標的：依類別取前兩檔，未做 KYC 與適合度評估，不構成正式推薦", self.wb)

    def test_reserve_is_not_called_premium(self):
        self.assertNotIn("年繳約", self.index)
        self.assertIn("每年預留資金試算", self.wb)
        self.assertIn("預留資金不是已確認保費，也不是銀行收益", self.wb)

    def test_health_stage_is_not_a_legal_conclusion(self):
        self.assertIn('id="sHealthCard"', self.index)
        self.assertIn("不代表法律上禁止", self.wb)
        self.assertIn("不代表法律上禁止", self.index)

    def test_ai_architecture_matches_implementation(self):
        self.assertNotIn("LangGraph", self.index)
        for s in ("Amazon Bedrock Converse", "共同工具調度", "後端計算引擎", "金額來源核對", "顧問人工審核"):
            self.assertIn(s, self.index, s)
        self.assertNotIn("hncb.html", self.index)  # 主介面不提供跳往舊版的入口

    def test_hncb_kept_as_backup(self):
        self.assertIn("舊版備份頁，主要入口為 WillBridge 顧問工作台", self.hncb)
        self.assertIn('href="index.html#staff"', self.hncb)
        self.assertIn("get_client_profile", self.hncb)  # 其餘功能不動
        self.assertIn('id="pick"', self.hncb)


if __name__ == "__main__":
    unittest.main()
