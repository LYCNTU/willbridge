# WillBridge 醫療情境模組（獨立增量）
基準 ZIP commit: 8251f6d42d7fd62058f3524601ae2818a2c7a0d9。
僅新增三個檔案，未改動既有程式，不需 AWS 或額外套件。合併前請確認組員尚未建立同名檔案。

## 使用方式
將 data/、willbridge/、tests/ 內的新增檔案放入 repo 的相應目錄；不要覆蓋原本目錄。執行 `python -m unittest -v`。

```python
from willbridge.care_scenarios import care_budget
from willbridge.planning import plan
from willbridge.agent import load_client
r = care_budget('moderate_dementia', living_monthly=30000, care_monthly=40000,
                years=10, confirmed_service_offset=5000, confirmed_monthly_insurance=10000)
# 上述金額均為虛構示例；抵減須確定持續整段期間且未重複扣除。
result = plan(load_client(), goals=r['planning_goals'])
```

這是獨立 Python 模組，尚未接上 Bedrock tool specs、前端或 JS 引擎。建議組員新增 `get_care_scenario` 與 `calculate_care_budget` 兩個 tool，缺資料時追問，確認後才將 planning_goals 帶入 plan_trust；一次性支出須另行預留，不可宣稱已被引擎納入。保險或補助若有等待期、給付上限、期限或不確定性，應另跑無給付情境，完整分期模型留待下一版。金額沒有預設臨床估計，來源僅支持服務情境，不支持特定個人費用或給付。

## 原版 QA 發現（未修改）
1. `willbridge/agent.py` 的 `dispatch` 固定呼叫 `load_client()`，只讀取 `demo_client.json`（林董）。`api/agent.py` POST 僅接收 message；`public/index.html` 也僅傳送 message。因此自由提問 Agent 不會自動使用畫面上的陳董或自訂客戶。應傳遞已驗證的案例 ID／客戶 context，所有工具共用該 context；不可讓模型任意指定健康或法律狀態。
2. `Client.from_json(Path('data/demo_client_chen.json'))` 實測報 `TypeError: Wishes.__init__() missing 1 required positional argument: 'trust_supervisor'`。應補 null 或建立明確可選預設，新增兩案例讀取測試。
3. `planning.py` 的 `simulate_trust` 目前以固定每月支出、固定通膨及隨機基金報酬模擬，未納入照護階段變化、保險給付時程、投資／信託費用對資產的扣減。`plan` 以固定 500 萬加碼尋找達標本金，不是完整跨產品最佳化。建議簡報準確表述。
4. `planning.py` 的 `available - reserve` 若為負值，可能產生負數本金；建議驗證參數、將可用照護本金限制為非負、稅源不足時顯示不可行，並同步修正 JS。
5. 現有測試驗證程式行為，不代表金融／法律正確性。未測 Bedrock 線上、UI 及錄音錄影。

## 測試
原版 Python 17 tests 通過，parity_check、products_check、check_check、agent_check 均通過。加入本模組後 Python 22 tests 通過（新增 5 個）。
