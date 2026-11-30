# WillBridge｜安心信託規劃

2026 臺大 × 華南金融科技黑客松參賽作品。

確診認知退化初期的長者，通常還有一段能自己簽約、做決定的時間。WillBridge 幫華南的理專在這段時間內，用 AI Agent 算出客戶需要的信託金額、配置、稅源與失能風險，並對應到華南現有產品：安養信託、好好安養信託（基金可直接轉入）、保險金信託、以租養老信託、大額交易指定聯絡人。

網站分兩個版本：

- **長輩與家人版**：大字、一次一題、只用按鈕與加減鍵，可以隨時回上一步，最後有確認頁，不需要帳號也不會動到錢。
- **Agent 建檔與文件**（行員工作台第一頁）：上傳或載入對帳單、基金與債券庫存、保單、稅單，Agent 讀文件建檔、交叉檢查、主動問理專缺的資訊，再試算方案、做開辦檢核，寫好四份文件草稿（客戶方案說明、信託指示書、開辦檢核表、律師與會計師轉介摘要），逐份核准後才能送出（示範，不會真的送出）。文字檔離線解析；圖片與 PDF 由 Amazon Bedrock 讀取（`api/extract.py`）。
- **行員工作台**：輸入任何客戶的資產與目標，Agent 逐步試算（照護資金現值 → 稅源 → 蒙地卡羅模擬 → 加碼重算 → 資金來源 → 失能壓力測試 → 銀行收益），產出華南產品組合。

> 全部使用虛構資料，不連接真實帳戶。費率等假設值可在畫面上調整；稅務與法律結果須由會計師、律師確認。不涉及虛擬資產。

## 設計原則

1. **金額全由程式計算**：Python 引擎（`willbridge/`）與瀏覽器版（`public/engine.js`）邏輯相同，`scripts/parity_check.py` 比對兩邊結果。
2. **不以年齡判斷失能**：啟動只看醫療或法律文件加多方確認；異常交易只觸發關懷確認。
3. **失能後不做新的節稅動作**：贈與、新申購基金、新投保都會被擋下；已確診者不建議新投保（帶病投保態樣）。
4. **所有執行項目都要真人審核**。

## 快速開始（不需要 AWS）

```bash
python -m willbridge.demo        # 跑完整情境：壓力測試 → 稅務自檢 → 遺產稅 → 觸發 → 動作檢查 → 行為訊號
python -m unittest -v            # 引擎與規劃工具測試
python scripts/parity_check.py   # Python 與瀏覽器版結果比對（需要 Node.js）
node scripts/agent_check.js      # 建檔 Agent：範例文件解析與文件草稿檢查
```

## 展示網站（Vercel）

```bash
python scripts/dev_server.py     # 本機預覽 http://localhost:8000
python scripts/build_snapshot.py # 改了引擎或 data/ 之後重產離線資料
```

部署：在 Vercel 匯入這個 GitHub repo，Framework 選 Other，其他保持預設，按 Deploy。之後每次 push 到 main 都會自動更新。

- `public/`：前端（首頁、長輩與家人版、行員工作台）
- `api/tool.py`：計算引擎 API；`api/agent.py`：Bedrock Agent API
- 規劃計算在瀏覽器內完成，網路不穩也能 Demo；只有 AI 自由提問需要連到 Bedrock
- 要開啟 AI 自由提問：在 Vercel 的 Environment Variables 設定 `BEDROCK_MODEL_ID`、`AWS_REGION`、`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`（臨時憑證另加 `AWS_SESSION_TOKEN`）

## 接上 Amazon Bedrock

```bash
pip install -r requirements.txt
export AWS_REGION=us-east-1
export BEDROCK_MODEL_ID=<競賽環境提供、支援工具呼叫的模型 ID>
python -m willbridge.agent "如果林先生明天中風昏迷，會發生什麼事？"
```

## 結構

| 檔案 | 用途 |
| --- | --- |
| `willbridge/rules_2026.py` | 2026 年遺贈稅參數與法條對照 |
| `willbridge/models.py` | 客戶、資產、保單、意願、觸發事件 |
| `willbridge/incapacity.py` | 「明天失能」壓力測試；模擬放入信託 |
| `willbridge/estate.py` | 遺產稅估算（含死亡前 2 年贈與）、稅源檢查 |
| `willbridge/tax_risk.py` | 保險實質課稅八大態樣、贈與提醒、失能後動作檢查 |
| `willbridge/trigger.py` | 觸發狀態機：PLANNED / CARE_CHECK / VERIFYING / ACTIVATED / SUSPENDED / DECEASED |
| `willbridge/behavior.py` | 本人基準的異常交易訊號 |
| `willbridge/execution.py` | 依狀態產出待審核的執行清單 |
| `willbridge/planning.py` | 照護資金現值、信託現金流蒙地卡羅、稅源規劃、華南產品對應與收益、目標導向規劃 |
| `willbridge/agent.py` | Bedrock Converse 工具定義與呼叫迴圈（含 `plan_trust`） |
| `public/engine.js` | 瀏覽器版計算引擎 |
| `public/agent.js` | 建檔與文件 Agent：範例文件、文件解析、缺漏提問、開辦檢核、四份文件草稿 |
| `api/extract.py` | 以 Amazon Bedrock 讀取圖片與 PDF，回傳與 `agent.js` 相同格式 |
| `data/` | 虛構客戶、規劃、觸發情境、交易紀錄 |

## 法規依據（提交前請再核對）

- 民法第 1101 條（第 1113 條準用於成年監護）：監護人不得以受監護人財產投資（公債等除外），處分不動產須經法院許可
- 民法第 1099 條、第 1099 條之 1：監護開始時須開具財產清冊
- 遺產及贈與稅法第 15 條：死亡前 2 年內贈與配偶、繼承人及其配偶，視為遺產
- 財政部 109 年死亡人壽保險金實質課稅八大態樣
- 財政部公告 115 年遺產稅、贈與稅免稅額與級距（與 114 年相同）
- 金融業運用人工智慧（AI）指引
