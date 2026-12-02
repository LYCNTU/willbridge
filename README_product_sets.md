# WillBridge STEP 4：金融產品 Set 生成與比較 v1.2（2026-12-02）

這是獨立模組，**不修改** STEP 3 v1.2、原金融引擎（`planning.py`、`estate.py`、`tax_risk.py`、`models.py`）、Agent 架構（`agent.py`、`api/`）、AWS 或前端。只用 Python 標準函式庫與既有模組。需先套用 STEP 3 v1.2。

| 檔案 | 用途 |
|---|---|
| `willbridge/product_sets.py` | 資料檢查、逐月需求、Set A–E 生成、限制檢查、重新規劃、比較、說明、Agent 工具 |
| `data/product_set_rules.json` | 資產類別（模型風險分數、12 個月變現折減）、參數、硬性與軟性限制、目標定義、人工審查清單、方向權重、來源 |
| `data/case_zhang_handout.json` | 講義張先生夫婦案例（P.51–67），含頁碼、矛盾數字，以及三個標示為模擬或壓力測試的照護情境 |
| `tests/test_product_sets.py` | 72 項測試（v1.0 為 34 項，v1.1 為 56 項） |
| `docs/step4_product_sets_spec.md` | 開發規格：理專流程與介入點、規則分類、Set 結構、演算法、案例結果、限制 |
| `docs/agent_integration_guide.md` | 給組員的 Agent 整合指南：所有醫療、長照、保險、產品 Set 模組的函式、輸入輸出、工具註冊與調用順序 |

## 0. v1.2 修正前後差異（最後整合前修正）

「修正前」欄是用 v1.1 程式碼實際重跑的結果。v1.2 只處理審查指定的三項，沒有新增功能模組。

| 問題 | 修正前（v1.1） | 修正後（v1.2） |
|---|---|---|
| 1. 資產可動用月份 | 審查案例（只有 1,000 萬定存、第 12 個月才可動用、60 歲立即退休、年支出 120 萬）：Set A `feasible`、`plan_success_prob = 1.0`、`mc_inputs.cash_twd = 10,000,000`，第 1 個月就動用尚未到期的定存 | 同一案例：Set A `infeasible`、`plan_success_prob = 0.0`、`cash_twd = 0`，定存列於 `mc_inputs.locked_releases`（第 12 個月加入）。逐月模擬、確定性試算與 12 個月流動性檢核都依實際可動用月份。到期前**不可**提前支用，除非資產標示 `early_redemption: {allowed: true, cost_rate}`：此時只有在現金與基金不足時才提前解約，扣除所標示的成本，並列入 `cost_unknown_items` 提醒以銀行條件為準。`allowed` 為 `unknown` 或缺 `cost_rate` 時不提前動用，並產生 `early_redemption_terms_unknown` 待確認事項。產生器不會賣出尚未到期的部位 |
| 1. 12 個月流動性 | 只比較「12 個月內可變現總額」與「12 個月累積需求最高點」 | 改為前 12 個月**逐月**檢核：每個月可動用金額 ≥ 該月累積淨需求（含保費與已確認的客戶成本）。結果在 `metrics.liquidity_by_month`，失敗時指出最緊的月份 |
| 2. 照護規劃期間 | 主情境只定義到 85 歲，86–90 歲的照護費直接以 0 計 | 新增 `sim_mr_dementia_at_70_to_90`（模擬假設，護理之家持續至 90 歲，涵蓋整個 360 個月）。原情境保留供比較。情境短於規劃期間時，`needs.care.coverage.status = incomplete_requires_confirmation`，並有軟性檢查 `care_scenario_complete`、計畫層級 `care_scenario_status` 與警告。預設 `undefined_care_policy = carry_last_phase_gross`：未定義月份以最後階段照護費延續，不扣保險與公共給付（保守）；`zero_for_comparison` 只供比較 |
| 2. STEP 3 分析上限 | 不適用（情境未超過 25 年） | STEP 3 v1.2 最多分析 300 個月，且本版不修改 STEP 3。超過的月份以 gross 照護費計、不計任何給付，並在 `assumption_notes` 說明 |
| 2. 照護費成長 | 照護費為今日價格，沒有成長率選項 | 新增參數 `care_cost_growth`（預設 0，與 STEP 3 今日價格一致）及壓力測試 `care_growth_stress_rate`（預設 3%，沿用引擎 `care_inflation` 假設）。成長只作用於 gross 照護費，保險與公共給付維持固定名目金額。每個 Set 都回報 `care_growth_stress_success_prob`，並有軟性檢查 `care_growth_stress` |
| 3. 客戶成本與銀行收益 | `annual_cost_known_twd` 把 `planning.DEFAULT_ASSUMPTIONS["fund_fee_rate"]`（基金帶給銀行的收益率）當成客戶費用，張氏 Set A 顯示 250,000 元 | 分成四類：客戶投資成本、信託管理費、保費、銀行收益。只有 `case.client_cost_quotes` 中 `status = confirmed` 的報價才進入逐月現金流（`client_costs` 欄）；基金／ETF 內扣費用視為已反映於淨報酬，不重複扣除；沒有報價的信託管理費列為 `requires_quote`（引擎假設費率只當參考值，不計入）。銀行收益另列 `bank_revenue_estimate`，不是客戶成本，也不是最佳化目標。張氏 Set A 的已知客戶年成本改為 0，並列出待確認項目 |


