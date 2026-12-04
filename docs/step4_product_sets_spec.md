# STEP 4 開發規格：金融產品 Set 生成、比較與重新規劃（v1.2）

版本：product_sets/1.1（2026-12-02，依獨立程式審查修正；v1.0 → v1.1 差異見 README_product_sets.md 第 1 節）
依據：台灣金融研訓院 2026 菁英講座「高資產客戶財富管理」講義（麥瑋玲，以下簡稱講義）、STEP 4 需求、STEP 3 v1.2 介面、原金融引擎。

> 講義是教學資料。它可以佐證理專的工作內容與規劃流程；**不能**用來主張華南沒有類似系統、理專目前花多少時間，也不能當成競品分析的證據。講義中的稅務與信託試算是教學舉例，正式計算必須依現行法規並由會計師或法務確認。

## 1. 理專工作流程（講義 P.69–89）與 WillBridge 的介入點

| 講義流程 | 講義內容摘要 | WillBridge 介入方式 | 價值（不涉及工時或競品主張） |
|---|---|---|---|
| 工作範圍（P.70） | 財務分析、投資管理、稅務規劃、退休規劃、風險管理、產品諮詢 | 一次呼叫產出四層 Set（資產配置、保險、信託、傳承） | 把分散在不同主題的分析放在同一份可比較的結果 |
| 收入與考核（P.71） | 獎金以手續費收入為主，主管機關要求考量客戶資產變化與整體服務 | 最佳化目標**不含**銀行收益；只計客戶端成本（`annual_cost_known_twd`，未知成本另列）與換手金額（`turnover_twd`） | 規劃結果以客戶目標為中心，可作為合規說明 |
| 職場挑戰（P.72） | KYC、適合度、反洗錢等合規要求 | 硬性限制 `suitability_kyc`：KYC 未確認只能用存款類 | 系統直接擋下不適合的配置 |
| 收集客戶資訊（P.79–82） | 量化資料（資產負債、收支、保單、目標）與非量化資料（價值觀、保險看法、決策者） | `detect_data_issues`：矛盾數字、合計不符、單一來源、KYC／保單／核保／意思能力缺漏 | 在規劃前列出要問客戶的問題，避免以錯誤數字規劃 |
| 發掘需求（P.83–85） | 量化目標與現況的落差、找出現有工具不利達成目標的部分 | `assess_needs`：把確定支出、退休、各教育目標、STEP 3 照護淨需求整理成規劃期間的逐月現金流（張氏 360 個月），並分成講義 P.16 的四個期限區間 | 落差有數字、有時間分布，不只是平均值 |
| 選擇產品（P.87） | 推薦與方案相符的產品與服務 | 只用通用資產類別與 `data/hn_products.json` 中的商品名稱（`catalog_only`） | 不會出現捏造的商品、費率或報酬率 |
| 執行（P.86） | 確定方案、協調其他專業人員 | 每個 Set 列出 `human_review_required`（KYC、核保、信託條款、會計師、法遵） | 清楚標示哪些事項要轉給哪種專業人員 |
| 追蹤調整（P.88–89） | 儲蓄落差、到期資產、意外收支、家庭與健康變化 | 重新規劃：資料或限制改變（例如 KYC 完成、核保與報價、意思能力改變、資產到期）時重跑；硬性限制失敗時自動調整 | 健康變化（例如模擬失智）可立即看到哪些動作被凍結 |


## 2. 規則分類

規則存放在 `data/product_set_rules.json`，所有經驗法則都可以用 `params` 覆寫。

### 2.1 硬性限制（違反就不可行，Set A 也一樣判斷）

