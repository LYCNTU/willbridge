# WillBridge STEP 3：保險保障缺口分析 v1.2（2026-12-02）

這是一個獨立模組，**不修改**原金融引擎（`planning.py`、`models.py`）、Agent 架構（`agent.py`、`api/`）、前端或前三個醫療模組，只用到 Python 標準函式庫。

| 檔案 | 用途 |
|---|---|
| `data/insurance_rules_tw.json` | 保單類型的比對要點、觸發條件種類、資格與理賠狀態定義、三種現金流情境、規劃規則、資料來源。這是參考資料，不是任何一張保單的條款 |
| `willbridge/insurance_analysis.py` | 驗證保單結構、比對條款、判斷資格與理賠狀態、處理同一保單的逐月事件、產生逐月現金流與資金缺口、提供 Agent 工具規格 |
| `tests/test_insurance_analysis.py` | 66 項測試（v1.0 有 23 項，v1.1 新增 28 項，v1.2 新增 15 項） |

和既有 `models.Policy` 的關係：`models.Policy` 是稅務自檢用的，沒有理賠條件欄位。本模組另外建立理賠用的保單格式，可以用 `policy_id` 對應到同一張保單。

## v1.2 修正摘要（2026-12-02）

| 問題 | v1.1 行為 | v1.2 修正 |
|---|---|---|
| 1. 公共長照給付可能重複扣除 | 階段的舊欄位 `confirmed_public_offset_monthly` 和 `public_benefits` 的 `service_offset` 會相加。毛照護費 50,000 元、兩邊各填 10,000 元時，每月抵減 20,000 元，6 個月 baseline 缺口 180,000 元 | 同一月份只要同時出現舊欄位與任何一筆 `service_offset`（不論是否核定）就拋出 `ValueError`，訊息列出重疊的項目，請使用者只保留一種。期間不重疊時可以並存，每個月只會計一次 |
| 1. `estimate_service` 未確認也進 baseline | `module_status` 沒填時視為已確認，同一案例 baseline 第 1 個月抵減 10,000 元 | 來源為 `ltc_benefits.estimate_service` 或 `ltc_benefits.residential_month` 時，`module_status` 必須是 `estimate_from_confirmed_inputs` 才能列入 baseline 和 expected_claims，沒填或其他值都改列 pending（只進 with_potential），並在 `warnings` 說明。`approval_status` 沒填也改列 pending，填了不合法的值仍然報錯 |
| 2. 核准金額未確認仍進 baseline | 只要理賠狀態是 approved／paid 且有下次給付月份，就用條款金額計入 baseline。兩項給付都只填 `approved` 時，baseline 計入 360,000 元定期給付和 300,000 元一次金，缺口 0 | baseline 必須同時有：已核准或給付中、`next_payment_month`、已確認的金額。金額可以是 `claim.approved_amount_twd`，或人員核對後明確設定 `claim.amount_verified_equals_clause: true`（必須是布林值），才可用條款金額。只有核准狀態不夠，這類給付改列 `expected_claims`，並在 `cashflow_detail` 註明「核准金額未確認」。同一案例 v1.2 的 baseline 缺口是 600,000 元，expected_claims 仍是 0 |
| 自我檢查：錨定階段 | 前一階段是情境假設、後一階段才是已核對文件時，後面階段的給付不會進入 expected／baseline | 每種情境各自找第一個符合該情境條件的階段當起點（`V12AnchorTests`） |

範例資料中原本只寫 `{"status": "approved"}` 的已核准 fixture，v1.2 補上 `approved_amount_twd`（300,000／30,000），失能險 fixture 改用 `amount_verified_equals_clause: true`，分別測試兩種確認方式。

## v1.1 修正摘要（對應獨立審查）

