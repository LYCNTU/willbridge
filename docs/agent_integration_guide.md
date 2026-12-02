# WillBridge Agent Integration Guide（醫療、長照、保險、產品 Set）

給負責 `agent.py`、`api/`、前端的組員。版本：醫療三模組（care_scenarios、care_costs、ltc_benefits）、STEP 3 v1.2（insurance_analysis）、STEP 4 v1.2（product_sets），2026-12-02。全套測試 183/183。

這些模組**沒有修改** `agent.py`、`api/`、`planning.py` 或前端。是否接入、怎麼接，由負責 Agent 的組員決定。所有函式都是確定性的 Python 標準函式庫程式，沒有 API key，也不呼叫外部服務。

## 1. 模組一覽

| 模組 | 用途 | 已有 Agent 工具 | 主要函式 |
|---|---|---|---|
| `willbridge/care_scenarios.py` | 照護情境知識（健康、輕／中／重度失智、身體失能）與固定月額淨需求 | 無（供 STEP 3／前端說明使用） | `get_scenario(scenario_id)`、`care_budget(scenario_id, *, living_monthly, care_monthly, years, confirmed_service_offset=0, confirmed_monthly_insurance=0, one_off_cost=0)` |
| `willbridge/care_costs.py` | 有來源的照護費用項目（外籍看護、日照、護理之家等）→ 每月 gross 照護費 | 無（STEP 4 透過 `care_cost_items` 呼叫） | `load_costs()`、`estimate_monthly(items, *, confirmed_service_offset=0, extra_monthly=0)` |
| `willbridge/ltc_benefits.py` | 長照 2.0 給付額度與部分負擔估算（不是現金給付） | 無 | `load_benefits()`、`estimate_service(category, gross, *, cms, identity, approved, approved_remaining, eligible_tariff, ...)`、`residential_month(year, month, days, gross, *, approved_monthly=None, standard_conditions_confirmed=False)` |
| `willbridge/insurance_analysis.py`（STEP 3 v1.2） | 保單條款比對、逐月照護淨需求與資金缺口 | `TOOL_SPECS`（3 個）＋`dispatch` | `evaluate_policy(policy, facts)`、`analyze_coverage_gap(policies, phases, *, one_off_costs_twd=0, public_benefits=None, as_of=None, surplus_policy="not_carried")`、`load_insurance_rules()` |
| `willbridge/product_sets.py`（STEP 4 v1.2） | Set A–E 方案生成、限制檢查、重新規劃、比較 | `TOOL_SPECS`（2 個）＋`dispatch` | `detect_data_issues(case)`、`assess_needs(case, *, scenario_id=None, params=None)`、`plan_product_sets(case, *, scenario_id=None, directions=("A",…,"E"), params=None)`、`load_case(case_id_or_path)` |

## 2. 輸入與輸出

### care_scenarios
- `get_scenario("moderate_dementia")` → 情境說明、`source_details`、`scope`。未知 id 會拋 `ValueError`。
- `care_budget(...)` → `gross_monthly`、`net_monthly`、`planning_goals`（可直接給 `planning.plan` 的 `care_monthly`、`care_years`）、`warnings`。`years` 必須是 1–25 的整數。
- 失智程度不等於法律行為能力或投保資格，前端顯示時要保留 `warnings`。

### care_costs
- 輸入 `items=[{"id": "migrant_wage_total", "quantity": 1}, {"id": "nursing_double", "quantity": 1}]`。
- 輸出 `gross_care_monthly`、`net_care_monthly`、`items`（含來源）、`warnings`。只能選一種住宿房型；一次性費用不接受。

### ltc_benefits
- `estimate_service` 一次只算一個服務類別、一個期間。輸出含 `status`（`estimate_from_confirmed_inputs` 或待確認）、`estimated_offset_twd`、`copay_twd`、`net_twd`。這是額度抵減，不是現金。
- `residential_month` 計算住宿式機構補助的月份估算，`status` 未確認時為 `pending_confirmation`。

### insurance_analysis（STEP 3 v1.2）

