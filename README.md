# WillBridge｜安心信託規劃

2026 臺大 × 華南金融科技黑客松參賽作品。

WillBridge 是給華南財富管理與信託顧問的 AI 傳承工作台，服務對象是企業主與高資產家庭。把每位客戶放在三個階段看：**健康時**（主場景，可做完整的基金與保險配置）、**健康變化時**、**失能後**。顧問用 AI Agent 算出客戶需要的信託金額、配置、稅源與失能風險，再把結果對應到華南現有產品——**以基金與保險為主**（基金：華南永昌投信；保險：凱基人壽、台灣人壽、華南產險），並延伸到安養信託、保險金信託、家族辦公室等。

高資產客戶定義（對齊華南 KYC 口徑）：往來金融機構投資資產 ≥ 3,000 萬為財富管理高資產客戶；可投資資產淨值＋保險商品價值 ≥ 1 億為私人銀行客戶。

## 合併版本狀態（2026 競賽 Demo）

統一入口是 `public/index.html`（WillBridge）。首頁有四個入口：照護準備度檢查、長輩與家人版、華南顧問工作台，以及「AI 健康與財富規劃」（開啟組員 V3 的 `huanan.html`，該頁頂端有返回 WillBridge 顧問工作台的連結）。`hncb.html` 保留為備份頁。

兩套流程**各自使用自己的示範客戶與計算引擎**：
- WillBridge 顧問工作台：林董、陳董（快速模式，`planning.plan`）與張姓家戶（詳細模式，照護資金只來自 `care_pipeline`），以及 A～E 金融配置（`product_sets`）。
- V3 `huanan.html`：DEMO-A/B/C，瀏覽器端 `health.js`／`runtime.js` 的 28 個工具與 85 項商品資料庫。
- 兩邊資料**不會自動互相帶入**，數字也不互相對應；尚未統一計算引擎。