| 問題 | 修正方式 |
|---|---|
| P0-1：`unverified_fields` 沒有影響判斷 | 欄位路徑會對應到 8 類關鍵欄位：條款（clause）、金額（amount）、期間次數（limits）、免責／等待期（elimination）、理賠狀態（claim）、剩餘額度（remaining）、持續條件（continuation）、保單狀態（policy_status）。只要有其中一類未核對，該給付最多只能是 `potentially_eligible`，不會進入 baseline 和 expected_claims。路徑寫法支援 `benefits[1].payment.amount_twd`、`ltc_monthly.payments_made`、`clause_source.version`、`status`。無法辨識的路徑會保守地套用到整張保單 |
| P0-2：較晚發生的契約終止沒有生效 | 改成每張保單逐月處理事件：每個月份依保單列出的順序處理到期的給付；互斥群組由最先實際給付的項目取得；給付後終止契約的那一筆，當月其他給付照付，之後的月份全部不計。審查案例重跑後，定期給付只計 4 個月，共 120,000 元 |
| P0-3：一次金沒有檢查免責期內是否持續符合條件 | 新增欄位 `elimination_requires_continuous_eligibility`：`true` 表示免責期內每個月都必須符合，中斷就沒有取得給付權利；`false` 表示符合條件當下就取得權利；未填時不能列為 `confirmed`，計算時也保守視為必須持續符合。可用 `as_of` 加上第一階段已核對的 `qualifying_date` 自動扣除已經過的免責日數，也可以直接填 `elimination_elapsed_days` |
| P1-4：條款符合和理賠核准沒有分開 | 保留原本的四種資格狀態。另外每個給付項目都有自己的 `claim`：status（`not_filed`／`in_review`／`approved`／`denied`／`paid`）、`approved_amount_twd`、`next_payment_month`。現金流分成三種情境：baseline 只計已核准且金額和下次給付月份都確定的給付；符合條款但還沒核准的放在 `expected_claims`；`with_potential` 是敏感度分析 |
| P1-5：沒有逐月現金流 | 新增 `monthly_cashflow`，逐月列出毛照護費、生活費、公共服務抵減、公共現金補助、定期給付、一次性與年度給付、一次性支出、超額給付與使用假設、當月淨現金需求、累積淨需求。`funding_gap_twd` 改成考慮時間的金額，也就是累積淨需求的最高點；忽略時間的總額另外放在 `funding_gap_ignoring_timing_twd` 供對照 |
| P1-6：公共給付的來源與時程 | 新增 `public_benefits`，區分 `service_offset`（服務費用抵減）和 `cash_subsidy`（事後撥付的現金補助），並記錄來源、核定狀態、適用月份或實際撥付月份。只有 `approved` 且模組狀態為 `estimate_from_confirmed_inputs` 的項目會進入 baseline。如果把住宿式補助當成每月抵減、把 `estimate_service` 的結果當成現金、照護費已是扣除補助後的淨額又再扣一次、或抵減超過毛照護費，都會直接報錯 |
| P1-7：輸入驗證與跨保單測試 | 新增測試涵蓋：多張保單同時給付、個別給付核准或拒賠、金額未確認、期限或剩餘額度未知、契約在其他給付之後終止、免責期內不再符合、未來一次金不能補先前支出、長照補助重複扣除、缺少必填照護費（`gross_care_monthly` 改為必填）、條款要求專科醫師但還沒確認（新增 `requires_specialist`） |
| README | 修正 v1.0 範例中公共抵減數字（18,392 與 19,312）不一致的問題，下面的範例都是實際執行的結果 |

## 1. 兩種狀態

**資格狀態**（和 v1.0 相同）

| 狀態 | 條件 |
|---|---|
| `confirmed` | 條款原文已核對、事實是已核對的醫療文件、除外責任已審視且不適用、保單有效、等待期已過、條款要求的專科醫師診斷已確認、金額、期間或上限、免責期與是否須持續符合都已確定，而且沒有關鍵欄位列在 `unverified_fields`；或者保險公司已核准，且金額和時程都已知 |
| `potentially_eligible` | 觸發條件看起來符合，但上面任何一項還沒確認（例如事實只是情境假設） |
| `not_eligible` | 保單失效、該給付已拒賠、額度用完、適用除外責任、條件不符，或仍在等待期內 |
| `unknown` | 資料不足，無法判斷 |

**理賠狀態**（v1.1 新增，每個給付項目分開記錄，沒填時沿用保單層級的 `claim.claim_status`）：`not_filed`、`in_review`、`approved`、`denied`、`paid`。

**現金流情境**

| 情境 | 計入的保險給付 | 計入的公共給付 |
|---|---|---|
| `baseline` | `confirmed`，且已核准或給付中，有核准金額（或條款金額）和 `next_payment_month` | `approved` |
| `expected_claims` | `confirmed`（包含還沒申請或審查中） | `approved` |
| `with_potential` | `confirmed` 加上 `potentially_eligible` | 加上 `pending` |

`unknown` 在任何情境都不計入，只列為不確定性。已經給付過的一次金（`paid`）不再列入未來的現金流，因為這筆錢應該已經在客戶的資產裡。