| 工具名稱 | 輸入 | 主要輸出 |
|---|---|---|
| `insurance_evaluate_policy` | `policy`（保單結構，見 `README_insurance_analysis.md`）、`facts`（ADL、CDR、MMSE、診斷等，`basis` 為 documented 或 scenario_assumption） | `benefits[]`：`status`（confirmed／potentially_eligible／not_eligible／unknown）、`claim_status`、`missing`、`unverified`、`clause_basis`、`human_review` |
| `insurance_coverage_gap` | `policies`、`phases`（每階段 `phase_id`、`months`、`gross_care_monthly`、`facts`）、可選 `public_benefits`、`one_off_costs_twd`、`as_of`、`surplus_policy` | `baseline`／`expected_claims`／`with_potential` 三種情境（各含 `funding_gap_twd`、`monthly_cashflow`）、`for_existing_engine`（給 `planning.plan` 的固定月額）、`missing_data`、`human_review_required`、`warnings` |
| `insurance_reference_rules` | 可選 `policy_type` | 比對要點與資料來源 |

限制：`phases` 合計最多 300 個月（25 年）。不判定理賠。

### product_sets（STEP 4 v1.2）

| 工具名稱 | 輸入 | 主要輸出 |
|---|---|---|
| `product_sets_data_issues` | `case` 或 `case_id`（目前只有 `zhang_handout_2026`） | `issues[]`：`code`、`severity`、`field`、`detail`、`action` |
| `product_sets_plan` | `case` 或 `case_id`、`scenario_id`、`directions`、`params` | 見下表 |

`product_sets_plan` 的重要輸出：

| 欄位 | 說明 |
|---|---|
| `outcome` | `feasible_sets_available` 或 `no_feasible_set` |
| `feasible_sets`、`candidates` | 可行方案；可行且未被支配的方案 |
| `care_scenario_status` | `complete`、`incomplete_requires_confirmation` 或 `no_scenario` |
| `needs.monthly` | 逐月 `committed`、`retirement`、`education`、`care`、`total` |
| `sets[].status`、`sets[].conflicts` | 可行性與硬性限制衝突 |
| `sets[].metrics.plan_success_prob` | 逐月現金流蒙地卡羅成功率 |
| `sets[].metrics.care_growth_stress_success_prob` | 照護費成長壓力測試 |
| `sets[].metrics.fixed_stress_success_prob` | 原引擎固定月額壓力測試（不可與上面混用） |
| `sets[].metrics.liquidity_by_month` | 前 12 個月逐月可動用金額與累積需求 |
| `sets[].metrics.client_costs`、`cost_unknown_items` | 客戶成本（只含已確認報價）與待確認項目 |
| `sets[].metrics.bank_revenue_estimate` | 銀行收益估計：內部參考，不是客戶成本 |
| `sets[].trust_structure.trusts[].status` | `proposal`、`pending_client_consent`、`requires_capacity_confirmation` 等 |
| `sets[].explanation` | 中文說明 |
| `comparison.table` | 各方案指標、`dominated_by`、`soft_warnings` |
| `no_solution_reason`、`human_review_required`、`warnings`、`sources` | 無解原因、人工審查清單、必須顯示的警告、來源 |

案例格式見 `README_product_sets.md` 第 2 節。張氏案例的照護情境：`sim_mr_dementia_at_70_to_90`（完整至 90 歲，Demo 建議使用）、`sim_mr_dementia_at_70`（只到 85 歲，保留比較）、`sim_mr_dementia_at_70_upper`（講義上限壓力測試）、`sim_mr_diagnosed_now`（已確診、意思能力有疑義）。全部都是模擬假設。

## 3. 工具註冊方式

STEP 3 與 STEP 4 的 `TOOL_SPECS` 都使用和 `willbridge/agent.py` 相同的 Bedrock Converse `toolSpec` 格式。`dispatch(name, args)` 回傳可 JSON 序列化的 dict，錯誤時回傳 `{"error": ..., "tool": ...}`，不會拋出例外。

建議由負責 `agent.py` 的組員自行加入（以下只是範例，本模組沒有改動 `agent.py`）：

