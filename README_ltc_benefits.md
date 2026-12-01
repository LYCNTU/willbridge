# WillBridge 長照給付 v1（2026-12-01）
新增四個檔案，不覆蓋原醫療情境或 care_costs。Python 標準函式庫即可。政策來源及規則見 data/ltc_benefits_tw.json（法規第2、7–15、22條及附表二、五；衛福部1966）。

## Agent 工具介接
`load_benefits()`：政策、申請資格、身分、公共資源與來源。由理專／個案確認核定資料，不以CDR或資產推定CMS／身分。
`estimate_service(category, gross, *, cms, identity, approved, approved_remaining, eligible_tariff, community, restricted_care, region, assistive_group, category_conditions_confirmed)`：單一類別、單一給付週期試算。金額為整數台幣；缺確認資料時不扣補助。eligible_tariff 為已確認符合服務組合、價格、單項上限的毛額（非自付額）；approved_remaining 為該期實際核定未用額度；category_conditions_confirmed 表示已核對該類資格、重複補助、使用期限、服務計畫等，非AI自行設true。聘外看等限制者，eligible_tariff 須排除居家照顧組合。特例人工處理。

```python
from willbridge.ltc_benefits import estimate_service
r = estimate_service('care',30000,cms=5,identity=3,approved=True,
    approved_remaining=24100,eligible_tariff=25000,community=True,
    restricted_care=False,category_conditions_confirmed=True)
# offset 20244, net 9756; hypothetical documented inputs
```

`residential_month(2026,12,16,60000,approved_monthly=15000,standard_conditions_confirmed=True)`：標準住宿式方案試算，毛現金需求60000、經濟淨成本45000，補助實際撥付另列；核對合格機構、身分、CMS>=4或中度以上身障證明、核定金額與入住天數。過渡、舊住民及身障併用方案不自動計算。

## 與前版串接
先從 care_costs.estimate_monthly 取得未扣補助的毛額，依已確認服務項目拆成各類別；不可將整個照護籃子當可給付額。每類只算一次，不互相流用。僅將已確認實際每月減免交給 care_scenarios.care_budget 的 confirmed_service_offset；或傳淨照護費且 offset=0，二選一。輔具及喘息依各自給付週期另建現金流，不當月固定補助；住宿補助在實際收款時入帳，不減少當期所需現金。未確認或非全期間持續的給付，應以無給付或分期情境測試。

## 限制
非官方資格核定器：本版提供資格規則查詢、已核定資料閘門、給付試算。未逐項實作附表四服務碼、地區自動判斷、六個月結轉、未滿月比例、逐筆四捨五入（法定無條件捨去）、跨年度政策、住宿特殊軌及地方加碼；以單一週期保守試算，需人工確認。公費資源未承諾免費或可用。尚未串接Bedrock、LangGraph、n8n或前端。