## 2. 保單資料格式

```json
{
  "policy_id": "P-LTC", "name": "保單名稱", "insurer": "保險公司",
  "policy_type": "long_term_care | disability | catastrophic_illness | specified_illness | medical | life",
  "status": "in_force | paid_up | premium_waived | lapsed | terminated | surrendered | expired | unknown",
  "issue_date": "2015-01-01", "sum_insured_twd": 30000,
  "clause_source": {"document": "條款名稱", "version": "核准文號或版本日", "verified": true},
  "claim": {"claim_status": "not_filed", "exclusion_review": "not_reviewed | none_apply | applies"},
  "unverified_fields": ["benefits[1].payment.amount_twd"],
  "benefits": [{
    "benefit_id": "ltc_monthly", "label": "長期照顧分期保險金", "clause_ref": "第11條",
    "trigger": {"logic": "any", "min_duration_months": 3, "permanent_waives_duration": true,
                "conditions": [
                  {"kind": "adl_min_count", "min": 3, "adl_items": ["eating","transferring","toileting","bathing","walking","dressing"]},
                  {"kind": "cdr_min", "min": 2, "requires_specialist": true}]},
    "payment": {"mode": "lump_sum | monthly | annual | reimbursement | per_day", "amount_twd": 30000,
                "max_payments": 120, "max_total_twd": null, "benefit_period_months": null,
                "unlimited_while_eligible": null},
    "waiting_period_days": 0,
    "elimination_period_days": 90,
    "elimination_requires_continuous_eligibility": true,
    "elimination_elapsed_days": null,
    "requires_status_continuation": true,
    "paid_to_date_twd": 0, "payments_made": 0,
    "exclusive_group": null, "terminates_policy_on_payment": false,
    "claim": {"status": "approved", "approved_amount_twd": 30000, "next_payment_month": 2,
              "amount_verified_equals_clause": null},
    "exclusions": ["依條款原文逐條輸入"]
  }]
}
```

- baseline 只採用 `claim.approved_amount_twd`。沒有核准金額時，只有在理專或核保人員核對過核准函、確認核准金額等於條款金額，並設定 `amount_verified_equals_clause: true` 時，才會用 `payment.amount_twd`（v1.2）。
- 定期給付必須填 `max_payments`、`max_total_twd`、`benefit_period_months` 其中之一，或明確填 `unlimited_while_eligible: true`，否則不能列為 `confirmed`。
- 免責期換算成月份時，以 30 日為一個月、無條件進位。
- 觸發條件種類：`adl_min_count`、`cdr_min`、`mmse_max`（`max_exclusive`）、`diagnosis_any`（`icd_prefixes`／`terms`）、`disability_grade_max`（1 為最重）、`nhi_catastrophic_certificate`（`excluded_categories`）、`hospitalized`、`death`、`other`（一律需要人工判斷）。任何條件都可以加上 `requires_specialist`。
- 欄位留空不會報錯，只會列入 `missing_fields` 並降級狀態。格式錯誤（負數、未知類型、重複 ID、非法日期）才會拋出 `ValueError`。

被保險人的事實資料（facts）：

```json
{"basis": "documented | scenario_assumption",
 "adl_dependent_items": ["bathing", "dressing", "walking"], "cdr": 2, "mmse": null,
 "assessed_by_specialist": true,
 "diagnoses": [{"icd": "G30.1", "term": "阿茲海默症", "specialist_confirmed": true}],
 "disability_grade": null, "nhi_catastrophic_certificate": null, "nhi_catastrophic_categories": null,
 "hospitalized": null, "condition_duration_months": 6, "condition_permanent": false,
 "qualifying_date": "2026-06-01"}
```

`null` 代表不知道，不是「沒有」；`[]` 代表已確認沒有。情境名稱不會被自動換算成 CDR、ADL 或失能等級。

## 3. 照護階段與公共給付

```json
{"phase_id": "home", "months": 12, "gross_care_monthly": 22990, "living_monthly": 30000,
 "care_cost_basis": "gross", "facts": {}}
```

`gross_care_monthly` 是必填欄位。`confirmed_public_offset_monthly` 仍然可以用（為了和 v1.0 相容），會被視為整個階段都已核定的服務抵減。**v1.2：同一月份不能同時使用這個舊欄位和 `public_benefits` 的 `service_offset`，否則直接報錯**；新資料建議只用 `public_benefits`，因為它可以記錄來源、核定狀態和模組狀態。