| 代碼 | 規則 |
|---|---|
| `conservation` | 配置前後資產總額相同；信託金額不得超過其底層部位 |
| `cross_goal_reuse` | 同一筆資產被多個目標或多個信託指定的合計，不得超過該資產；不得指向不存在的資產 |
| `ownership` | 信託委託人必須是被指定資產的所有權人 |
| `liquidity_committed_12m` | 前 12 個月逐月檢核：各月可動用、未指定其他用途的低風險資產（依實際可動用月份；到期前只在允許提前解約且成本已知時計入並扣成本；贖回與匯率折減），加上照護與教育專款中屬於該目標的部分，必須 ≥ 該月累積淨需求 |
| `suitability_kyc` | 新申購需要 KYC 的類別時，KYC 必須已確認，且類別模型風險 ≤ 承受度 |
| `capacity` | 意思能力有疑義或失能者不得有新指示（`tax_risk.check_action`）；意思能力 `unknown` 的人，在確認前任何新指示都不可執行 |
| `trust_preference` | 客戶拒絕信託（`no`）時，不得出現需要新成立的信託 |
| `insurance_eligibility` | 新保單只有在投保意願為 yes、已正式核保（underwritten）、並有保額、年繳保費與繳費年期的報價時，才可計入 |
| `keep_home` | 客戶要求保留自用住宅時，不得動用 |
| `catalog_only` | 具名商品必須在 `hn_products.json` 中 |
| `hard_goals_funded` | 每個 hard 目標都要有指定資金來源；逐月現金流蒙地卡羅成功率 ≥ `min_plan_success`（預設 50%） |
| `resources_sufficient` | 指定需求合計 ≤ 金融資產 |

### 2.2 軟性限制（只提醒）

| 代碼 | 規則 |
|---|---|
| `emergency_months` | 未指定用途、12 個月內可變現的低風險資產 ≥ N 個月支出（預設 6，講義 P.14、P.16 參考 3–6） |
| `horizon_matching_5y` | 低風險資產 ≥ 未來 5 年逐月需求（講義 P.16） |
| `equity_share_guide` | 股票比重與「100－年齡」差距 ≤ 15 個百分點（講義 P.15，僅參考） |
| `concentration` | 單一類別 ≤ 35%（模型假設） |
| `success_target` | 逐月現金流成功率 ≥ 90% |
| `fixed_monthly_stress` | 固定月額壓力測試成功率 ≥ 90%（只是壓力測試） |
| `willingness_unknown` | 信託尚待客戶同意，或投保意願未確認 |
| `capacity_unconfirmed` | 意思能力是假設的（資料未載明） |
| `asset_protection_unmet` | 教育或資產保護目標沒有信託保護（拒絕信託或金額未定） |
| `cost_incomplete` | 有未知成本 |

### 2.3 比較目標

`plan_success_prob`、`fixed_stress_success_prob`、`goal_protection`、`liquidity_months`、`estate_tax_liquidity_coverage`、`weighted_risk`（模型風險分數，不是商品 RR）、`annual_cost_known_twd`、`turnover_twd`。銀行收益不是目標。成本不完整時不宣稱支配。

### 2.4 人工審查

KYC 與適合度、核保與報價、信託契約條款、遺產稅與贈與稅正式試算、資料矛盾、模擬情境、境外保單議題，以及 `detect_data_issues` 標為 `requires_confirmation`／`human_review` 的項目。

### 2.5 講義內容對應

| 講義 | 轉成的規則 |
|---|---|
| P.14、P.16 緊急預備金 3–6 個月，以存款為主 | soft `emergency_months`（預設 6，可調） |
| P.15 100－年齡 | soft `equity_share_guide`（可關閉） |
| P.16 1 年／2–5 年／5–20 年／20 年以上 | 逐月現金流的 `timeline.buckets`、hard `liquidity_committed_12m`、soft `horizon_matching_5y` |
| P.17 期限 × 風險偏好矩陣 | `horizon_matrix`（教學參考）；KYC 確認後 D 方向的新配置類別依承受度決定 |
| P.20–35 信託 | 安養信託、他益信託；信託只指向底層部位，客戶意願決定狀態 |
| P.36–45 保險與遺產稅、實質課稅 8 態樣 | 計入的新稅源保單經 `tax_risk.lint_policies` 檢查 |
| P.46–50 保險金信託 | E 方向教育安排選項之一 |
| P.65 照護費用區間 | 只作為額外的壓力測試情境；主情境使用 `care_costs_tw.json` |
| P.66 終身壽險＋逐年贈與 | E 方向；贈與列為需要本人意思能力與會計師確認的動作，不計入金額 |

