# WillBridge STEP 4：金融產品 Set 生成與比較 MVP（2026-12-02）

這是一個獨立模組，**不修改**原金融引擎（`planning.py`、`estate.py`、`tax_risk.py`、`models.py`）、Agent 架構（`agent.py`、`api/`）、前端、前三個醫療模組或 STEP 3。只用 Python 標準函式庫和既有模組。

| 檔案 | 用途 |
|---|---|
| `willbridge/product_sets.py` | 資料檢查、需求計算、Set A–E 生成、限制檢查、重新規劃、比較、說明、Agent 工具 |
| `data/product_set_rules.json` | 資產類別（模型假設）、講義參數、硬性與軟性限制、目標定義、人工審查清單、方向權重、來源 |
| `data/case_zhang_handout.json` | 講義張先生夫婦案例（P.51–67），含頁碼、矛盾數字與兩個標示為模擬假設的失智情境 |
| `tests/test_product_sets.py` | 34 項測試 |
| `docs/step4_product_sets_spec.md` | 開發規格：理專流程與介入點、規則分類、Set 結構、演算法、案例結果、限制 |

## 1. 重點

- **四層 Set**：資產配置、保險保障、信託架構、傳承稅源。金額只在資產配置的 holdings 計算；專款與信託都只指向 holdings，`conservation` 檢查確保總額不變、信託不另計資產。
- **五個方向由客戶資料產生**：A 對照（不購買新商品）、B 流動性、C 安養保障、D 資產保全、E 財富傳承。每個方向的金額、商品層與是否出現某種信託，都由資料決定。例如沒有出租不動產就不會有以租養老信託；KYC 未確認就只能用定存。
- **使用 STEP 3 逐月現金流**：照護準備金取 STEP 3 baseline 累積淨需求的最高點；前 12 個月需求進入硬性流動性限制；逐月序列整理成講義 P.16 的四個期限區間。
- **沿用原引擎**：
  - `planning.simulate_trust`：蒙地卡羅。
  - `planning.care_fund_requirement`：現值。
  - `planning.DEFAULT_ASSUMPTIONS`：報酬與費率假設。
  - `estate.estimate_estate_tax`／`liquidity_check`：遺產稅與稅源。
  - `tax_risk.check_action`／`lint_policies`：意思能力與實質課稅態樣。
- **不假設可投保**：新保單只有在核保確認且客戶有意願時才計入；保費一律 `requires_quote`。
- **不捏造**：具名商品只來自 `data/hn_products.json`；沒有華南利率、費率、報酬率。年費用只用原引擎的費率假設推估，並且標示清楚。
- **無解偵測**：B–E 全部不可行時回傳 `no_feasible_set` 和限制衝突摘要。
- **不以銀行收益為目標**：比較只看客戶端指標。

## 2. 使用方式

```python
from willbridge import product_sets as ps

case = ps.load_case("zhang_handout_2026")          # 或自行提供同格式的 dict
issues = ps.detect_data_issues(case)                # 先列出要向客戶確認的事項
r = ps.plan_product_sets(case, scenario_id="sim_mr_dementia_at_70",
                         params={"emergency_months": 3})   # 經驗法則可覆寫
r["outcome"]                    # feasible_sets_available | no_feasible_set
r["comparison"]["table"]        # Set A–E 指標、硬性失敗、軟性提醒、dominated_by
r["sets"][2]["trust_structure"] # C 的信託架構（指向 holdings）
r["sets"][2]["explanation"]     # 取捨說明
```

### 案例格式（摘要）

```json
{"case_id": "...", "as_of": "2026-10-31",
 "members": [{"id": "mr", "age": 60, "role": "client"}, {"id": "mrs", "age": 60, "role": "client_spouse"},
             {"id": "grandson", "age": 3, "role": "dependent"}, {"id": "daughter", "role": "heir"}],
 "assets": [{"id": "mrs_usd_bond", "owner": "mrs", "class": "bond", "currency": "USD",
             "amount_ccy": 2000000, "fx_to_twd": 30, "amount_twd": 60000000, "source": "P.53、P.59"}],
 "income_annual": [{"id": "mrs_rent", "owner": "mrs", "amount_twd": 2000000, "reliable": true,
                    "continues_after_retirement": true, "source": "P.53、P.60"}],
 "expenses_annual": [{"id": "grandson", "reported_values": [{"amount_twd": 1500000, "source": "P.52"},
                                                           {"amount_twd": 1200000, "source": "P.54、P.60"}]}],
 "reported_totals": {"assets_twd": 550000000, "income_twd": 50000000, "expenses_twd": 12000000},
 "goals": [{"id": "retirement", "type": "retirement_income", "annual_twd": 5000000, "start_age": 65,
            "years": 25, "flexibility": "hard"}],
 "risk_profile": {"tolerance": null, "kyc_verified": false},
 "preferences": {"keep_home": null, "insurance_willingness": "unknown", "trust_willingness": "interested"},
 "capacity": {"mr": {"status": "capable | questioned | incapacitated | unknown"}},
 "insurance_eligibility": {"mr": {"status": "unknown | confirmed | declined"}},
 "existing_policies": [],
 "simulation_overlays": [{"id": "sim_...", "not_in_handout": true, "member": "mr",
                          "capacity_now": "capable", "care_phases": ["STEP 3 phases"]}]}
```