```json
[{"benefit_id": "ltc_care", "kind": "service_offset", "source": "ltc_benefits.estimate_service",
  "approval_status": "approved", "module_status": "estimate_from_confirmed_inputs",
  "monthly_amount_twd": 19312, "start_month": 1, "end_month": 12},
 {"benefit_id": "residential", "kind": "cash_subsidy", "source": "ltc_benefits.residential_month",
  "approval_status": "pending", "payments": [{"month": 19, "amount_twd": 90000}]}]
```

`ltc_benefits` 來源的項目必須同時是 `approval_status: "approved"` 和 `module_status: "estimate_from_confirmed_inputs"` 才會進入 baseline；兩者缺一就只進 with_potential。

## 4. 計算邏輯

```
當月淨需求（保險前） = 毛照護費 + 生活費 − 公共服務抵減
當月淨現金需求       = 當月淨需求 + 一次性支出 − 定期給付（依 surplus_policy）
                       − 一次性與年度給付 − 公共現金補助
累積淨需求           = 逐月加總
funding_gap_twd      = max(0, 累積淨需求的最高點)  → 期初需要準備的資金（未計利息與通膨）
```

- 一次金與年度給付只在實際給付的月份入帳，不會攤成每月收入，也不能回補給付之前的支出。
- `surplus_policy="not_carried"`（預設，保守）：某月定期給付超過當月需求的部分不拿去補其他月份。`"carry_forward"`：多出來的錢留著，用在之後的月份。
- 已核准的定期給付延續到後面「情境假設」階段時，前提是那個階段仍然符合觸發條件；如果假設情況好轉而不再符合，給付就停止。

同一張保單內的逐月事件規則：
1. 按月份由早到晚處理；同一個月內，依保單列出的給付順序處理。
2. 互斥群組（`exclusive_group`）由最先實際給付的項目取得，同群組的其他項目整筆不計。
3. 給付後終止契約（`terminates_policy_on_payment`）：當月其他給付照付，之後的月份不計。實際的終止時點要依條款核對，這屬於 requires_verification。
4. 終止只影響同一張保單，不影響其他保單。

## 5. 範例（實際執行結果）

虛構的長照險（測試用的 fixture）設定：每月 30,000 元已核准（`approved_amount_twd` 30,000）、第 2 個月開始給付；一次金 300,000 元審查中。v1.2 起，如果只填 `status: approved` 而沒有核准金額，定期給付會移到 expected_claims，baseline 缺口變成 2,134,136 元。
- 第一階段：已核對文件的 CDR 2，共 12 個月，居家日照毛額 22,990 元，生活費 30,000 元，`estimate_service` 已核定的服務抵減 19,312 元。
- 第二階段：情境假設的 CDR 3，共 24 個月，住宿機構費用 60,000 元，生活費 10,000 元；住宿補助待核定，第 19、25、31 個月各撥付 90,000 元。
- 第 1 個月有一筆輔具支出 50,000 元。

| 項目 | baseline | expected_claims | with_potential |
|---|---|---|---|
| 總需求 | 2,134,136 | 2,134,136 | 2,134,136 |
| 定期保險給付（第 2–36 個月） | 1,050,000 | 1,050,000 | 1,050,000 |
| 一次金 | 0 | 300,000 | 300,000 |
| 公共現金補助 | 0 | 0 | 270,000 |
| 資金缺口（考慮時間） | **1,084,136** | 784,136 | 514,136 |
| 每月缺口：居家／機構 | 33,678 → 3,678／40,000 | 同左 | 同左 |

`uncertainty`：`gap_difference_twd`＝570,000（所有未確認項目造成的差額），`pending_claims_effect_twd`＝300,000（審查中的一次金）。

`monthly_cashflow` 第 1 列：

```json
{"month": 1, "phase_id": "moderate_documented", "gross_care_twd": 22990, "living_twd": 30000,
 "public_service_offset_twd": 19312, "public_cash_subsidy_twd": 0, "recurring_insurance_twd": 0,
 "lump_and_annual_insurance_twd": 0, "one_off_expense_twd": 50000, "net_need_before_insurance_twd": 33678,
 "monthly_shortfall_twd": 33678, "recurring_surplus_twd": 0, "recurring_surplus_unused_twd": 0,
 "net_cash_need_twd": 83678, "cumulative_net_need_twd": 83678, "required_capital_to_date_twd": 83678}
```

## 6. Agent 介接規格