```python
# willbridge/agent.py（由組員決定是否採用）
from . import insurance_analysis, product_sets

EXTRA_TOOLS = {
    **{t["toolSpec"]["name"]: insurance_analysis.dispatch for t in insurance_analysis.TOOL_SPECS},
    **{t["toolSpec"]["name"]: product_sets.dispatch for t in product_sets.TOOL_SPECS},
}
TOOL_SPECS = TOOL_SPECS + insurance_analysis.TOOL_SPECS + product_sets.TOOL_SPECS

# 在 dispatch(name, args) 的最前面：
#     if name in EXTRA_TOOLS:
#         return EXTRA_TOOLS[name](name, args)
```

注意：
- `api/tool.py` 以 `agent.TOOL_SPECS` 建立允許清單，所以加入 `TOOL_SPECS` 後，HTTP 端也會開放這 5 個工具。
- `product_sets_plan` 跑張氏案例約 2 秒（5 個 Set、每個 500 次逐月模擬），呼叫端逾時建議設 30 秒以上。需要更快時可傳 `params={"mc_sims": 200}`（約 0.8 秒）。
- 輸出約 140 KB（逐月 360 筆、每個 Set 的確定性試算）。回給 LLM 前建議只保留 `outcome`、`care_scenario_status`、`comparison.table`、各 Set 的 `status`、`conflicts`、`explanation`、`metrics` 中的主要指標、`cost_unknown_items`、`warnings`；完整 JSON 交給前端畫圖。
- 醫療三模組目前沒有 `TOOL_SPECS`。若要讓 Agent 直接查詢，可由組員包成工具；否則透過 STEP 3／STEP 4 間接使用即可。

## 4. 建議調用順序

1. **資料檢查**：`product_sets_data_issues`。把 `requires_confirmation`、`requires_verification`、`blocks_*` 的項目先列給理專。
2. **照護情境與費用**（說明用）：`care_scenarios.get_scenario`、`care_costs.estimate_monthly`。STEP 4 的情境可直接用 `care_cost_items`，不必另外呼叫。
3. **長照給付**（有核定資料時）：`ltc_benefits.estimate_service`／`residential_month`，結果放進 STEP 3 的 `public_benefits`。未核定的給付不計入 baseline。
4. **保單比對**：每張保單呼叫 `insurance_evaluate_policy`，列出 `missing` 與 `human_review`。
5. **照護資金缺口**：`insurance_coverage_gap`。STEP 4 內部也會用 baseline 呼叫一次，所以要看完整產品方案時可以直接跳到第 6 步。
6. **產品方案**：`product_sets_plan`，先用 `sim_mr_dementia_at_70_to_90`，再視需要換情境或 `params` 比較。
7. **呈現**：一定要顯示 `warnings`、`human_review_required`、`care_scenario_status`、`cost_unknown_items`，以及每個信託的 `status`。

原有的 `plan_trust`（`planning.plan`）仍是固定月額引擎；需要給它照護月額時，使用 `insurance_coverage_gap` 回傳的 `for_existing_engine`。

## 5. 呈現規則（Agent 系統提示可直接引用）

- 結果是規劃比較，不是商品推薦；最終方案由理專審核，並需 KYC、核保、法務、會計師確認。
- 失智等照護情境都是模擬假設，必須標示。失智程度不等於法律行為能力。
- `plan_success_prob`（逐月）與 `fixed_stress_success_prob`（固定月額壓力測試）不可混用。
- `weighted_risk` 是模型風險分數，不是商品 RR 等級。
- `pending_client_consent` 代表客戶尚未同意信託；`trust_willingness = no` 時不會出現新信託。
- 新保單只有在投保意願 yes、正式核保、並有報價時才計入；否則是待報價提案。
- 成本不完整時要說明 `cost_unknown_items`；`bank_revenue_estimate` 不可向客戶當成費用說明，也不是方案選擇的依據。
- 不得編造華南商品的費率、利率、保費或報酬率；具名商品只能來自 `data/hn_products.json`。

## 6. 驗證指令

```bash
python -m unittest -v                     # 183/183
PYTHONPATH=. python scripts/parity_check.py
node scripts/products_check.js && node scripts/check_check.js && node scripts/agent_check.js
python -m willbridge.demo
```
