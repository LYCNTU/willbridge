# Taiwan care cost database v1 (2026-12-01)

獨立新增模組，不覆蓋先前醫療模組或主程式。JSON 每筆有來源、價格類型、計價單位；來源 URL 在 sources。政府給付上限另列，不自動抵扣。資料以官方公開支付價、機構公開報價與勞動部調查為主，不是全國代表性實證平均。

## 使用方式
```python
from willbridge.care_costs import estimate_monthly
from willbridge.care_scenarios import care_budget
cost = estimate_monthly([{'id':'BB07','quantity':22}], confirmed_service_offset=0)
result = care_budget('moderate_dementia', living_monthly=30000,
    care_monthly=cost['gross_care_monthly'], years=10,
    confirmed_service_offset=cost['confirmed_service_offset'])
```
22天、生活費及期間皆是假設；BB07需經CMS第五級評估，並不代表中度失智必然為CMS第五級。若傳入 net_care_monthly 則不得再扣一次補助。住宿費含床位膳食照顧，應調整生活費避免重算；住宿補助依核定與支付時點分開模擬，不在本函式扣除。保證金為資金占用，非消耗性費用。外籍看護固定成本以2025調查薪資含加班約24000加就安費2000示意，其餘支出需另填。不得將同時間互斥服務相加。未有實際報價的耗材、私聘本國看護、復健及自費醫療等保留為額外輸入。

## Tests
`python -m unittest discover -v`

尚未接入 Bedrock、前端及最新遠端分支。國軍桃園總醫院 PDF 文字可讀但截圖驗證未成功，居家費率應在正式上線前核對最新版官方支付基準。醫療與財務建議須由專業人員審核。
