# WillBridge AI｜失能觸發的財富傳承代理

2026 臺大 × 華南金融科技黑客松參賽作品。

客戶在清醒時，把傳承與財產安排設定好。等到哪天人還在世、卻無法表達意思（失智、植物人、昏迷、腦傷、重大傷病），銀行就能依他當初的意志啟動計畫。

> 全部使用虛構資料，不連接任何真實帳戶。稅務與法律結果僅供討論，須由會計師、律師確認。

## 設計原則

1. **不以年齡判斷**：觸發只看醫療或法律文件，以及多方確認。
2. **行為訊號不會啟動計畫**：異常交易只會觸發「關懷確認」，而且只跟本人過去的習慣比較。
3. **失能後不做新的節稅動作**：贈與、新申購基金、新投保都會被 `check_action` 擋下。只有信託內的財產，由受託人依約運用。
4. **金額全由程式計算**：生成式 AI 只負責訪談、整理與解釋，每個結論都附上工具回傳的依據。
5. **所有執行項目都要真人審核**。

## 快速開始（不需要 AWS）

```bash
python -m willbridge.demo        # 跑完整情境：壓力測試 → 稅務自檢 → 遺產稅 → 觸發 → 動作檢查 → 行為訊號
python -m unittest -v            # 11 個測試
```

## 展示網站（Vercel）

```bash
python scripts/dev_server.py     # 本機預覽 http://localhost:8000
python scripts/build_snapshot.py # 改了引擎或 data/ 之後重產離線資料
```

部署：在 Vercel 匯入這個 GitHub repo，Framework 選 Other，其他保持預設，按 Deploy。之後每次 push 到 main 都會自動更新。

- `public/`：前端（三個畫面：如果明天失能、啟動流程、理專工作台）
- `api/tool.py`：計算引擎 API；`api/agent.py`：Bedrock Agent API
- 網站右上角會顯示模式：API 不通時自動改用 `public/snapshot.js` 的離線資料，現場網路不穩也能 Demo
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
| `willbridge/agent.py` | Bedrock Converse 工具定義與呼叫迴圈 |
| `data/` | 虛構客戶、規劃、觸發情境、交易紀錄 |

## 法規依據（提交前請再核對）

- 民法第 1101 條（第 1113 條準用於成年監護）：監護人不得以受監護人財產投資（公債等除外），處分不動產須經法院許可
- 民法第 1099 條、第 1099 條之 1：監護開始時須開具財產清冊
- 遺產及贈與稅法第 15 條：死亡前 2 年內贈與配偶、繼承人及其配偶，視為遺產
- 財政部 109 年死亡人壽保險金實質課稅八大態樣
- 財政部公告 115 年遺產稅、贈與稅免稅額與級距（與 114 年相同）
- 金融業運用人工智慧（AI）指引