| 函式 | 輸入 | 輸出重點 |
|---|---|---|
| `load_insurance_rules()` | 無 | 參考規則與資料來源 |
| `validate_policy(policy)` | 保單 | `missing_fields`、`unverified_fields`、`unverified_by_benefit`、`warnings`；格式錯誤時拋出 `ValueError` |
| `evaluate_policy(policy, facts)` | 保單、事實資料 | 每個給付項目的 `status`、`claim_status`、`claim`、`trigger_met`、`trigger_evaluation`、`missing`、`unverified`、`reasons`、`human_review`、`clause_basis`、`payment`、`exclusions` |
| `analyze_coverage_gap(policies, phases, *, one_off_costs_twd=0, public_benefits=None, as_of=None, surplus_policy="not_carried")` | 見第 3 節 | 見下方 |
| `TOOL_SPECS`、`dispatch(name, args)` | Bedrock Converse `toolSpec` 格式 | 錯誤以 `{"error": ...}` 回傳，不拋出例外 |

`analyze_coverage_gap` 的輸出：
- `baseline`／`expected_claims`／`with_potential`：每個情境都有 `total_need_twd`、`recurring_insurance_twd`、`lump_sum_insurance_twd`、`public_cash_subsidy_twd`、`one_off_costs_twd`、`shortfall_before_lump_sums_twd`、`funding_gap_twd`、`funding_gap_ignoring_timing_twd`、`ending_cumulative_need_twd`、`unused_recurring_surplus_twd`、`by_phase`、`monthly_shortfall`、`monthly_cashflow`、`benefits_counted`、`benefits_dropped_by_policy_rules`、`method`
- `policies[].benefits[]`：每個階段的狀態、理賠狀態、未核對欄位、各情境的現金流（`counted`、`total_twd`、`first_month`、`last_month`、`note`）
- `public_benefits`：每一筆公共給付計入了哪些情境
- `uncertainty`、`missing_data`、`human_review_required`、`warnings`、`sources`
- `for_existing_engine`：`care_monthly`（基準缺口中最高的月額，給 `care_scenarios.care_budget`、`planning.plan` 這類固定月額引擎使用）、`care_years`、`one_off_reserve_twd`、`lump_sum_confirmed_twd`、`required_capital_twd`、`monthly_net_cash_need_twd`（逐月序列，供 STEP 4 使用）

所有輸出都可以 `json.dumps`。組員註冊工具時不需要修改本模組：

```python
from willbridge import insurance_analysis as ins
tools = TOOL_SPECS + ins.TOOL_SPECS
if name.startswith("insurance_"): out = ins.dispatch(name, args)
```

## 7. 資料來源（查閱日 2026-12-01）

