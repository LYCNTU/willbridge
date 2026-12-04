/* WillBridge 華南服務資料庫、需求媒合、人生事件壓力測試、導入效益試算（瀏覽器與 Node 共用）
   - 產品只收錄有公開報導或官方說明的華南服務，每筆附來源；費率與資格未公開者標「待華南確認」，不讓 AI 自行生成條款。
   - 媒合規則是確定性的：每一項需求都寫出觸發它的客戶資料，方便顧問覆核。
   - 壓力測試沿用 engine.js 的試算，不另建模型。 */
(function (root) {
  "use strict";
  const WB = root.WB || (typeof require !== "undefined" ? require("./engine.js") : null);

  /* ---------- 1. 華南服務資料庫 ---------- */
  const SRC = {
    trust_digital: { t: "旺得富 2026-01-05：華南銀行全民信託（安養信託線上簽約、數位指示、基金交易指示）", u: "https://wantrich.chinatimes.com/news/20260105900215-420101" },
    trust_types: { t: "經濟日報 2025-06：華南銀行提供預開型安養信託、有價證券信託；退休理財團隊遍布 186 家分行", u: "https://money.udn.com/money/story/5636/8840882" },
    trust_family: { t: "經濟日報 2025：華南銀行預開型安養信託、子女教養信託、保險金信託、安養信託、傳承信託；獲都更危老信託創新獎", u: "https://money.udn.com/money/story/5613/9224352" },
    legacy3: { t: "工商時報 2023-06-30：華南銀行「家庭延續＋企業傳承＋社會永續」傳承信託三箭，協助中小企業傳承", u: "https://www.ctee.com.tw/news/20230630700249-430402" },
    reverse: { t: "ETtoday：華南銀行安養房貸，可搭配安養愉生傳承信託", u: "https://finance.ettoday.net/news/644405" },
    reverse2026: { t: "好房網 2026-08：華南銀行安養房屋貸款，63 歲以上、最長 30 年", u: "https://www.housefeel.com.tw/article?id=2373" },
    rent: { t: "經濟日報 2026-04-15：台灣金聯子公司力興與華南銀行合作包租代管與安養信託", u: "https://money.udn.com/money/story/5612/9442988" },
    urban: { t: "工商時報 2024-10-17：都更危老華南隊一條龍服務、資產傳承與稅務規劃", u: "https://www.ctee.com.tw/news/20241017701453-431201" },
    esop: { t: "旺得富 2025-06-05：巨有科技攜手華南銀行啟動員工持股信託", u: "https://wantrich.chinatimes.com/news/20250605900613-420101" },
    ins_group: { t: "旺得富 2022-07-20：華南銀行與華南產險以保險結合保險金信託共同推廣", u: "https://wantrich.chinatimes.com/news/20220720900318-420501" },
    kgi: { t: "經濟日報 2025-11：華南銀行攜手凱基人壽推出美利華美元利率變動型終身壽險－定期給付型（專屬商品）", u: "https://money.udn.com/money/story/5613/9161620" },
    fo6: { t: "經濟日報：華南銀行家族辦公室六大服務（資產規劃、財富管理、稅務規劃、家族治理、信託與企業服務、慈善公益）", u: "https://money.udn.com/money/story/5613/9707604" },
    fo2026: { t: "旺得富 2026-05-18：華南銀行家族辦公室整合投資、信託、保險、稅務及法律", u: "https://wantrich.chinatimes.com/news/20260518900542-420101" },
    hnw: { t: "旺得富 2026-01-22：華南銀行高雄高資產旗艦中心（專屬保險、保費融資、保單融資、Lombard Lending）", u: "https://wantrich.chinatimes.com/news/20260122900659-420501" },
    fo_case: { t: "今周刊：華南家辦團隊為企業客戶規劃閉鎖性公司、家族信託、稅務與保險", u: "https://www.businesstoday.com.tw/article/category/183017/post/202511100047/" },
    partners: { t: "工商時報 2023-06-30：華南銀行與寰瀛法律事務所、中化銀髮事業簽 MOU，與智障者家長總會建立信託監察人合作", u: "https://www.ctee.com.tw/news/20230630700249-430402" },
    charity: { t: "TVBS 2021：羅銓教育公益信託由華南銀行擔任受託銀行", u: "https://news.tvbs.com.tw/ttalk/1490591" },
    sme: { t: "NOWnews 2026-03-25：華南銀行中小企業放款市占率 7.08%，排名第 4", u: "https://www.nownews.com/news/6799981" },
    wm: { t: "華南金控 2026 年第三季法說會簡報第 13 頁：財富管理淨手續費組成（保險 56%、基金 26%）", u: "" },
    wm_focus: { t: "經濟日報 2026-03：華南銀行將針對保險與基金提升財管動能", u: "https://money.udn.com/money/story/5613/9402883" },
    wm_strategy: { t: "經濟日報 2026-01：華南銀行財管三大策略（依風險屬性差異化配置、滿足全產品需求、高資產導向）", u: "https://money.udn.com/money/story/5613/9302496" },
    twlife: { t: "ETtoday：台灣人壽攜手華南銀行首賣「美紅齊旺美元分紅終身壽險」", u: "https://finance.ettoday.net/news/3083149" },
    hnfire: { t: "經濟日報 2026：華南產險「華平安」健康與意外保障專案", u: "https://money.udn.com/money/story/5613/9667055" },
    hn_balanced: { t: "Yahoo 股市：華南永昌多重資產入息平衡基金（月配新台幣）", u: "https://tw.stock.yahoo.com/fund/F00000UMXN:FO/basic-info" },
    hn_009808: { t: "證交所 e添富：華南永昌台灣優選50 ETF（009808）", u: "https://www.twse.com.tw/zh/ETFortune/etfInfo/009808" },
    hn_nasdaq: { t: "證交所 e添富：華南永昌 NASDAQ 100 科技 ETF", u: "https://www.twse.com.tw/zh/ETFortune/newsDetail/8a8216d69d04cf46019d0a45da120027" },
    fund_nav: { t: "華南銀行 財富管理－基金淨值查詢（摩根等境外基金淨值，淨值日 2026-11-30）", u: "https://www.hncb.com.tw/wps/portal/HNCB/wealth/invest/fund/funds_inquiry" },
    fund_channel: { t: "華南銀行 基金通路報酬揭露：代銷國內外各系列基金（01摩根、008/8B華南永昌、014凱基、016/8S貝萊德、035/8Z富邦等）", u: "https://www.hncb.com.tw/wps/portal/HNCB/wealth/invest/fund/funds_inquiry" },
    ins_online: { t: "華南銀行 保險專區－商品介紹（小額終身壽險、定期壽險、年金險樂活人生、傷害/旅行平安險、健康險）", u: "https://www.hncb.com.tw/wps/portal/HNCB/wealth/insurance/online_insurance/InsuranceRecommend" },
    trust_fee: { t: "華南銀行 特定金錢信託業務共通性費用收費標準：餘額證明、印鑑變更/掛失、對帳單補發、調閱影印 目前暫不收費", u: "https://www.hncb.com.tw/wps/portal/HNCB/wealth/invest/fund/funds_inquiry" },
  };
  // 真實華南代銷基金（摘自華南基金淨值查詢與通路報酬揭露；淨值日 2026-11-30，美元匯率 32.95）。桶別：income 收益月配｜bond 穩健債券｜growth 成長股票｜etf 國內 ETF
  const HN_FUNDS = [
    { code: "01G2", name: "摩根亞太入息基金－美元Ｆ月派息", bucket: "income", ccy: "USD", nav: 98.73, fee: 0.015 },
    { code: "0192", name: "摩根多重收益基金－美元對沖Ａ月派息", bucket: "income", ccy: "USD", nav: 124.85, fee: 0.015 },
    { code: "01G7", name: "摩根環球債券收益基金－美元Ａ月派息", bucket: "income", ccy: "USD", nav: 7.41, fee: 0.015 },
    { code: "01C1", name: "摩根環球策略債券基金－美元Ａ累計", bucket: "bond", ccy: "USD", nav: 131.86, fee: 0.015 },
    { code: "0183", name: "摩根環球企業債券基金－美元Ａ累計", bucket: "bond", ccy: "USD", nav: 20.36, fee: 0.015 },
    { code: "01H9", name: "摩根美國科技基金－美元Ａ累積", bucket: "growth", ccy: "USD", nav: 127.93, fee: 0.02 },
    { code: "01K8", name: "摩根環球智選基金－美元Ａ累計", bucket: "growth", ccy: "USD", nav: 611.21, fee: 0.02 },
    { code: "01I7", name: "摩根基金－全球成長基金美元Ａ累計", bucket: "growth", ccy: "USD", nav: 35.05, fee: 0.02 },
    { code: "009808", name: "華南永昌台灣優選50 ETF", bucket: "etf", ccy: "TWD", nav: null, fee: 0.001425 },
    { code: "00981A", name: "華南永昌 NASDAQ 100 科技 ETF", bucket: "etf", ccy: "TWD", nav: null, fee: 0.001425 },
    { code: "TWD-bal", name: "華南永昌多重資產入息平衡基金（月配新台幣）", bucket: "income", ccy: "TWD", nav: null, fee: 0.015 },
  ];
  const FX = { USD: 32.95, TWD: 1, EUR: 35.975, AUD: 21.839, JPY: 0.207, HKD: 4.216 };
  // 第四批：資料日期（與上方註解及 SRC.fund_nav 相同），供畫面標示；不影響任何計算
  const FUND_NAV_AS_OF = "2026-11-30", FX_AS_OF = "2026-11-30";
  // stage：1 健康時｜2 健康出現變化｜3 失能之後（依既有契約執行）
  const P = (id, o) => ({ id, fee: "依契約，待華南確認", stage: [1, 2], ...o });
  const PRODUCTS = [
    P("care_trust", { name: "安養信託（全民信託：線上簽約、數位指示、基金交易指示）", cat: "信託", unit: "信託部", purpose: "照護費專款專用、每月撥付；可線上調整生活費，信託內可下基金交易指示",
      fit: "需要長期照護資金、擔心被詐騙或挪用的客戶", limits: "撥付與運用依契約約定", src: ["trust_digital", "trust_family"], stage: [1, 2, 3] }),
    P("preopen_trust", { name: "預開型安養信託", cat: "信託", unit: "信託部", purpose: "健康時先簽約、日後再交付財產，失能後依約撥付照護費",
      fit: "還健康、想先把架構準備好的客戶", limits: "簽約時需具意思能力；失能後不能再新簽", src: ["trust_types", "trust_family"], stage: [1, 2] }),
    P("securities_trust", { name: "有價證券信託", cat: "信託", unit: "信託部", purpose: "股票等有價證券交付信託管理，避免失能後無人行使權利",
      fit: "持有上市櫃股票、或規劃股權信託的企業主", limits: "表決權行使方式需在契約中約定", src: ["trust_types"] }),
    P("insurance_trust", { name: "保險金信託", cat: "信託", unit: "信託部", purpose: "保險理賠金進入信託，專款用於遺產稅與家屬生活",
      fit: "已有壽險、身故後需要稅源或擔心受益人一次領走的客戶", limits: "需保險受益人與信託安排一致", src: ["trust_family", "ins_group"] }),
    P("legacy_trust", { name: "傳承信託（家庭延續＋企業傳承＋社會永續）", cat: "信託", unit: "信託部／私人銀行", purpose: "全資產規劃信託，協助中小企業主安排家庭與企業的跨世代傳承",
      fit: "企業主、有多位繼承人、想避免分配爭議的家族", limits: "需與遺囑及特留分一致，建議律師審閱", src: ["legacy3", "trust_family"] }),
    P("child_trust", { name: "子女教養信託", cat: "信託", unit: "信託部", purpose: "保障未成年子女或孫子女的教育與生活費不中斷",
      fit: "有未成年子女、孫子女，或要照顧身心障礙家人的家族", limits: "他益信託需注意贈與稅", src: ["trust_family"] }),
    P("yusheng_trust", { name: "安養愉生傳承信託", cat: "信託", unit: "信託部", purpose: "搭配安養房貸，把撥款與資產交給華南管理，代繳生活費或安養機構費用",
      fit: "以自住房產為主要資產、需要每月現金流的長者", limits: "依契約約定", src: ["reverse"] }),
    P("rent_trust", { name: "以租養老信託（台灣金聯力興包租代管）", cat: "信託", unit: "信託部", purpose: "閒置不動產交給包租代管，租金進信託支付安養開銷，保留房產",
      fit: "有自住以外不動產、想保留房產又需要現金流的客戶", limits: "需不動產可出租；自住宅不適用", src: ["rent"] }),
    P("urban_trust", { name: "都更危老信託（都更危老華南隊）", cat: "信託", unit: "信託部", purpose: "老屋重建期間的資金與產權由信託管理，結合安養與傳承規劃",
      fit: "持有 30 年以上老屋、正在談都更或危老重建的地主", limits: "依都更案進度與契約", src: ["urban", "trust_family"] }),
    P("esop_trust", { name: "員工持股信託", cat: "信託", unit: "信託部（法人信託）", purpose: "上市櫃公司員工定期定額持有自家股票，留才也穩定股權",
      fit: "負責人公司已上市櫃、想強化留才與股權穩定", limits: "限上市櫃公司", src: ["esop"] }),
    P("charity_trust", { name: "公益信託", cat: "信託", unit: "信託部", purpose: "把部分財產用於公益，延續家族價值", fit: "有捐贈或社會回饋意願的家族",
      limits: "需主管機關許可", src: ["charity", "legacy3"] }),
    P("reverse_mortgage", { name: "安養房貸（以房養老）", cat: "貸款", unit: "個人金融（房貸）", purpose: "自住房產轉成每月可動用額度，未動用不計息",
      fit: "以房產為主、金融資產不足支應照護費的長者", limits: "年齡與成數依華南規定（現行 63 歲以上、最長 30 年）；需具行為能力", src: ["reverse2026", "reverse"], stage: [1, 2] }),
    P("fund_income", { name: "收益型基金（例：華南永昌多重資產入息平衡基金，月配）", cat: "基金", unit: "財富管理部（華南永昌投信，集團共銷）", purpose: "支應未來 3 到 10 年的照護費，每月配息補充現金",
      fit: "照護費需要穩定現金流、風險屬性為穩健型以上的客戶", limits: "示意商品；依 KYC 風險屬性與適合度決定，配息可能來自本金", src: ["hn_balanced", "wm_strategy"], stage: [1, 2, 3] }),
    P("fund_growth", { name: "成長型 ETF（例：華南永昌台灣優選50 ETF、NASDAQ 100 科技 ETF）", cat: "基金", unit: "財富管理部（華南永昌投信，集團共銷）", purpose: "10 年後才會用到的照護資金長期投資，對抗照護費上漲",
      fit: "照護年限長、可承受波動的客戶", limits: "示意商品；依 KYC 與適合度決定", src: ["hn_009808", "hn_nasdaq"], stage: [1, 2, 3] }),
    P("twlife_par", { name: "台灣人壽美紅齊旺美元分紅終身壽險（華南首賣）", cat: "保險", unit: "財富管理部", purpose: "美元分紅壽險，身故或完全失能保障，兼顧傳承與資產累積",
      fit: "健康、想以美元保單做傳承的客戶", limits: "紅利非保證；需核保與適合度評估；已確診者不建議新投保", src: ["twlife"], stage: [1] }),
    P("hn_fire_health", { name: "華南產險「華平安」健康與意外保障", cat: "保險", unit: "華南產險（集團共銷）", purpose: "住院、急診、照護與意外保障，降低突發醫療支出",
      fit: "健康、想補足醫療與意外保障的客戶", limits: "需核保；跨子公司轉介需客戶同意共同行銷", src: ["hnfire"], stage: [1] }),
    P("family_office", { name: "家族辦公室諮詢", cat: "私人銀行", unit: "私人銀行／家族辦公室", purpose: "資產規劃、財富管理、稅務規劃、家族治理、信託與企業服務、慈善公益六大服務",
      fit: "企業主、資產結構複雜、有接班或家族治理需求的高資產客戶", limits: "高資產客戶；外部會計師、律師費用另計", src: ["fo6", "fo2026", "fo_case"] }),
    P("succession", { name: "企業接班與股權架構規劃（閉鎖性公司、股權信託）", cat: "私人銀行", unit: "家族辦公室＋外部律師、會計師", purpose: "讓股權集中、表決權有人行使，創辦人失能時公司不停擺",
      fit: "持有未上市公司股權的創辦人", limits: "涉及公司法與稅法，需專業人員執行", src: ["fo_case", "fo6"] }),
    P("kgi_life", { name: "凱基人壽美利華美元利變型終身壽險－定期給付型（華南專屬）", cat: "保險", unit: "財富管理部", purpose: "以美元保單準備遺產稅稅源與傳承，6 或 8 年繳",
      fit: "健康、需要補足稅源或做美元資產配置的客戶", limits: "需核保與適合度評估；已確診認知退化或重病者不建議新投保", src: ["kgi"], stage: [1] }),
    P("hnw_insurance", { name: "高資產專屬保險商品與保費融資", cat: "保險", unit: "私人銀行（高雄高資產旗艦中心）", purpose: "以保單補足稅源或保障，保費融資讓既有資產配置不必變動",
      fit: "健康狀況許可、需要補足稅源的高資產客戶", limits: "需核保與授信審查；已確診者不建議", src: ["hnw"], stage: [1] }),
    P("lombard", { name: "金融資產組合融資（Lombard Lending）、保單融資", cat: "私人銀行", unit: "私人銀行（高雄高資產旗艦中心）", purpose: "以金融資產或保單為擔保取得資金，不必賣出部位",
      fit: "需要短期流動性、資產以投資部位為主的高資產客戶", limits: "需具完全行為能力並通過授信審查；已確診者不適用", src: ["hnw"], stage: [1] }),
    P("funds", { name: "基金（含安養信託內基金交易指示）", cat: "基金", unit: "財富管理部", purpose: "照護資金中長期部分持續投資，對抗照護費上漲",
      fit: "照護年限長、需要資金成長的客戶", limits: "需完成風險屬性評估（KYC）與適合度", src: ["trust_digital", "wm"], stage: [1, 2, 3] }),
    P("sme_credit", { name: "中小企業營運週轉與授權安排", cat: "企業金融", unit: "企業金融部", purpose: "創辦人失能、接班期間，確認公司授信、印鑑與授權人安排，避免營運資金斷線",
      fit: "本人是公司負責人或連帶保證人的企業主", limits: "依授信審查；需公司董事會配合", src: ["sme"], stage: [1, 2, 3] }),
    P("supervisor_partner", { name: "信託監察人合作（社福團體）", cat: "信託", unit: "信託部", purpose: "沒有合適家屬擔任監察人時，由合作社福團體擔任",
      fit: "家屬意見分歧、或沒有適合監察人的客戶", limits: "依合作團體規定", src: ["partners"] }),
    P("contact_alert", { name: "大額交易指定聯絡人", cat: "信託", unit: "分行／信託部", purpose: "未放入信託的帳戶出現大額或異常交易時通知聯絡人",
      fit: "所有高齡或已確診客戶", limits: "需客戶同意指定；實際作業待華南確認", src: [], stage: [1, 2, 3] }),
    P("tax_referral", { name: "保單與遺產稅檢視（轉介會計師）", cat: "外部專業", unit: "合作會計師", purpose: "檢查保單是否可能被實質課稅、試算遺產稅與稅源",
      fit: "有躉繳、高齡投保或受益人安排可能被質疑的保單", limits: "銀行不提供稅務意見", fee: "會計師另計", src: [] }),
    P("legal_referral", { name: "意定監護與遺囑（轉介合作律師）", cat: "外部專業", unit: "合作律師", purpose: "指定未來監護人；遺囑安排信託以外的財產", fit: "所有規劃失能前安排的客戶",
      limits: "銀行不提供法律意見", fee: "律師另計", src: ["partners"] }),
  ];
  const byId = Object.fromEntries(PRODUCTS.map((p) => [p.id, p]));

  /* ---------- 2. 需求辨識與媒合（Risk Agent → Product Agent） ---------- */
  // c：客戶；r：WB.plan 結果；health：healthy | early_cognitive | unknown；docs：Agent 建檔的文件（可省略）
  function match(c, r, health = "unknown", docs = []) {
    const kinds = (k) => c.assets.filter((a) => a.kind === k).reduce((s, a) => s + a.market_value, 0);
    const total = c.assets.reduce((s, a) => s + a.market_value, 0);
    const liquid = kinds("deposit") + kinds("fund") + kinds("foreign_bond");
    const equity = kinds("private_equity"), re = c.assets.filter((a) => a.kind === "real_estate");
    const wan = (x) => `${Math.round(x / 1e4).toLocaleString()} 萬`;
    const hasDoc = (t) => docs.some((d) => d.type === t), docF = (t) => (docs.find((d) => d.type === t) || {}).fields || {};
    const N = [];
    const add = (o) => N.push({ priority: "中", ...o, products: o.products.map((id) => byId[id]) });
    const aff = r.stress_before.affected_share;
    add({ key: "freeze", need: "失能後資產被凍結、照護費要家人先墊", priority: aff >= 0.3 ? "高" : "中",
      evidence: `沒有規劃時 ${Math.round(aff * 100)}% 的資產會受限；監護宣告前家人約需先墊 ${wan(r.stress_before.family_advance_needed.low)}–${wan(r.stress_before.family_advance_needed.high)}`,
      products: hasDoc("trust") && docF("trust").kind === "預開型" && !docF("trust").funded ? ["preopen_trust", "contact_alert"] : ["care_trust", "preopen_trust", "contact_alert"],
      action: hasDoc("trust") && docF("trust").kind === "預開型" ? "既有預開型契約：安排交付財產" : `預約信託諮詢，建議交付 ${wan(r.trust_total)}` });
    if (r.fund > 0) add({ key: "care_growth", need: `照護 ${r.goals.care_years} 年，資金需要持續成長`, priority: "中",
      evidence: `照護費現值約 ${wan(r.need_pv)}；方案中 ${wan(r.fund)} 以基金持續投資，達標機率 ${Math.round(r.simulation.success_prob * 100)}%`,
      products: ["fund_income", "fund_growth", "care_trust"], action: health === "early_cognitive" ? "既有基金依契約轉入信託，由信託內基金交易指示管理" : "完成 KYC 與適合度後，收益型與成長型基金放進信託" });
    if (r.tax && !r.tax.skipped && r.tax.estate_tax > 0) {
      const ins = health === "healthy" ? ["kgi_life", "twlife_par", "insurance_trust", "hnw_insurance"] : ["insurance_trust"];
      add({ key: "tax", need: "身故後 6 個月內要繳遺產稅，現金不夠就得賣資產", priority: r.tax.gap > 0 ? "高" : "中",
        evidence: `遺產稅估算 ${wan(r.tax.estate_tax)}（保守 ${wan(r.tax.estate_tax_conservative)}），低風險保單可支應 ${wan(r.tax.safe_insurance_cash)}，缺口 ${r.tax.gap ? wan(r.tax.gap) : "0"}`,
        products: ins, action: r.tax.gap ? (health === "healthy" ? `評估期繳壽險補足 ${wan(r.tax.gap)} 稅源` : `信託內預留稅源 ${wan(r.tax.reserve_in_trust)}，不新投保`) : "現有保單放入保險金信託" });
    }
    if (r.tax && r.tax.risky_policies && r.tax.risky_policies.length) add({ key: "policy_risk", need: "部分保單可能被國稅局實質課稅", priority: "高",
      evidence: `${r.tax.risky_policies.length} 張保單符合 3 項以上常見態樣`, products: ["tax_referral"], action: "轉會計師檢視保單，必要時調整受益人或繳費方式" });
    if (equity > 0) {
      add({ key: "succession", need: "創辦人失能時，股權沒人行使、接班停擺", priority: equity / total >= 0.15 ? "高" : "中",
        evidence: `未上市股權 ${wan(equity)}，占總資產 ${Math.round((equity / total) * 100)}%；${c.wishes.business_succession ? `客戶意願：${c.wishes.business_succession}` : "尚無接班安排"}`,
        products: ["family_office", "legacy_trust", "succession", "securities_trust"], action: "安排家族辦公室諮詢：股權架構、表決權與接班人；評估傳承信託" });
      add({ key: "company", need: "公司負責人失能，授信與印鑑授權可能卡住", priority: "中",
        evidence: "客戶持有公司股權，可能同時是負責人或連帶保證人（需確認）", products: ["sme_credit"], action: "轉企業金融部確認授信條件、授權人與連帶保證安排" });
    }
    if (re.length > 1 || !r.goals.keep_home) add({ key: "rent", need: "不動產占比高、現金流不足", priority: "低",
      evidence: `不動產 ${re.length} 筆`, products: ["rent_trust"], action: "評估自住以外不動產出租，租金進信託" });
    if (!r.met && re.length && health !== "early_cognitive") add({ key: "reverse", need: "金融資產不夠支付照護費，主要財產是房子", priority: "高",
      evidence: `可動用資產全放入信託，達標機率仍只有 ${Math.round(r.simulation.success_prob * 100)}%`, products: ["reverse_mortgage", "yusheng_trust"], action: "評估安養房貸搭配安養愉生傳承信託，補足每月照護費" });
    if (c.wishes && /公益|捐|回饋/.test(JSON.stringify(c.wishes))) add({ key: "charity", need: "想把部分財產用於公益", priority: "低", evidence: "客戶意願提到公益或捐贈", products: ["charity_trust"], action: "評估公益信託" });
    if (c.family && (c.family.minor_children || 0) > 0) add({ key: "child", need: "有未成年子女或孫子女要照顧", priority: "中", evidence: `未成年 ${c.family.minor_children} 位`, products: ["child_trust"], action: "評估子女教養信託" });
    // 欄位不存在（undefined）＝資料未提供，屬未知；null 或空字串＝已確認尚無人選
    if (!c.wishes.trust_supervisor) add(c.wishes.trust_supervisor === undefined
      ? { key: "supervisor", need: "信託監察人人選待確認", priority: "中", evidence: "客戶資料未提供監察人欄位（未知，不代表沒有）", products: ["supervisor_partner"], action: "先向客戶確認是否已有監察人人選；沒有時再評估由華南合作社福團體擔任" }
      : { key: "supervisor", need: "沒有合適的信託監察人", priority: "中", evidence: "客戶資料沒有監察人人選", products: ["supervisor_partner"], action: "由華南合作社福團體擔任監察人" });
    if (liquid / total < 0.3 && health === "healthy") add({ key: "liquidity", need: "資產集中在不動產與股權，短期流動性不足", priority: "中",
      evidence: `可動用的存款、基金、債券占 ${Math.round((liquid / total) * 100)}%`, products: ["lombard"], action: "評估以金融資產擔保融資，不必賣出部位" });
    if (!c.wishes.voluntary_guardian || !hasDoc("will")) add({ key: "legal", need: c.wishes.voluntary_guardian ? "信託以外的財產沒有遺囑安排" : "沒有指定意定監護人", priority: "中",
      evidence: c.wishes.voluntary_guardian ? "尚未上傳遺囑" : "客戶意願中沒有監護人人選", products: ["legal_referral"], action: "轉介律師" });
    if (health === "healthy") add({ key: "protect", need: "住院、意外的醫療支出沒有準備", priority: "低", evidence: "健康時才能投保；保障不足會先動用照護資金",
      products: ["hn_fire_health"], action: "取得共同行銷同意後，轉介華南產險評估" });
    const order = { 高: 0, 中: 1, 低: 2 };
    N.sort((a, b) => order[a.priority] - order[b.priority]);
    N.forEach((n) => (n.unit = n.products[0].unit)); // 主責單位＝第一個服務的承接單位，其餘為協辦
    const units = [...new Set(N.map((n) => n.unit))];
    // 高資產客戶定義：往來金融機構投資資產 ≥ 3,000 萬為財富管理（高資產）客戶；
    // 可投資資產淨值＋保險商品價值 ≥ 1 億為私人銀行客戶（華南 KYC 口徑）
    const invest = liquid; // 往來金融機構投資資產（存款、基金、債券）
    const insurance_value = c.policies.reduce((s, p) => s + (p.sum_assured || 0), 0);
    const pb_assets = invest + insurance_value; // 可投資資產淨值＋保險商品價值
    const tier = pb_assets >= 1e8 ? "private_bank" : invest >= 3e7 ? "wealth" : "general";
    return { needs: N, units, profile: { total, liquid, equity, liquid_share: liquid / total, invest, insurance_value, pb_assets, tier, wealth: invest >= 3e7, hnw: pb_assets >= 1e8 } };
  }

  /* ---------- 2b. 基金與保險配置（華南財管的兩大動能） ---------- */
  // 從真實華南基金裡挑出具體標的，並做購買試算（投入金額、申購手續費、估算單位）
  function pickFunds(buckets, amount) {
    const pool = HN_FUNDS.filter((f) => buckets.includes(f.bucket));
    if (!pool.length || amount <= 0) return [];
    const picks = pool.slice(0, Math.min(2, pool.length));
    const each = Math.round(amount / picks.length);
    return picks.map((f, i) => {
      const amt = i === picks.length - 1 ? amount - each * (picks.length - 1) : each;
      const feeCost = Math.round(amt * f.fee);
      const units = f.nav ? +(amt / (f.nav * FX[f.ccy])).toFixed(0) : null;
      return { code: f.code, name: f.name, ccy: f.ccy, nav: f.nav, fee_rate: f.fee, amount: amt, fee_cost: feeCost, units };
    });
  }
  // 第四批：只就「新申購」金額挑示意標的並試算申購手續費；既有基金直接轉入信託，不申購、不收申購手續費。
  // 收益型／成長型比例沿用 fundInsurancePlan 的 40%／60%。不改變 fundInsurancePlan 與 clientContribution 的結果。
  function subscriptionPlan(fp) {
    const newSub = Math.max(0, fp.newSub || 0);
    const income = Math.round(newSub * 0.4), growth = newSub - income;
    const buckets = [
      { bucket: "收益型（3 到 10 年要用）", amount: income, picks: pickFunds(["income", "bond"], income) },
      { bucket: "成長型（10 年後才用）", amount: growth, picks: pickFunds(["growth", "etf"], growth) },
    ];
    const subFee = buckets.reduce((s, b) => s + b.picks.reduce((t, p) => t + p.fee_cost, 0), 0);
    return { newSub, fromExisting: fp.fromExisting || 0, buckets, subFee, navAsOf: FUND_NAV_AS_OF, fxAsOf: FX_AS_OF };
  }
  // 信託內的基金依「什麼時候要用」分兩桶；保險依健康階段決定能不能新投保
  function fundInsurancePlan(c, r, health = "unknown") {
    const existing = c.assets.filter((a) => a.kind === "fund").reduce((s, a) => s + a.market_value, 0);
    const fund = r.fund || 0;
    const fromExisting = Math.min(existing, fund), newSub = Math.max(0, fund - existing);
    const income = Math.round(fund * 0.4), growth = fund - income;
    const funds = [
      { bucket: "收益型（3 到 10 年要用）", amount: income, picks: pickFunds(["income", "bond"], income) },
      { bucket: "成長型（10 年後才用）", amount: growth, picks: pickFunds(["growth", "etf"], growth) },
    ];
    const buyFee = funds.reduce((s, b) => s + b.picks.reduce((t, p) => t + p.fee_cost, 0), 0); // 首年申購手續費合計
    const ins = [];
    if (c.policies.length) ins.push({ action: `既有 ${c.policies.length} 張保單放進保險金信託`, amount: c.policies.reduce((s, p) => s + (p.sum_assured || 0), 0), product: byId.insurance_trust, kind: "保險金" });
    const gap = r.tax && !r.tax.skipped ? r.tax.gap : 0;
    let lifePremium = 0;
    if (health === "healthy" && gap > 0) { lifePremium = Math.round(gap / 6); ins.push({ action: "利變型壽險補足稅源缺口（顧問通路，6 年繳）", amount: gap, premium: lifePremium, product: byId.kgi_life, kind: "保額", alt: byId.twlife_par }); }
    if (health === "healthy") ins.push({ action: "線上投保：定期壽險、健康險、傷害/旅平險", amount: 0, product: byId.hn_fire_health, kind: "線上" });
    const noNew = health !== "healthy" ? "已確診或健康狀況不明：不建議新投保，只把既有保單接上保險金信託" : "";
    return { fund, fromExisting, newSub, funds, buyFee, ins, lifePremium, noNew };
  }
  // 這位客戶對華南的貢獻（同一套假設，套在這位客戶的實際數字上）
  function clientContribution(c, r, health = "unknown", x = {}) {
    const a = { ...ROI_DEFAULTS, ...x }, fp = fundInsurancePlan(c, r, health);
    const rows = [
      { product: "安養信託管理費", base: r.trust_total, fee: Math.round(r.trust_total * a.trust_fee_rate), kind: "新增（每年）" },
      { product: "既有基金轉入信託", base: fp.fromExisting, fee: Math.round(fp.fromExisting * a.fund_fee_rate), kind: "保全（每年）" },
      { product: "新申購基金：申購手續費", base: fp.newSub, fee: Math.round(fp.newSub * a.fund_sub_fee), kind: "新增（首年）" },
      { product: "新申購基金：通路服務費", base: fp.newSub, fee: Math.round(fp.newSub * a.fund_fee_rate), kind: "新增（每年）" },
      { product: "保險金信託簽約費", base: c.policies.length, fee: c.policies.length * a.ins_trust_setup, kind: "新增（首年）", unit: "張" },
    ];
    const lifeIns = fp.ins.find((i) => i.product && i.product.id === "kgi_life");
    if (lifeIns) { const prem = Math.round(lifeIns.amount / a.life_years); rows.push({ product: "美元利變壽險首年佣金", base: prem, fee: Math.round(prem * a.life_commission), kind: "新增（首年）" }); }
    if (c.assets.some((x) => x.kind === "private_equity")) rows.push({ product: "家族辦公室諮詢費", base: 0, fee: a.fo_fee, kind: "新增（每年）" });
    const sum = (f) => rows.filter((r) => f(r.kind)).reduce((s, r) => s + r.fee, 0);
    return { rows, fp, new_first: sum((k) => k.startsWith("新增")), new_recurring: sum((k) => k === "新增（每年）"), kept: sum((k) => k.startsWith("保全")),
      fund_insurance: rows.filter((r) => /基金|壽險|保險/.test(r.product)).reduce((s, r) => s + r.fee, 0) };
  }

  /* ---------- 3. 人生事件壓力測試 ---------- */
  function lifeEvents(c, r, health = "unknown", asOf = "2026-12-01") {
    const g = r.goals, wan = (x) => `${Math.round(x / 1e4).toLocaleString()} 萬`;
    const liquid = c.assets.filter((a) => ["deposit", "fund", "foreign_bond"].includes(a.kind)).reduce((s, a) => s + a.market_value, 0);
    const bad = WB.plan(c, { care_monthly: g.care_monthly, care_years: g.care_years, keep_home: g.keep_home }, { fund_return: 0.02, fund_vol: 0.18 }, health, asOf, false);
    const longer = WB.plan(c, { care_monthly: g.care_monthly, care_years: Math.min(g.care_years + 5, 25), keep_home: g.keep_home }, {}, health, asOf, false);
    const fb = r.stress_before.family_advance_needed;
    return [
      { key: "tomorrow", title: "明天突然失能", q: "如果今天中風或失智惡化，還能不能照常付照護費？",
        before: `${Math.round(r.stress_before.affected_share * 100)}% 資產受限，家人要先墊 ${wan(fb.low)}–${wan(fb.high)}，股權接班停擺`,
        after: `受限降到 ${Math.round(r.stress_after.affected_share * 100)}%，照護費由信託每月撥付`, risk: r.stress_before.affected_share >= 0.3 ? "高" : "中" },
      { key: "longcare", title: `照護比預期多 5 年（${Math.min(g.care_years + 5, 25)} 年）`, q: "活得比預期久，錢夠不夠？",
        before: `原方案 ${wan(r.trust_total - r.reserve)} 撐 ${g.care_years} 年`, after: longer.met ? `需加碼到 ${wan(longer.trust_total)}，達標機率 ${Math.round(longer.simulation.success_prob * 100)}%` : `可動用資產全放入仍只有 ${Math.round(longer.simulation.success_prob * 100)}%，需降低每月預算`,
        risk: longer.trust_total > r.trust_total - r.reserve ? "中" : "低" },
      { key: "market", title: "市場長期變差（基金年報酬 2%、波動 18%）", q: "投資表現不如預期，照護費會不會斷？",
        before: `原方案假設年報酬 ${Math.round(r.assumptions.fund_return * 100)}%`, after: bad.met ? `需準備 ${wan(bad.trust_total)}（多 ${wan(bad.trust_total - (r.trust_total - r.reserve))}）` : `全部放入仍只有 ${Math.round(bad.simulation.success_prob * 100)}%`,
        risk: bad.trust_total - (r.trust_total - r.reserve) > 2e7 ? "高" : "中" },
      { key: "death", title: "身故，6 個月內要報繳遺產稅", q: "家人要賣房或賣股票繳稅嗎？",
        before: r.tax && !r.tax.skipped ? `遺產稅約 ${wan(r.tax.estate_tax)}，保守 ${wan(r.tax.estate_tax_conservative)}` : "未估算",
        after: r.tax && !r.tax.skipped ? (r.tax.gap ? `缺口 ${wan(r.tax.gap)}：${r.tax.reserve_in_trust ? "已在信託預留" : "建議期繳壽險補足"}` : "低風險保單理賠可支應，放入保險金信託") : "—",
        risk: r.tax && r.tax.gap ? "高" : "低" },
      { key: "company", title: "創辦人失能、公司需要週轉", q: "公司沒人簽字、銀行額度到期怎麼辦？",
        before: c.assets.some((a) => a.kind === "private_equity") ? `股權 ${wan(c.assets.filter((a) => a.kind === "private_equity").reduce((s, a) => s + a.market_value, 0))} 由監護人行使，接班無法推動` : "沒有公司股權",
        after: c.assets.some((a) => a.kind === "private_equity") ? "家族辦公室規劃股權架構與表決權；企金確認授權人與保證安排" : "—",
        risk: c.assets.some((a) => a.kind === "private_equity") ? "高" : "低" },
    ].map((x) => ({ ...x, liquid }));
  }

  /* ---------- 4. 導入效益試算（全部是可調整的假設，依華南產品拆開） ---------- */
  const ROI_DEFAULTS = { clients: 3700, coverage: 0.3,
    trust_rate: 0.10, avg_trust: 50000000, trust_fee_rate: 0.003, fund_share: 0.9, fund_fee_rate: 0.005, new_fund_share: 0.4, fund_sub_fee: 0.01,
    ins_trust_rate: 0.15, avg_insured: 20000000, ins_trust_setup: 5000,
    life_rate: 0.08, avg_premium: 3000000, life_commission: 0.05, life_years: 6,
    owner_share: 0.4, fo_rate: 0.10, avg_equity: 50000000, fo_fee: 300000, heirs_per_family: 1.5,
    minutes_saved: 60, hourly_cost: 1000 };
  function roi(x = {}) {
    const a = { ...ROI_DEFAULTS, ...x };
    const served = Math.round(a.clients * a.coverage);
    const n = (r) => Math.round(served * r);
    const trustN = n(a.trust_rate), insN = n(a.ins_trust_rate), lifeN = n(a.life_rate), foN = n(a.owner_share * a.fo_rate);
    const fundAum = trustN * a.avg_trust * a.fund_share, newFund = Math.round(fundAum * a.new_fund_share), keptFund = Math.round(fundAum - newFund);
    const rows = [
      { id: "fund_new", cat: "基金", product: "新申購基金（收益型、成長型，含華南永昌投信）", unit: "財富管理部", n: trustN, scale: newFund, scale_label: "新申購",
        fee: Math.round(newFund * a.fund_sub_fee), trail: Math.round(newFund * a.fund_fee_rate), kind: "新增", basis: `信託內基金 ${a.new_fund_share * 100}% 由存款新申購；申購費 ${a.fund_sub_fee * 100}%（首年）＋通路服務費 ${a.fund_fee_rate * 100}%／年` },
      { id: "fund_keep", cat: "基金", product: "既有基金轉入信託繼續投資", unit: "財富管理部", n: trustN, scale: keptFund, scale_label: "既有基金",
        fee: Math.round(keptFund * a.fund_fee_rate), trail: Math.round(keptFund * a.fund_fee_rate), kind: "保全", basis: `失能時不必贖回；${a.fund_fee_rate * 100}%／年，不算新增` },
      { id: "life", cat: "保險", product: "美元利變／分紅壽險補稅源（凱基美利華、台灣人壽美紅齊旺）", unit: "財富管理部", n: lifeN, scale: lifeN * a.avg_premium, scale_label: "年繳保費",
        fee: Math.round(lifeN * a.avg_premium * a.life_commission), trail: 0, kind: "新增", basis: `限健康客戶 ${a.life_rate * 100}%；年繳 ${a.avg_premium / 1e4} 萬 × 首年佣金 ${a.life_commission * 100}%` },
      { id: "ins_trust", cat: "保險", product: "保險金信託（既有保單接上信託）", unit: "信託部", n: insN, scale: insN * a.avg_insured, scale_label: "保險金",
        fee: insN * a.ins_trust_setup, trail: 0, kind: "新增", basis: `${a.ins_trust_rate * 100}% 有壽險；每戶保險金 ${a.avg_insured / 1e4} 萬；簽約費每件 ${a.ins_trust_setup.toLocaleString()} 元` },
      { id: "care_trust", cat: "信託", product: "安養信託（含預開型）", unit: "信託部", n: trustN, scale: trustN * a.avg_trust, scale_label: "信託資產",
        fee: Math.round(trustN * a.avg_trust * a.trust_fee_rate), trail: Math.round(trustN * a.avg_trust * a.trust_fee_rate), kind: "新增", basis: `${a.trust_rate * 100}% 開信託，每戶 ${a.avg_trust / 1e4} 萬 × ${a.trust_fee_rate * 100}%／年` },
      { id: "family_office", cat: "私銀", product: "家族辦公室、傳承信託", unit: "私人銀行", n: foN, scale: foN * a.avg_equity, scale_label: "股權",
        fee: foN * a.fo_fee, trail: foN * a.fo_fee, kind: "新增", basis: `有公司股權者 ${a.owner_share * 100}% × 轉介 ${a.fo_rate * 100}%；諮詢費每戶 ${a.fo_fee / 1e4} 萬` },
      { id: "sme", cat: "企金", product: "企金營運週轉與授權安排", unit: "企業金融部", n: foN, scale: 0, scale_label: "既有授信",
        fee: 0, trail: 0, kind: "保全", basis: "創辦人失能時授信不中斷；不估金額" },
    ];
    const sum = (f, k = "fee") => rows.filter(f).reduce((s, r) => s + r[k], 0);
    const new_fee = sum((r) => r.kind === "新增"), kept_fee = sum((r) => r.kind === "保全");
    const recurring = sum((r) => r.kind === "新增", "trail"); // 每年可續收（信託管理費＋新基金通路費＋家辦諮詢費）
    const fund_ins = sum((r) => r.kind === "新增" && (r.cat === "基金" || r.cat === "保險"));
    const accounts = trustN + insN + lifeN + foN + trustN; // 信託、保險金信託、壽險、家辦、基金
    const heirs = Math.round(foN * a.heirs_per_family);
    const hours = Math.round((served * a.minutes_saved) / 60);
    return { a, served, cases: trustN, rows, new_fee, kept_fee, recurring, fund_ins, fund_ins_share: new_fee ? fund_ins / new_fee : 0,
      kept_aum: keptFund, new_fund: newFund, trust_aum: trustN * a.avg_trust, accounts, heirs, products_per_client: accounts / served, hours, hour_value: hours * a.hourly_cost };
  }
  function scenarios(x = {}) {
    const base = { ...ROI_DEFAULTS, ...x };
    const k = (m, cov) => roi({ ...base, coverage: cov, trust_rate: base.trust_rate * m, ins_trust_rate: base.ins_trust_rate * m, life_rate: base.life_rate * m, fo_rate: base.fo_rate * m });
    return { low: k(0.5, Math.max(base.coverage - 0.1, 0)), base: roi(base), high: k(1.5, Math.min(base.coverage + 0.1, 1)) };
  }

  const api = { SRC, PRODUCTS, HN_FUNDS, FX, FUND_NAV_AS_OF, FX_AS_OF, byId, match, pickFunds, subscriptionPlan, fundInsurancePlan, clientContribution, lifeEvents, roi, scenarios, ROI_DEFAULTS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBProducts = api;
})(typeof window !== "undefined" ? window : globalThis);
