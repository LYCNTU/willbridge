"""保險給付狀態與長照給付幣值回歸測試（第一批：任務 2、3）。

- JS 行為檢查在 tests/insurance_claims_check.js，這裡用 node 執行；沒有安裝 Node.js 時略過（SKIPPED，不是通過）。
- 其餘是對 huanan.html／health.js 的靜態檢查，確認不同幣值基準相減的畫面邏輯已移除、醫療險不再無條件 confirmed。
- 瀏覽器畫面本身沒有自動化測試（NOT TESTED），需要手動驗收。
"""
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HN = (ROOT / "public" / "huanan.html").read_text(encoding="utf-8")
HEALTH = (ROOT / "public" / "health.js").read_text(encoding="utf-8")
RUNTIME = (ROOT / "public" / "runtime.js").read_text(encoding="utf-8")


class InsuranceClaimsJs(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "需要 Node.js（node 不在 PATH）")
    def test_claim_states_and_cashflow(self):
        p = subprocess.run(["node", str(ROOT / "tests" / "insurance_claims_check.js")], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class CareBridgeNoMixedBasis(unittest.TestCase):
    def test_no_subtraction_of_different_bases(self):
        self.assertNotIn("netIf", HN)
        self.assertNotIn("若長照 2.0 核定約", HN)
        self.assertNotIn("長照 2.0 若核定可減少", HN)
        self.assertNotIn("careToday - ltcIf", HN)

    def test_conditional_benefit_is_labelled_hypothetical_with_basis(self):
        self.assertIn("假設性長照給付估算（未核定）", HN)
        self.assertIn("c.ltcBenefitBasis", HN)
        self.assertIn("ltcBenefitBasis", HEALTH)
        self.assertIn("ltcBenefitBasis", RUNTIME)  # AI 工具回傳也帶基準說明
        for word in ("未核定", "今日幣值", "未折現", "不可與名目費用相減"):
            self.assertIn(word, HEALTH)

    def test_raw_costs_keep_their_basis_labels(self):
        self.assertIn("今日幣值 ${wan(careToday)}", HN)
        self.assertIn("名目：${wan(careNom)}", HN)

    def test_government_benefit_is_not_shown_as_confirmed(self):
        self.assertIn("尚未接入已核定資料", HN)
        self.assertNotIn("已確認政府給付：${", HN)


class MedicalInsuranceNotUnconditional(unittest.TestCase):
    def test_read_input_no_longer_hardcodes_confirmed(self):
        self.assertNotIn('type: "medical", lump_sum: w("i_med"), confirmed: true', HN)
        self.assertIn("claimStatus: s", HN)
        self.assertIn('id="i_medst"', HN)
        self.assertIn('id="i_medaid"', HN)
        self.assertIn('id="i_ltcok"', HN)

    def test_default_state_is_not_counted(self):
        first = HN.split('id="i_medst"', 1)[1].split("</select>", 1)[0]
        self.assertTrue(first.lstrip(">").lstrip().startswith("<option") and 'value="held"' in first.split("</option>", 1)[0])
        self.assertIn("不抵扣", first.split("</option>", 1)[0])

    def test_engine_uses_claim_states_not_bare_confirmed(self):
        self.assertIn("claimCounts", HEALTH)
        self.assertNotIn('p.type === "medical" && p.confirmed', HEALTH)
        self.assertNotIn('p.type === "ltc" && p.confirmed', HEALTH)
        self.assertNotIn("y.oneTime > 0 && confirmedMed", HEALTH)  # 不因為有 oneTime 就假設理賠
        self.assertIn("oneTimeItems", HEALTH)

    def test_all_four_states_exist(self):
        for s in ("held", "possible", "confirmed", "approved"):
            self.assertIn(f'"{s}"', HEALTH)
            self.assertIn(f'value="{s}"', HN)


if __name__ == "__main__":
    unittest.main()