| 來源 | 用途 | 狀態 |
|---|---|---|
| [保險法](https://law.lia-roc.org.tw/Law/Content?lsid=FL006746)（2025-06-18 修正，壽險公會法規資料庫轉載） | 第 64、65、107-1、125、127、131 條 | 已讀過條文；正式引用以全國法規資料庫為準 |
| [長期照顧保險單示範條款](https://www.6laws.net/6law/law3/長期照顧保險單示範條款.htm)（金管會；104-03-26 金管保壽字第10402021660號；108-04-09 金管保壽字第10804904941號） | 長照狀態的參考定義、一次金與分期金、覆查、除外責任 | **requires_verification**（第三方網站轉載） |
| [長照險示範條款修正條文對照表](https://law.lia-roc.org.tw/Law/GetFile/0000259711) | ICD-10 修正，可能也調整了 MMSE 與分辨障礙的規定 | **requires_verification**（PDF 文字擷取不清楚） |
| [人壽保險單示範條款](https://law.lia-roc.org.tw/Law/Content?lsid=FL006853)（2024-09-23 修正） | 完全失能等級附表 7 項 | 已讀過 |
| [安達人壽全民守護重大傷病健康保險條款](https://life.chubb.com/tw-zh/_assets/documents/全民守護重大傷病健康保險-條款.pdf) | 重大傷病險常見寫法的單一商品實例 | 只代表這一個商品 |
| [今周刊 2016-01-21 報導](https://www.businesstoday.com.tw/article/category/183021/post/201601210018/) | 重大疾病甲型／乙型 | **requires_verification**（新聞報導，不是主管機關公告） |

v1.1 和 v1.2 都沒有新增或補造任何條款內容。

## 8. 測試

```bash
python -m unittest -v
```

| 版本 | 保險分析 | 全套 | 其他檢查 |
|---|---|---|---|
| v1.0 | 23/23 | 68/68 | 全部通過，但審查指出的 3 個 P0 錯誤在 v1.0 都可以重現（未核對金額仍是 `confirmed`；終止契約後仍計 360,000 元；免責期中斷仍在第 4 個月給付一次金） |
| v1.1 | 51/51 | 96/96（原引擎 17、醫療情境 5、照護費用 8、長照給付 15、保險分析 51） | `parity_check`、`products_check`、`check_check`、`agent_check`、`willbridge.demo` 全部通過 |
| v1.2 | **66/66** | **111/111**（原引擎 17、醫療情境 5、照護費用 8、長照給付 15、保險分析 66） | 同上，全部通過 |

v1.2 新增 15 項：`V12AnchorTests` 1 項、`V12PublicOffsetDedupTests` 7 項（審查案例 50,000／10,000／10,000 報錯、待核定項目重疊也報錯、期間不重疊時只計一次、單獨使用任一欄位結果相同、`estimate_service` 與住宿式補助缺 `module_status` 不進 baseline、缺 `approval_status` 不進 baseline）、`V12ApprovedAmountTests` 7 項（只有核准狀態的定期 360,000 元與一次金 300,000 元改列 expected_claims、paid 沒有金額、核准金額優先於條款金額、核對旗標、旗標為 false 或缺給付月份或審查中都不進 baseline、旗標必須是布林值、說明文字）。

v1.2 調整的既有測試（都是因為規格變嚴格，數值預期不變）：
1. `APPROVED` fixture 補上 `approved_amount_twd`；`test_multiple_policies_pay_together` 的失能險改用核對旗標。受影響的 4 項測試（`test_continuation_into_scenario_phase_and_stop`、`test_lump_sum_not_monthly_income`、`test_monthly_rows`、`test_unverified_amount_blocks_confirmed_and_baseline`）和這一項的數值都沒變。
2. `test_residential_subsidy_is_cash_at_receipt` 補上 `module_status`，否則依新規則不會進 baseline；缺少時的行為另由新測試檢查。
3. `test_double_deduction_rejected` 的第二個斷言原本是「舊欄位加新欄位超過毛照護費才報錯」，現在只要同月重疊就報錯，所以斷言仍然成立且更嚴格。

v1.1 調整了以下 v1.0 測試的預期，每一項都是因為規格修正，不是放寬標準：
1. `test_lump_sum_not_monthly_income`：原本是在 baseline 檢查「已確認但未核准」的給付，現在改在 `expected_claims` 檢查同樣的數字（包含 20,000／360,000／300,000／240,000／0）。另外新增一項斷言：baseline 不含未核准的理賠。`for_existing_engine.care_monthly` 從 20,000 改成 50,000，因為 baseline 不再計入未核准的給付；改用已核准的 fixture 時仍是 20,000，測試也有驗證。
2. `test_elimination_and_limits`：補上 `elimination_requires_continuous_eligibility=True`。免責期大於 0 時這個欄位現在是必要條件，數值結果（第 4–7 個月、120,000 元）不變，改在 `expected_claims` 檢查。
3. `test_max_total_cap`、`test_exclusive_and_terminating_benefits`、`test_surplus_not_carried`：改在 `expected_claims` 檢查，數值不變。
4. `test_continuation_into_scenario_phase_and_stop`：改用已核准的 fixture，仍然在 baseline 檢查，數值不變。

## 9. 尚未完成與限制

- 不讀取保單 PDF，條款需要人工輸入並核對。
- 長照險示範條款現行版本、健康／傷害保險失能程度表、重大疾病公告原文，仍待以官方版本核對。
- 契約終止的時點、同月給付是否照付，目前採固定的保守規則，各條款可能不同。
- 免責期以 30 日為一個月概算。給付時點以月為單位，沒有日曆日。
- 沒有模擬：身故使給付終止、保費豁免、保單貸款、外幣匯率、通膨與投資報酬（交給既有引擎）、分期金保證期數給付給繼承人、實支實付的醫療費用。
- 公共給付只接受使用者填入的核定金額與月份，不會自動判斷資格。跨月結轉、地方加碼沿用 `ltc_benefits` 的限制。
- 新投保的可行性（保險法第 64、107-1、127 條）屬於 STEP 4，本模組沒有實作。
- 尚未在 Bedrock、LangGraph、n8n 或前端實測。所有結論都需要理專人工審核。