## 3. Set 結構（四層，不重複計算）

```
asset_allocation    holdings（唯一計算金額的地方）、moves、earmarks（goal_id、purpose、funded_by）
insurance_coverage  existing（STEP 3 格式）、new_proposals（stages：willingness / eligibility / underwritten / quote / in_force）
trust_structure     trusts：goal_id、purpose、settlor、beneficiary、amount_twd、funded_from、status、consent
estate_planning     actions，以及 metrics.estate（各自先身故的稅額與稅源）
```

信託狀態共有六種：

| 狀態 | 意義 |
|---|---|
| `proposal` | 客戶表示願意，待理專審核 |
| `pending_client_consent` | 客戶有意了解或意願未知，尚未同意 |
| `cannot_be_signed_by_settlor` | 委託人意思能力有疑義 |
| `requires_capacity_confirmation` | 委託人意思能力未知 |
| `requires_client_input` | 目標金額未定 |
| `requires_care_scenario` | 未選照護情境，無法量化 |

## 4. 演算法

1. **驗證與資料問題**：檢查成員、所有權人、目標類型與受益人、偏好值、外幣換算、到期月份與報價格式。`detect_data_issues` 列出所有待確認事項。
2. **逐月需求**（`assess_needs`）。規劃期間依目標決定（退休目標結束、教育結束、照護情境），張氏案例是 360 個月，也可以用 `plan_end_age` 覆寫。
   - `committed`：退休前未被非資產收入涵蓋的支出。已列為目標的支出（例如孫子教育費）不重複計入；有年限的支出（兒子留學 1 年）只計該期間。
   - `retirement`：每個退休目標各自從開始月份到結束月份計入。目標視為今日幣值並加上通膨，再扣除退休後持續的收入（租金不加通膨）。
   - `education`：每個教育目標都計入，不只取第一個。
   - `care`：STEP 3 v1.2 baseline 的逐月淨現金需求。照護階段的毛照護費可以用 `care_costs.estimate_monthly` 計算；照護階段的生活費設為 0；STEP 3 已扣的保險與公共給付不再重複計入。
   - 12 個月硬性流動性需求，取前 12 個月累積淨需求的最高點。
3. **生成**（`_generate`）：各方向依實際的成員、目標、所有權與偏好產生內容。
   - A：不買賣、不新增商品，只把既有低風險資產指定給 hard 目標。照護對象自己的資產不足時，使用配偶存款並標示需要配偶同意。
   - B：補足流動性，目標金額是 12 個月需求＋緊急預備金＋退休前 24 個月＋照護與教育專款。
   - C：照護準備金放入安養信託；每個教育目標放入他益信託；有出租不動產時加上不動產信託；為照護對象列出長照險待報價提案。
   - D：把加權模型風險降到 2.5；設定安養信託和大額交易指定聯絡人。
   - E：依遺產稅引擎估算稅額。有報價的保單才計入；否則由生存配偶預留稅源；單身客戶會說明無法預先指定稅源。另產生教育信託、資產保護信託（有此目標時），以及逐年贈與動作（有繼承人時）。
   - 客戶拒絕信託時：所有信託改成專款，並說明效果上的差異。
   - 意思能力有疑義者的資產不移動；意思能力未知者的指示一律標為待確認，並由硬性檢查擋下。
4. **評估**（`evaluate_set`）。
   - 逐月現金流蒙地卡羅 `simulate_cashflow`：沿用 planning 的 Mulberry32、種子、報酬、波動，以及每年補足 12 個月現金的邏輯。現金流已計入新保單保費；排除稅源與資產保護專款。
   - 確定性逐年試算 `deterministic_projection`。
   - 固定月額壓力測試 `planning.simulate_trust`。
   - 另外計算 12 個月可變現資產、目標保護比例、稅源覆蓋率、模型風險、已知與未知成本、換手金額。