## 1. v1.1 修正前後差異（對應獨立審查）

「修正前」欄是用 v1.0 程式碼實際重跑的結果。

| 問題 | 修正前（v1.0） | 修正後（v1.1） |
|---|---|---|
| P0-1 逐月現金流 | 蒙地卡羅用固定月額 370,000 元（退休 25 萬＋照護最高月額 12 萬），從今天起連續 25 年 | 新增 `simulate_cashflow`：吃逐月現金流，沿用原引擎的 Mulberry32、種子、報酬、波動與年度現金補足邏輯，規劃 360 個月（60 到 90 歲）。退休第 61 個月開始、照護第 121 個月開始，都依實際月份計入。原本的固定月額結果保留為 `fixed_stress_success_prob`，明確標示「固定月額壓力測試，不是逐月情境模擬」。另附無波動的確定性逐年試算，把確定支出、退休、教育、照護、保費和資產報酬分欄列出 |
| P0-1 重複計算 | 照護階段生活費可能和退休生活費重疊；利息收入同時算收入又算資產報酬 | 傳給 STEP 3 的照護階段生活費一律設為 0（退休目標已涵蓋）；利息、股利等由資產產生的收入不列為收入；STEP 3 已扣的保險與公共給付不再加 |
| P0-2 拒絕信託 | `trust_willingness = "no"` 時，C 仍產生安養信託與教育他益信託，而且判為可行 | `no`：任何 Set 都不產生新信託，改用專款或存款管理，並說明無法達到信託的隔離與監察效果；新增硬性檢查 `trust_preference`。`interested`／`unknown`：信託狀態是 `pending_client_consent`（待客戶同意）。`yes`：狀態是 `proposal`（待理專審核）。另外分開計算 `goal_protection_consented` |
| P0-3 Set A | `directions=["A"]` 一律回傳 `no_feasible_set` | Set A 用 `is_baseline` 標示基準方案，可行性照一般方案判斷。Set A 不買賣，只把既有存款指定用途；可以是唯一可行方案，也可以被推薦；未達標時同樣列出衝突 |
| P0-4 新保單 | 核保 confirmed 加上投保意願 yes 就計入，保費是 `None`，稅源覆蓋率直接變成 100% | 分成五個階段：意願、初步評估（preliminary）、正式核保（underwritten）、報價（保額、年繳保費、繳費年期）、已生效。四項都確認才計入，而且保費同步列入逐月現金流與已知成本；否則只列為待報價提案，不增加保障、稅源或可行性 |
| P0-5 案例硬編碼 | 程式中直接寫 grandson、daughter、grandson_education | 依 `goals`、`members`、`beneficiary`、`owner` 產生方案：每個教育目標各自有專款或信託；有資產保護目標才產生保護信託；單身客戶沒有生存配偶的稅源安排；繼承人依 `heir`／`heir_by_representation` 計算；意思能力 `unknown` 視為未確認，任何新指示都不可執行 |
| P1-1 流動性 | 定存、外幣、債券、債券基金一律視為現金 | 依 `available_month` 判斷到期；到期日未知的列為待確認；債券、基金與外幣資產在 12 個月內變現時套用折減（模型假設，非市場報價） |
| P1-2 前 12 個月 | 全年加總 | 改用累積淨需求最高點。測試：第 10 個月才收到 30 萬一次金，前 9 個月需 45 萬，不會被後來的給付抵掉 |
| P1-3 風險分數 | 名稱容易被誤認為商品等級 | 一律標示為「模型風險分數，非商品 RR 等級」 |
| P1-4 成本 | 未知成本當作 0 | 分開列出已知成本 `annual_cost_known_twd` 和未知項目 `cost_unknown_items`；成本不完整時不宣稱某方案支配另一方案 |
| P1-5 重複指定 | 只檢查專款 | 新增 `cross_goal_reuse`（同一資產被多個目標或信託指定）和 `ownership`（委託人必須是資產所有權人） |
| P1-6 來源 | 部分未標示 | 退休目標標示 `value_basis`（今日幣值為模型假設）與頁碼；每個照護情境標示費用依據 |
| P1-7 照護費 | 用講義 P.65 上限（10 萬、12 萬） | 主情境改用 `care_costs.estimate_monthly`：外籍看護每月 26,000 元、護理之家雙人房每月 43,000 元。講義上限改為另一個壓力測試情境 `sim_mr_dementia_at_70_upper` |