| 狀態 | 功能 |
|---|---|
| 已完成、有自動測試 | 快速／詳細模式工具層（客戶識別、資料隔離、金額追溯 [R#]、工具白名單）；`/api/tool`；`/api/agent` 的驗證、離線與錯誤處理；第四批七步驟流程、家戶詳細規劃、健康階段卡、申購試算；文件辨識未知欄位為 `null`＋`unknown_fields`；V3 工具、商品資料庫、報告數字來源檢查（`v3_check.html`、`health_check.html`）；`bedrock.py` Mock 模式、限流、錯誤對應 |
| 模擬 | Bedrock Mock 模式（不是真實 AI，API 回 503 並標示 `mode: mock`，前端改用離線／規則式）；健保健康存摺（自訂模擬格式）；轉介送出 |
| 尚未實測 | 真實 Bedrock 呼叫（`/api/agent`、`/api/plan`、`/api/extract`；請在 Vercel Preview 受控測試）；錄音與錄影；設定 `WILLBRIDGE_API_TOKEN` 時 V3 前端尚未帶權杖標頭 |
| 規劃中（P1／P2） | 兩套引擎與示範客戶統一；85 項商品接入 `product_sets`；V3 健康風險接入 `care_pipeline`；跨執行個體的 AI 呼叫配額 |

AI 狀態統一欄位（`/api/agent`、`/api/plan`、`/api/extract`）：`real`（真實 Bedrock）、`mock`（Mock，不呼叫模型）、`offline`（未設定 `BEDROCK_MODEL_ID`）。只有 `real` 會呼叫模型；`mock`／`offline` 一律回 503，不會把模擬文字當作 AI 回答。錯誤回應只含錯誤類型與固定說明，不含原始例外、ARN 或憑證；模型 ID 若是 ARN 只顯示最後的資源名稱。

真實 AI 只用於受控展示：只在展示期間於 Vercel 設定 AWS 臨時憑證；公開網址建議設定 `WILLBRIDGE_API_TOKEN`；每個執行個體最多 `WILLBRIDGE_MAX_AI_CALLS` 次（預設 300，設 0 即停用），並保留 `bedrock.py` 每秒 1 次的限流。這些是最低限度的保護，不是正式的身分驗證或配額系統。

組員 V3 的 `estimate_long_term_care`（模型傳 `confirmed=true` 即扣除長照給付）**未接入**，長照給付只在 `care_pipeline` 依已核定資料扣除一次；參考試算請用工具層的 `ltc_benefit_estimate`（不計入照護資金）。

兩個示範客戶：**陳董**（健康企業主，第一階段，存款多、有稅源缺口，用來展示新申購基金＋美元利變壽險）、**林董**（已確診失智初期，第三階段，以既有資產保全為主、不新投保）。

網站分兩個版本：

- **長輩與家人版**：大字、一次一題、只用按鈕與加減鍵，可以隨時回上一步，最後有確認頁，不需要帳號也不會動到錢。
- **需求媒合與轉介**（顧問工作台）：依客戶資料辨識需求（失能凍結、照護資金、遺產稅源、保單風險、企業接班、公司授信、法律安排），每項寫出依據，媒合到華南服務資料庫（14 項，有公開來源者附連結；費率未公開者標「待華南確認」），再依主責單位整理轉介待辦；建立轉介前需勾選客戶同意。同頁有「人生事件壓力測試」：明天失能、照護多 5 年、市場變差、身故繳遺產稅、創辦人失能公司週轉，全部沿用引擎試算。
- **基金與保險配置**（需求媒合頁，Agent 執行紀錄也有一步）：把這位客戶的錢具體配到華南的基金（收益型／成長型，含華南永昌基金與 ETF）與保險（既有保單接保險金信託；健康且有稅源缺口時，用美元利變壽險補足——凱基美利華或台灣人壽美紅齊旺；健康時評估華南產險醫療意外保障）。已確診或健康狀況不明者不建議新投保，只把既有保單接上保險金信託。
- **這位客戶對華南的貢獻**（需求媒合頁）：把同一套費率假設套在這位客戶的實際數字上，算出首年新增收益、其中基金＋保險佔多少、每年可續收、既有資產保全。
- **導入效益**：依華南產品拆開試算，基金與保險排在最前面（新申購基金、美元利變壽險、既有基金轉入保全、保險金信託、安養信託、家族辦公室、企金），分成新增收入與既有收入保全，顯示基金＋保險佔新增的比例，另算新增產品往來件數、接觸的第二代客戶與省下的工時，並有保守／基本／樂觀三種情境；全部是可調整的假設（唯一來自華南的數字是 3,700 位高資產客戶）。
- **醫院衛教合作入口**（首頁連結或 `?src=hospital`）：記憶門診的病人與家屬掃 QR Code 進入照護準備度檢查，醫院不會收到也不會提供資料；客戶自己決定是否請銀行聯絡，並依資產範圍分流到私人銀行顧問或財富管理與信託顧問。
- **照護準備度檢查**（首頁第一個入口，`#check`）：公開、免帳號的自我檢查，本人或家人都能填。9 題（年齡、5 題記憶與處理事情的變化、3 題可改善的風險因子），本人可選擇授權分享健保健康存摺的就醫與用藥紀錄（目前為模擬，用虛構資料）。結果分三級：現在就開始安排／今年內開始規劃／目前不急，**不是失智機率，也不是醫療診斷**。結果頁可以接著試算，或留下聯絡方式請華南理專聯絡（示範，不會送出）。客戶同意的話，健保的「是／否」結果可以帶到工作台「醫師診斷證明」那一格，不用再跑醫院開證明；但健保紀錄無法證明簽約時的意思能力，所以會標成「有疑問」提醒理專。
- **Agent 建檔與文件**（行員工作台第一頁）：依「應備文件清單」一次上傳一份，每份都寫明為什麼要、去哪裡拿、可以傳什麼格式。上傳後 Agent 立刻核對文件種類、關鍵欄位，並和前面的文件交叉比對（姓名、家屬、不動產價值、遺囑與信託的簽訂日是否早於診斷日、遺囑形式與特留分）。放錯格會提示並可一鍵改放。核對完 Agent 從文件帶入配偶、子女、健康狀態、監護人、監察人、聯絡人與每月花費，只問文件裡沒有的；再試算方案、做開辦檢核，寫好四份文件草稿（客戶方案說明、信託指示書、開辦檢核表、律師與會計師轉介摘要），逐份核准後才能送出（示範，不會真的送出）。文字檔離線解析；照片、PDF、錄音與錄影由 Amazon Bedrock 讀取（`api/extract.py`）。

### 應備文件清單（13 項）

依一般信託開辦（KYC、財力證明）、遺產稅申報與失能前規劃實務整理。網路上查不到華南公開的安養信託應備文件清單，**正式上線前需與華南信託部確認**。

| 類別 | 文件 | 必要性 | Agent 核對什麼 |
|---|---|---|---|
| 身分與家屬 | 身分證與第二證件 | 必備 | 姓名、年齡、是否有雙證件；以此姓名核對其他文件 |
| | 戶籍謄本 | 必備 | 配偶與子女人數、申請日是否在 3 個月內；核對保單受益人、遺囑繼承人、聯絡人是否為家屬 |
| 財產 | 國稅局財產歸屬資料清單 | 建議 | 找出未上市公司股權等文件沒提到的財產；不動產價值與稅單比對 |
| | 存款對帳單 | 必備 | 帳戶加總與合計 |
| | 基金庫存、海外債券庫存 | 有就上傳 | 單位數 × 淨值、面額 × 價格、匯率 |
| | 保單明細 | 有就上傳 | 繳費方式、生效日、受益人，供實質課稅態樣檢查 |
| | 房屋稅與地價稅單 | 有就上傳 | 課稅價值 |
| 已經做過的安排 | 既有信託契約 | 有就上傳 | 受託人、自益或他益、是否為華南預開型（可直接交付財產） |
| | 遺囑 | 有就上傳 | 形式要件（民法 1190–1196）、特留分（1223）、訂立日是否早於診斷日 |
| 健康與意願 | 醫師診斷證明 | 視情況（需客戶同意） | 診斷日是否在 6 個月內、醫囑是否寫到意思能力 |
| | 意願錄音或錄影 | 選填 | 聽寫後整理每月花費、監護人、聯絡人、是否保留自住房屋；在場者是否有利害關係人。**不是遺囑** |
| | 信託監察人與指定聯絡人資料 | 必備 | 是否同意擔任、聯絡人至少兩位、監察人不是家屬 |

### 健保資料的使用界線（依「健康存摺 SDK 使用管理要點」）

- 只能由**具行為能力的本人**在健保快易通 App 授權；家人代填時會跳過健保這一步，失能後也不能用它啟動信託。
- 資料只能用於申請時的目的（這裡是照護準備度檢查），未經書面同意不得作為核保、理賠參考，也不能交給保險端。
- 只讀診斷名稱、用藥與日期，轉成 7 個是／否後就丟掉原始明細；銀行只留等級與是／否。
- 這是開放給民眾自願使用的檢查，**不能拿健保資料主動篩選名單去開發客戶**。
- 正式介接需由銀行或合作醫療機構向健保署申請（兩階段審查、資安檢測），黑客松版本未介接。

### 錄音與錄影

- 錄音（mp3、m4a、wav、webm）以 Converse API 的 audio 區塊送出；錄影（mp4、mov、webm）同時送 video 與 audio 區塊。
- 需設定 `BEDROCK_MEDIA_MODEL_ID` 為支援聲音輸入的模型（例如 Amazon Nova 2 Omni）。Nova 第一代可以看影片畫面，但不處理影片裡的聲音。
- 頁面上也可以直接錄音（瀏覽器 MediaRecorder，最長 3 分鐘）。
- Vercel 請求上限約 4.5 MB，所以單檔限 4 MB；正式版應改為瀏覽器直傳 S3，再以 `s3Location` 交給 Bedrock。
- 錄音與錄影路徑**尚未在 Bedrock 上實測**；離線時可用範例逐字稿走完整流程。
- **行員工作台**：輸入任何客戶的資產與目標，Agent 逐步試算（照護資金現值 → 稅源 → 蒙地卡羅模擬 → 加碼重算 → 資金來源 → 失能壓力測試 → 銀行收益），產出華南產品組合。

> 全部使用虛構資料，不連接真實帳戶。費率等假設值可在畫面上調整；稅務與法律結果須由會計師、律師確認。不涉及虛擬資產。

## V2：健康驅動的 AI 財富規劃（華南版 `huanan.html`）

入口：首頁「樂養老・AI 健康與財富規劃」→ `huanan.html#plan/input`。

**資料流**：健保健康存摺（模擬）＋健檢報告＋ICOPE → `HealthProfile` → 8 個健康風險領域 → Agent 自主挑選人生情境（A 健康退休／B 慢性病／C 重大疾病／D 長期照護／E 認知退化／F 長壽）→ 醫療與長照費用（逐年）→ 終身現金流 → 蒙地卡羅 → 資產配置／流動性／保險缺口／安養信託／遺產 → 驗證，不達標就重新規劃 → 15 章報告。

- 引擎：`public/health.js`（瀏覽器與 Node 共用）。照護費用不需理專先填，由情境推導；長照 2.0 給付與未確認保單只列為條件情境。
- Agent：`runAgent()` 依中間結果選工具（例：有失能情境才呼叫 `planTrust`；配置後仍不達標才評估安養房貸；全部用上仍不達標就計算需要的生活費調整並停止）。執行紀錄來自真實的工具呼叫。雲端 Bedrock 為 Mock 時，規劃器是規則式；所有數字都由程式計算。
- 重用既有引擎：安養信託與遺產稅沿用 `engine.js` 的 `plan()`／`estimateEstateTax()`，長照給付沿用 `care.js`，基金沿用 `products.js`。
- 示範客戶：`public/demo_clients.js`＋`public/samples/`。三位財務完全相同、只有健康不同。健康存摺 JSON／XML 為本專案自訂的**模擬格式**，未介接健保署。
- 驗收測試：`python -m http.server 8765` 後開 `http://localhost:8765/scripts/health_check.html`（24 項，含 AC01–AC20 的主要條件）。
- 限制：健康風險是規劃優先度，不是疾病機率；未實作國健署慢性病風險模型（未取得公式）；費用多為示範假設；PDF 只支援文字型（以 pdf.js 讀取），掃描檔需 OCR 尚未啟用；文件自動化尚未開通。

## V3：真正的 AI Agent（Bedrock Tool Use）＋ 華南商品資料庫

**架構**：瀏覽器保存統一的 Agent Run State（`runId`、`status` pending/running/needs_input/partial/completed/failed、完整工具紀錄、AI 決策文字、驗證歷程），七個頁面共用。每一步由瀏覽器把對話送到 `api/plan.py`；後端**只在伺服器端**載入 `prompts/` 的 System Prompt 與 `prompts/tools.json`（前端無法覆寫），呼叫一次 Bedrock Converse 後回傳模型訊息。模型回傳的 `toolUse` 由瀏覽器端 `public/runtime.js` **實際執行**（健康／財務引擎＋商品資料庫），以 `toolResult` 回傳，直到模型呼叫 `generateReport`（上限 24 回合；每次請求只呼叫一次模型，不會超過 Vercel 60 秒限制；中斷後可「繼續 AI 執行」）。

- **System Prompt**：`prompts/base.md`（全域規則）＋ `orchestrator.md` ＋ 10 個專業模組（健康文件、健康風險、人生情境、財務規劃、投資、保險、信託傳承、商品媒合、驗證、報告）。修改檔案並重新部署即可；`promptVersion`（所有 prompt＋工具定義的 SHA-256 前 12 碼）會記錄在每次執行與報告中，變更紀錄見 `prompts/CHANGELOG.md`。
- **工具（28 個）**：parseHealthPDF、importHealthBank、buildHealthProfile、assessHealthRisks、requestMissingInfo、generateLifeScenarios、estimateMedicalCosts、estimateCareCosts、calculateCashflow、evaluateLiquidity、runMonteCarlo、optimizeAssetAllocation、calculateWithdrawalPlan、analyzeInsuranceGap、searchFundProducts、searchInsuranceProducts、searchTrustProducts、getProductDetails、compareProducts、validateProductSuitability、calculateProductCosts、selectProducts、evaluateHomeEquity、planTrust、estimateEstate、solveSpendingAdjustment、validatePlan、generateReport。前置步驟不足、參數錯誤、商品不符資格時，工具回傳 `status: error`，由模型自行修正。
- **人生情境 A–H**：新增 G 家庭照護人力不足、H 多重風險同時發生（照護費用逐年取較高者、一次性費用相加，避免重複計算）。
- **驗證（validatePlan）**：達標機率、傳承目標、緊急準備金、KYC 上限、以最吃緊情境驗證、配置已套用、照護信託安排、商品資格、各桶金額上限、商品＋信託不超過金融資產、保險／信託／投資不重複計算、外幣集中度（≤30%）、KYC 不因健康改變。未通過時回傳修正建議，模型重新規劃（每次驗證都留快照，可比較原方案與調整後方案）。
- **報告數字來源檢查**：`generateReport` 會比對顧問摘要中的每個數字是否來自工具輸出或客戶輸入；第一次有捏造數字會被退回要求修正。
- **備援**：Bedrock 未上線或呼叫失敗時，自動改用規則式 Orchestrator 跑**同一組工具**，畫面、執行紀錄、報告都標示「規則式備援，非 AI」。輸入頁另有「離線規則式」按鈕。
- **安全**：AWS 金鑰只放在 Vercel 環境變數；送到 Bedrock 的只有去識別化的示範資料（不含姓名、身分證）；上傳檔案只接受 PDF／TXT／CSV（≤5 MB）與 JSON／XML（≤2 MB）；後端驗證訊息格式、工具白名單、請求大小，並禁止在訊息中覆寫 system。

### 商品資料庫（85 項：基金 53、保險 17、信託 15）
- 位置：`public/data/hncb-catalog.json`（由 `data/products/WillBridge_HNCB_金融商品資料庫.xlsx` 匯出，資料日期 2026-12-04）。
- 標準化：`public/catalog.js` 保留原始中文欄位（`raw`），另產生標準欄位：`productId`（基金 `F-代號`、保險 `I-…`、信託 `T-…`）、`riskLevel`（RR 數字）、`currency`、`buckets`（由「Agent用途（設計標籤）」對應 cash/income/growth）、`needs`（保險類型與信託類別對應）、`fees`（小數；>1 視為百分數換算並記錄）、`sourceURL`、`sourceDate`、`missingInformation`。未知值一律為 `null`，不當作 0，也不當作符合。
- 兩階段媒合：硬性條件（KYC→最高 RR、用途標籤、短期資金不得外幣、保險類型／保障年齡、信託家庭條件）→ Demo 計分（`RULES.scoring`，不是銀行正式適合度制度）。狀態：`eligible_candidate`／`pending_verification`／`ineligible`／`unavailable`。資料庫中沒有任何商品已確認現行銷售，所以全部最多是 `pending_verification`，且都標示需人工確認。資料庫沒有長照保險，搜尋會明說「目前資料庫無符合條件的商品」。
- 更新：取得新 JSON 後執行 `python scripts/validate_catalog.py --from-json 新檔.json`（驗證通過才覆蓋）；對照規則（KYC→RR、用途標籤、信託需求、計分權重）在 `public/catalog.js` 的 `RULES`。

### 示範健檢 PDF 與測試
- `public/samples/health_report_{A,B,C}.pdf`：三頁、文字型、虛構資料（`python scripts/make_demo_pdfs.py` 以 Edge 產生），頁面以 pdf.js 實際解析；解析器會還原 PDF 字型常見的康熙部首碼位（例如「⾝⾼」→「身高」）與中文字間空白。
- 測試（`python -m http.server 8765` 後開）：`/scripts/v3_check.html`（28 項：商品匯入與正規化、硬性條件、工具前置檢查、三組示範、E2E 健康數值改變→下游全部改變、E2E 方案失敗→修正→再驗證、報告數字來源、AI 迴圈協定、無可行方案）。線上 Bedrock 實測紀錄與 AC 驗收狀態見 `docs/V3_DELIVERY.md`與 `/scripts/health_check.html`（V2 24 項）。真正的 Bedrock 執行需在 Vercel 上測試。

## V6：多模態智慧建檔、臺灣總經與「與 AI 討論並調整方案」

- **健康資料**：拍照（手機相機）、相簿／電腦多張、PDF、健康存摺。照片與掃描型 PDF 由 `api/assist.py`（Bedrock 視覺辨識）讀取，文字型 PDF 與健康存摺由程式解析。數值自動填入表單並標示來源頁碼，客戶需逐項確認。單位不明、看不清楚的數值不填入、不進入分析。
- **缺漏與補充**：Missing Information Engine 列出必要與非必要缺漏；可用一句話補充資料（`task: intake`）。
- **臺灣總經與通膨**：`public/data/macro/` 的指標標示已核對／未驗證／待匯入。生活、醫療、長照分開通膨；蒙地卡羅含隨機通膨、商品年費與匯率；AI 自選壓力測試；報告區分名目與實質。
- **調整方案**：報告頁輸入需求 → `updateCustomerGoals` → 只重跑受影響工具 → `compareFinancialPlans`，保留每個版本。
- **測試**：`/scripts/v6_check.html`（35 項）、`tests/test_assist.py`；測試文件 `public/samples/v6/`（`python scripts/make_v6_samples.py` 產生）。線上實測與限制見 `docs/V6_DELIVERY.md`。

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
node scripts/products_check.js   # 服務資料庫、需求媒合、壓力測試、效益試算
node scripts/check_check.js      # 照護準備度檢查：判讀等級、健保資料最小化
node scripts/agent_check.js      # 建檔 Agent：13 份範例逐份核對、交叉檢查、帶入資訊與文件草稿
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
- 要開啟 AI 自由提問：在 Vercel 的 Environment Variables 設定 `BEDROCK_MODEL_ID`、`AWS_REGION`、`AWS_ACCESS_KEY_ID`、`AWS_SECRET_ACCESS_KEY`（臨時憑證另加 `AWS_SESSION_TOKEN`）；要讀錄音與錄影再加 `BEDROCK_MEDIA_MODEL_ID`

## 接上 Amazon Bedrock

所有 Bedrock 呼叫都走共用模組 `willbridge/bedrock.py`，它負責 **Mock／真實雙模式、限流（預設每秒 1 次）、逾時、重試、臨時憑證過期處理，以及只取純文字（丟掉 `reasoningContent`／`signature`）**。`willbridge/agent.py`（Agent 問答）與 `api/extract.py`（文件／媒體擷取）都透過它呼叫。

### 模式
- **Mock 模式**：雲端（Vercel）或本機沒有 AWS 憑證時自動啟用，不需要 boto3。`willbridge.bedrock.converse` 回傳模擬輸出；三個 API 在 Mock／離線時回 503（`mode: mock` 或 `offline`），前端改用離線或規則式流程，並標示不是 AI。
- **真實模式**：本機設好 AWS 憑證且有 `BEDROCK_MODEL_ID` 時啟用，真的呼叫 Bedrock。
- 可用 `WILLBRIDGE_BEDROCK_MODE=mock|real` 明確指定。
- 測試可用 `willbridge.agent.run(..., bedrock=FakeBedrock)` 注入假的 client，不經過 `bedrock.py`。

### 本機啟動與測試（真實 Bedrock）
憑證一律用 Boto3 預設機制提供，**不要寫進程式或推上 GitHub**。先複製 `.env.example` 參考變數名。

```bash
# 1) 安裝依賴
pip install -r requirements.txt

# 2) 設定區域、模型（本機實測用的設定）
export AWS_REGION=us-west-2
export BEDROCK_MODEL_ID=us.anthropic.claude-sonnet-5-5

# 3) 提供 AWS 臨時憑證（IAM）—— PowerShell 用 $env:；bash 用 export
export AWS_ACCESS_KEY_ID=...
export AWS_SECRET_ACCESS_KEY=...
export AWS_SESSION_TOKEN=...

# 4) 直接跑 Agent（會真的呼叫 Bedrock）
export WILLBRIDGE_BEDROCK_MODE=real
python -m willbridge.agent --client C-0001 "如果林先生明天中風昏迷，會發生什麼事？"
python -m willbridge.agent --client zhang_handout_2026 --member mr --scenario sim_mr_dementia_at_70 "照護資金缺口多少？"
```

Windows PowerShell 範例：`$env:AWS_REGION="us-west-2"`、`$env:BEDROCK_MODEL_ID="us.anthropic.claude-sonnet-5-5"`，憑證同理用 `$env:` 設定。

### 單元測試（不需要 AWS）
```bash
python -m unittest discover -s tests -t . -p "test_[!b]*.py"   # 不需要 pytest（排除 test_bedrock.py）
python -m pip install pytest                                    # test_bedrock.py 使用 pytest
python -m pytest tests/ -q                                      # 全部（含 bedrock 模組的 Mock 測試）
```

> 速率限制：單一行程嚴格 ≤ 1 req/s；同一台機器多行程可設 `BEDROCK_RATE_LOCK=<檔案路徑>` 共用節流。**跨機器**無法僅靠客戶端達成全組限流，實務上請約定同一時間只由一人跑真實呼叫。憑證過期會回傳清楚訊息，重新 `aws sso login` 或更新 `AWS_SESSION_TOKEN` 即可。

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
| `willbridge/bedrock.py` | 共用的 Bedrock Converse 呼叫模組：Mock／真實雙模式、限流、逾時、重試、憑證過期處理、純文字擷取 |
| `willbridge/agent.py` | Bedrock Converse 工具定義與呼叫迴圈（含 `plan_trust`、`search_hua_nan_products`：介紹產品前先查華南現有產品，只能用查到的名稱，優先基金與保險） |
| `public/engine.js` | 瀏覽器版計算引擎 |
| `public/agent.js` | 建檔與文件 Agent：應備文件清單、13 種文件解析、逐份與跨文件核對、從文件帶入資訊、缺漏提問、開辦檢核、四份文件草稿 |
| `public/products.js` | 華南服務資料庫（27 項，附來源）、需求媒合、高資產分級、基金與保險配置、客戶貢獻、人生事件壓力測試、導入效益試算 |
| `data/hn_products.json` | 由 `products.js` 匯出的華南產品清單，給 Python Agent 的 `search_hua_nan_products` 工具使用 |
| `public/check.js` | 照護準備度檢查：題目、健保紀錄（模擬）轉成是／否、三級判讀、轉成工作台的診斷證明 |
| `api/extract.py` | 以 Amazon Bedrock 讀取照片、PDF、錄音與錄影，回傳與 `agent.js` 相同格式（含 `fields`） |
| `data/` | 虛構客戶、規劃、觸發情境、交易紀錄 |

## 法規依據（提交前請再核對）

- 民法第 1101 條（第 1113 條準用於成年監護）：監護人不得以受監護人財產投資（公債等除外），處分不動產須經法院許可
- 民法第 1099 條、第 1099 條之 1：監護開始時須開具財產清冊
- 遺產及贈與稅法第 15 條：死亡前 2 年內贈與配偶、繼承人及其配偶，視為遺產
- 財政部 109 年死亡人壽保險金實質課稅八大態樣
- 財政部公告 115 年遺產稅、贈與稅免稅額與級距（與 114 年相同）
- 金融業運用人工智慧（AI）指引