`existing_policies` 和 `care_phases` 直接使用 STEP 3 的格式。

## 3. 範例結果（實際執行）

張先生夫婦案例，模擬情境 `sim_mr_dementia_at_70`（不是講義資料）：

| Set | 狀態 | 含照護成功率 | 目標保護 | 流動月數 | 稅源覆蓋 | 加權風險 | 換手金額 |
|---|---|---|---|---|---|---|---|
| A | 對照 | 1.0 | 0 | 126.8 | 0 | 3.0 | 0 |
| B | 可行 | 1.0 | 0 | 89.9 | 0 | 2.91 | 9,200,000 |
| C | 可行 | 1.0 | 1.0 | 89.9 | 0 | 2.91 | 9,200,000 |
| D | 可行 | 1.0 | 0.408 | 129.7 | 0 | 2.5 | 50,000,000 |
| E | 可行 | 0.992 | 0.592 | 38.1 | 1.0 | 2.6 | 40,384,500 |

C 的說明（節錄）：

```
mr_tw_stock 移轉 9,200,000 元至 time_deposit：為 ltc_trust 指定低風險資金來源
ltc_trust 指定 19,200,000 / 需求 19,200,000（安養信託）
grandson_education 指定 27,808,043 / 需求 27,808,043（孫子教育專款）
取捨：可用流動月數 由 126.8 變為 89.9（相對 Set A）
取捨：加權風險 由 3.0 變為 2.91（相對 Set A）
取捨：年費用估計 由 250000 變為 391024（相對 Set A）
提醒［willingness_unknown］：待確認：['投保意願']
```

資料問題（節錄）：

- 孫子學費及生活費：不同來源數字不一致，1,500,000（P.52）、1,200,000（P.54、P.60）。
- 明細加總 12,300,000 與報表合計 12,000,000 不一致；若採較低值則為 12,000,000，與報表一致。
- 未提供已確認的 KYC 風險承受度。
- 先生、太太的新投保資格都未經核保確認。

## 4. Agent 工具規格

`product_sets.TOOL_SPECS` 採用與 `agent.py` 相同的 Bedrock Converse `toolSpec` 格式；`product_sets.dispatch(name, args)` 回傳可 JSON 序列化的 dict，錯誤時回傳 `{"error": ...}`，不會拋出例外。

| 工具 | 輸入 | 輸出 |
|---|---|---|
| `product_sets_plan` | `case` 或 `case_id`、`scenario_id`、`directions`（A–E）、`params` | `data_issues`、`needs`（含 timeline）、`sets`、`comparison`、`outcome`、`no_solution_reason`、`human_review_required`、`warnings`、`sources` |
| `product_sets_data_issues` | `case` 或 `case_id` | `issues` |

要把工具接到 Agent，需要由負責 `agent.py` 的組員把 `TOOL_SPECS` 和 `dispatch` 加入工具清單。本模組沒有修改 `agent.py`。

## 5. 測試

```bash
python -m unittest -v
```

| 項目 | 結果 |
|---|---|
| STEP 4（`tests/test_product_sets.py`） | **34/34** |
| 全套 | **145/145**（原引擎 17、醫療情境 5、照護費用 8、長照給付 15、保險分析 66、產品 Set 34） |
| 其他檢查 | `parity_check`、`products_check`、`check_check`、`agent_check`、`willbridge.demo` 全部通過 |

測試涵蓋：
- 講義數字核對：資產 5.5 億、收入 5,000 萬。
- 孫子費用 P.52 與 P.54 矛盾、支出合計不符、缺漏項目。
- 擁有人與幣別保留；模擬情境標示。
- 五個 Set 和四層結構；A 不變。
- 資產守恆、信託不另計，以及守恆檢查能抓出重複計算。
- Set 隨客戶條件改變。
- 核保未確認不計入新保單，核保與意願都確認後才計入。
- KYC 未確認只能用存款，確認後可使用適合類別。
- 意思能力有疑義時凍結相關動作，並能偵測違規。
- `catalog_only` 檢查；不動用自用住宅。
- STEP 3 逐月序列與時間軸。
- 原引擎重用：現值、蒙地卡羅、遺產稅。
- 流動性重新規劃；無解偵測。
- 工具規格、`dispatch`、參數覆寫、輸入驗證、比較與說明、結果可重現。

## 6. 限制

請見 `docs/step4_product_sets_spec.md` 第 6 節。最重要的幾點：
- 這是規劃比較，不是商品推薦。
- 資產類別風險是模型假設，不是商品 RR 等級。
- 遺產稅以市價保守估算。
- 蒙地卡羅保守地假設支出從今天開始。
- 每個方向只產生一個候選方案。
- 所有結果都要由理專人工審核。