## 2. 使用方式

```python
from willbridge import product_sets as ps

case = ps.load_case("zhang_handout_2026")
issues = ps.detect_data_issues(case)
r = ps.plan_product_sets(case, scenario_id="sim_mr_dementia_at_70",
                         params={"emergency_months": 3})          # 經驗法則可覆寫，plan_end_age 也可
r["outcome"], r["feasible_sets"], r["candidates"]               # candidates：可行且未被支配的方案
r["needs"]["monthly"]                                           # 逐月：committed / retirement / education / care / total
r["sets"][2]["metrics"]["monthly_simulation"]                    # 逐月現金流蒙地卡羅
r["sets"][2]["metrics"]["fixed_monthly_stress"]                  # 固定月額壓力測試（原引擎）
r["sets"][2]["metrics"]["deterministic"]["years"]                # 逐年確定性試算（含 client_costs、released_locked_twd）
r["sets"][2]["metrics"]["liquidity_by_month"]                    # v1.2 前 12 個月逐月流動性
r["sets"][2]["metrics"]["client_costs"], r["sets"][2]["metrics"]["bank_revenue_estimate"]  # v1.2 成本與收益分開
r["care_scenario_status"]                                       # v1.2 complete / incomplete_requires_confirmation
# 照護費成長：params={"care_cost_growth": 0.03}；未定義月份：params={"undefined_care_policy": "zero_for_comparison"}
```

### 案例格式重點

- `members`：每位成員有 `id`、`age`、`role`（client／client_spouse／heir／dependent／other），代位繼承者另加 `heir_by_representation: true`。
- `assets`：`owner`、`class`、`amount_twd`，可選 `currency`、`amount_ccy`、`fx_to_twd`、`available_month`（第幾個月起可動用；之前不計入現金流）、`early_redemption`（`allowed`：true／false／"unknown"，`cost_rate`：提前解約成本占本金比例，`source`）。
- `client_cost_quotes`（v1.2）：`kind`（trust_management_fee／subscription_fee／custody_fee／other_annual_fee／fund_expense_ratio／etf_expense_ratio）、`applies_to`（"trust" 或資產類別）、`annual_rate` 或 `one_time_rate`、`status`（confirmed／indicative）、`source`。只有 confirmed 計入；本專案不提供任何華南實際費率。
- `income_annual`：`reliable`、`ends_at_retirement`、`continues_after_retirement`；由資產產生的收入標 `asset_derived: true`。
- `goals`：`type` 可為 `retirement_income`（`annual_twd`、`start_age`、`years`，可選 `member`）、`education`（`beneficiary`、`annual_twd` 或 `annual_from_expense`、`until_age` 或 `years`）、`care_reserve`、`asset_protection`（`beneficiary`、`amount_twd`）、`estate_tax_liquidity`、`compliance_question`。同類目標可以有多個。`flexibility` 為 hard 或 soft。
- `preferences`：`trust_willingness`（yes／interested／unknown／no）、`insurance_willingness`（yes／unknown／no）、`keep_home`。
- `capacity`：每位當事人的 `status`（capable／questioned／incapacitated／unknown），可附 `basis`。
- `insurance_eligibility`：unknown／preliminary／underwritten／declined。
- `insurance_quotes`：`insured`、`purpose`、`sum_assured_twd`、`premium_annual_twd`、`premium_years`、`clause_ref`。
- `existing_policies`、`simulation_overlays[].care_phases`：STEP 3 格式。照護階段可以用 `care_cost_items`，由 `care_costs.estimate_monthly` 計算毛照護費。

## 3. 張氏夫婦案例結果（實際執行）