5. **檢查**（`check_set`）：第 2 節的規則。
6. **重新規劃**：最多 3 次。
   - 流動性不足：增加低風險部位。
   - 不適合的申購：改用存款。
   - 保險不應計入：不計新保單。
   - Set A 不重新規劃，因為它不買賣。
7. **無解偵測**：包含 Set A 在內全部不可行時，回傳 `no_feasible_set`，並列出每個限制在哪些方案失敗。
8. **比較**：只在可行方案之間判斷支配；任一方成本不完整時不宣稱支配。`candidates` 列出可行且未被支配的方案；`direction_score` 只在該方向自己的權重下有意義。
9. **說明**：每個 Set 列出移轉、專款、信託狀態、相對 Set A 的取捨、成本不完整的項目，以及未通過的限制。

## 5. 張先生夫婦案例（講義 P.51–67）

資料檔：`data/case_zhang_handout.json`（資料基準日 115-10-31，即 2026-10-31）。

- 夫妻皆 60 歲，65 歲退休，規劃到 90 歲（30 年）。資產 5.5 億，保留擁有人、幣別與頁碼。
- 收入 5,000 萬依 P.60 合計表。利息 300 萬只出現在 P.60，且屬於資產報酬，不另計為收入。
- 孫子費用：P.52 為 150 萬，P.54／P.60 為 120 萬，偵測為矛盾，規劃時採 150 萬（保守）。支出明細加總 1,230 萬，與報表 1,200 萬不一致；採 120 萬時與報表一致。
- 講義未提供：KYC、保單明細、核保與報價、投保意願、資產到期日、不動產課稅價值、健康與意思能力。意思能力目前假設為清醒，並列為軟性提醒。
- 信託意願為 `interested`，所以信託都是「待客戶同意」。
- 照護情境都是**模擬假設**，不是講義資料：

| 情境 | 內容 |
|---|---|
| `sim_mr_dementia_at_70` | care_costs 資料庫：70–80 歲外籍看護每月 26,000 元；80–85 歲護理之家雙人房每月 43,000 元；85 歲後未定義 |
| `sim_mr_dementia_at_70_to_90` | v1.2 新增：同樣時程，護理之家持續至 90 歲，涵蓋整個規劃期間（Demo 建議使用） |
| `sim_mr_dementia_at_70_upper` | 同樣時程，照護費取講義 P.65 上限（每月 10 萬、12 萬），作為壓力測試 |
| `sim_mr_diagnosed_now` | 先生已確診初期失智，意思能力有疑義 |

`sim_mr_dementia_at_70` 的實際結果請見 README 第 3 節：五個方案都可行。由於成本都不完整，系統不宣稱任何方案支配另一方案。

## 5a. v1.2 變更（最後整合前修正）

1. **資產可動用月份**：`_releases` 把 `available_month > 1` 的部位從起始現金／基金移出，於到期月份才加入逐月模擬與確定性試算（`_Locked`）。`early_redemption.allowed = true` 且有 `cost_rate` 時，只在現金與基金不足支付當月時提前解約並扣成本。流動性改為逐月檢核（`liquidity_by_month`）。
2. **照護期間**：新增 `sim_mr_dementia_at_70_to_90`。情境短於規劃期間時標示 `incomplete_requires_confirmation`，預設以最後階段 gross 照護費延續（`undefined_care_policy`）。超過 STEP 3 300 個月上限的月份以 gross 計、不計給付。`care_cost_growth` 與 `care_growth_stress_rate` 只放大 gross 照護費。
3. **成本**：`_client_costs` 依 `client_cost_quotes`（只採 confirmed）產生 `client_costs` 逐月欄；基金／ETF 內扣費用不重複扣除；信託管理費無報價時 `requires_quote`。`bank_revenue_estimate` 另列，非客戶成本、非最佳化目標。

## 6. 限制

請見 README_product_sets.md 第 6 節。