以下照護情境都是**模擬假設**，不是講義資料。規劃 360 個月（60 到 90 歲），前 12 個月累積需求最高點 1,513,700 元（孫子教育費）。講義未提供資產到期日，定存與債券的可動用月份列為待確認，目前假設第 1 個月可動用。

**完整情境 `sim_mr_dementia_at_70_to_90`（v1.2 新增，Demo 建議使用）**：先生 70 歲起聘外籍看護（每月 26,000 元），80 歲起住護理之家雙人房（每月 43,000 元）直到 90 歲。情境涵蓋整個規劃期間，照護準備金 8,280,000 元。

| Set | 狀態 | 逐月成功率 | 照護費 3% 成長壓力 | 固定月額壓力 | 目標保護 | 流動月數 | 稅源覆蓋 | 模型風險 | 已知客戶年成本 | 換手金額 | 銀行收益估計（參考） |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A 不購買新商品 | 可行 | 1.0 | 1.0 | 1.0 | 0 | 84.3 | 0 | 3.0 | 0 | 0 | 基金 500,000 |
| B 流動性 | 可行 | 1.0 | 1.0 | 1.0 | 0 | 84.3 | 0 | 3.0 | 0 | 0 | 基金 500,000 |
| C 安養保障 | 可行 | 1.0 | 1.0 | 1.0 | 1.0（待客戶同意） | 84.3 | 0 | 3.0 | 0 | 0 | 基金 500,000＋信託 108,264 |
| D 資產保全 | 可行 | 1.0 | 1.0 | 1.0 | 0.229 | 133.1 | 0 | 2.5 | 0 | 50,000,000 | 基金 500,000＋信託 24,840 |
| E 財富傳承 | 可行 | 0.992 | 0.988 | 1.0 | 0.771 | 33.9 | 1.0 | 2.69 | 0 | 31,184,500 | 基金 500,000＋信託 83,424 |

**原情境 `sim_mr_dementia_at_70`（保留比較）**：只定義到 85 歲，`care_scenario_status = incomplete_requires_confirmation`，每個 Set 都有 `care_scenario_complete` 警告。最後 60 個月以護理之家 43,000 元延續試算。五個方案仍可行，E 的逐月成功率為 0.992，照護費 3% 成長壓力為 0.988。

- 已知客戶年成本都是 0，因為講義沒有任何客戶費用報價；信託管理費、基金／ETF 內扣費率、申購手續費、保費與不動產信託費用都列在 `cost_unknown_items`。成本不完整，所以不宣稱任何方案支配另一方案。
- 銀行收益估計使用原引擎的假設費率，只供內部參考，不是客戶成本，也不參與比較。
- 張氏夫婦資產充足，所以各方案的差異主要在目標保護、流動性、稅源和風險，不在成功率。
- 壓力測試情境 `sim_mr_dementia_at_70_upper`（講義上限，每月 10 萬／12 萬）：照護準備金 19,200,000 元，五個方案都可行，E 的逐月成功率為 0.986，照護費 3% 成長壓力為 0.978。

## 4. Agent 介接規格

`product_sets.TOOL_SPECS` 採用與 `agent.py` 相同的 Bedrock Converse `toolSpec` 格式。`product_sets.dispatch(name, args)` 回傳可 JSON 序列化的 dict；發生錯誤時回傳 `{"error": ...}`，不會拋出例外。

| 工具 | 輸入 | 主要輸出 |
|---|---|---|
| `product_sets_plan` | `case` 或 `case_id`、`scenario_id`、`directions`（A–E）、`params`（如 `emergency_months`、`plan_end_age`） | `outcome`、`feasible_sets`、`candidates`、`data_issues`、`needs`（逐月 `monthly`、`timeline`）、`sets`（四層＋`metrics`＋`checks`＋`replanning`＋`explanation`）、`comparison`、`no_solution_reason`、`human_review_required`、`warnings`、`sources` |
| `product_sets_data_issues` | `case` 或 `case_id` | `issues`（code、severity、field、detail、action） |

Agent 呈現時請注意：
- `plan_success_prob` 是逐月現金流蒙地卡羅，`fixed_stress_success_prob` 是固定月額壓力測試，兩者不可混用。
- `weighted_risk` 是模型風險分數，不是商品 RR 等級。
- 信託狀態 `pending_client_consent` 代表客戶尚未同意。
- `cost_complete` 為 false 時，必須同時說明 `cost_unknown_items`。
- `care_scenario_status` 不是 `complete` 時，必須提醒照護情境待確認。
- `bank_revenue_estimate` 是銀行內部參考，不可向客戶當成費用說明。
- 完整的跨模組調用順序與工具註冊方式請見 `docs/agent_integration_guide.md`。

要把工具接到 Agent，需要由負責 `agent.py` 的組員把 `TOOL_SPECS` 與 `dispatch` 加入工具清單。本模組沒有修改 `agent.py`。

## 5. 測試

```bash
python -m unittest -v
```

| 項目 | 結果 |
|---|---|
| STEP 4（`tests/test_product_sets.py`） | **72/72** |
| 全套 | **183/183**（原引擎 17、醫療情境 5、照護費用 8、長照給付 15、保險分析 66、產品 Set 72） |
| 其他檢查 | `parity_check`、`products_check`、`check_check`、`agent_check`、`willbridge.demo` 全部通過 |

v1.1 的 56 項測試全部保留，其中 3 項依 v1.2 新規則更新預期值（情境未定義月份不再以 0 計、成本項目名稱、情境索引改用 id 查找），檢查範圍沒有減少。v1.2 新增 16 項回歸測試：
- 審查案例：只有第 12 個月可動用的 1,000 萬定存，Set A 必須不可行、成功率 0、`cash_twd` 為 0。
- 未到期資產在到期月份才加入；提前解約有成本時才可使用並扣成本；條件未知或不允許時不使用；產生器不賣出未到期部位；不合法的 `early_redemption` 被拒絕。
- 至 90 歲完整情境；原情境保留並標示待確認；`zero_for_comparison` 選項；照護費成長只作用於 gross、不放大固定保險給付；每個 Set 都有成長壓力測試結果。
- `fund_fee_rate` 是銀行收益不是客戶成本；信託管理費沒有報價時不計入；已確認報價進入逐月現金流；基金內扣費用不重複扣除；一次性申購費只算新申購、indicative 報價不計入；不合法的費用報價被拒絕。

v1.1 依審查新增的測試：
- 退休 5 年後開始、規劃 30 年。
- 照護第 11 年才開始，且情境結束後不自行補值。
- 逐月模擬和固定月額壓力測試分開；常數現金流時，新模擬與原引擎結果一致。
- 支出元件分開、利息不重複計算、STEP 3 已扣的給付不重複、照護階段生活費不重複。
- 前期現金不足但後期才有保險給付時，使用累積最高點。
- 客戶拒絕信託；interested／unknown 不視為同意；yes 為待審核提案。
- Set A 可行，以及 Set A 為唯一可行方案。
- 已核保但沒有報價時不計入；有報價時計入，並同時計入保費。
- 單身且無子女的客戶；同類目標有兩個以上。
- 定存鎖到第 24 個月、外幣與債券折減；同一筆資產被多個目標或信託重複指定；委託人不是所有權人。
- 意思能力 unknown 時，所有新指示都被擋下。
- 成本不完整時不宣稱支配。

## 6. 仍存在的限制

- 這是規劃比較，不是商品推薦。所有結果都要由理專人工審核，並完成 KYC、核保、法務與會計師確認。
- 照護費預設為今日價格（`care_cost_growth = 0`），成長率只提供參數與壓力測試；成長不套用到保險與公共給付。
- 照護情境短於規劃期間時，以最後階段 gross 照護費延續，是保守假設，仍需理專確認。超過 STEP 3 的 300 個月分析上限的月份不計任何保險或公共給付。
- 未到期資產在到期前不計利息（保守）；提前解約成本只採客戶資料提供的比例，實際條件以銀行為準。張氏案例講義沒有到期日，目前假設可立即動用並列為待確認。
- 客戶費用只採已確認報價，講義沒有任何報價，所以張氏案例的已知客戶成本為 0、成本不完整。基金／ETF 內扣費用假設已反映在原引擎 `fund_return` 的淨報酬中，需與組員確認此假設。
- 退休前的收支結餘不累積成資產（保守）；退休後的租金固定不加通膨。
- 12 個月變現折減、模型風險分數、35% 集中度上限都是模型假設；報酬與波動沿用原引擎。沒有任何華南商品的利率、費率或報酬率。
- 遺產稅以市價估算（課稅價值未提供時）。沒有建模第二次死亡、剩餘財產差額分配請求權、境外資產與婚後財產制。
- 每個方向只產生一個候選方案，不做全域最佳化。自動重新規劃只處理流動性、適合度和保險計入三種限制。
- 尚未在 Bedrock Agent 或前端實際串接測試；v1.2 之後進入整合階段，不再新增功能。
