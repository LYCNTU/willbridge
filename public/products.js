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
    trust_types: { t: "經濟日報：華南銀行提供預開型安養信託、有價證券信託等", u: "https://money.udn.com/money/story/5636/8840882" },
    trust_family: { t: "經濟日報：華南銀行保險金信託、子女教養信託、安養信託、傳承信託", u: "https://money.udn.com/money/story/5613/9224352" },
    rent: { t: "聯合報 2026-04-15：台灣金聯子公司力興與華南銀行合作包租代管與信託", u: "https://udn.com/news/story/7239/9442986" },
    fo6: { t: "經濟日報：華南銀行家族辦公室六大服務", u: "https://money.udn.com/money/story/5613/9707604" },
    hnw: { t: "旺得富 2026-01-22：華南銀行高雄高資產旗艦中心（專屬保險、保費融資、Lombard Lending）", u: "https://wantrich.chinatimes.com/news/20260122900659-420501" },
    fo_case: { t: "今周刊：華南家辦團隊為企業客戶規劃閉鎖性公司、家族信託、稅務與保險", u: "https://www.businesstoday.com.tw/article/category/183017/post/202511100047/" },
    sme: { t: "NOWnews 2026-03-25：華南銀行中小企業放款市占率 7.08%，排名第 4", u: "https://www.nownews.com/news/6799981" },
    wm: { t: "華南金控 2026 年第三季法說會簡報第 13 頁：財富管理淨手續費組成", u: "" },
  };
  const P = (id, o) => ({ id, fee: "依契約，待華南確認", ...o });
  const PRODUCTS = [
    P("preopen_trust", { name: "預開型安養信託", cat: "信託", unit: "信託部", purpose: "清醒時先簽約、日後再交付財產，失能後依約撥付照護費",
      fit: "已確診或擔心未來失能、但還不想立刻移轉大額財產的客戶", limits: "簽約時需具意思能力；失能後不能再新簽", src: ["trust_types"] }),
    P("care_trust", { name: "安養信託（含基金交易指示）", cat: "信託", unit: "信託部", purpose: "照護費專款專用、每月撥付；信託內可下基金交易指示，基金不必先贖回",
      fit: "需要長期照護資金、擔心被詐騙或挪用的客戶", limits: "撥付與運用依契約約定", src: ["trust_digital", "trust_types"] }),
    P("securities_trust", { name: "有價證券信託", cat: "信託", unit: "信託部", purpose: "股票等有價證券交付信託管理，避免失能後無人行使權利",
      fit: "持有上市櫃股票、或規劃股權信託的企業主", limits: "表決權行使方式需在契約中約定", src: ["trust_types"] }),
    P("insurance_trust", { name: "保險金信託", cat: "信託", unit: "信託部", purpose: "保險理賠金進入信託，專款用於遺產稅與家屬生活",
      fit: "已有壽險、身故後需要稅源或擔心受益人一次領走的客戶", limits: "需保險受益人與信託安排一致", src: ["trust_family"] }),
    P("legacy_trust", { name: "傳承信託", cat: "信託", unit: "信託部／私人銀行", purpose: "跨世代財富安排，生前管理、身後依約分配",
      fit: "有多位繼承人、想避免分配爭議的家族", limits: "需與遺囑及特留分一致，建議律師審閱", src: ["trust_family"] }),
    P("rent_trust", { name: "以租養老信託（與台灣金聯合作包租代管）", cat: "信託", unit: "信託部", purpose: "閒置不動產交給包租代管，租金進信託支付安養開銷",
      fit: "有自住以外不動產、想保留房產又需要現金流的客戶", limits: "需不動產可出租；自住宅不適用", src: ["rent"] }),
    P("family_office", { name: "家族辦公室諮詢", cat: "私人銀行", unit: "私人銀行／家族辦公室", purpose: "資產規劃、財富管理、稅務規劃、家族治理、信託與企業服務、慈善公益六大服務",
      fit: "企業主、資產結構複雜、有接班或家族治理需求的高資產客戶", limits: "高資產客戶；外部會計師、律師費用另計", src: ["fo6", "fo_case"] }),
    P("succession", { name: "企業接班與股權架構規劃（閉鎖性公司、股權信託）", cat: "私人銀行", unit: "家族辦公室＋外部律師、會計師", purpose: "讓股權集中、表決權有人行使，創辦人失能時公司不停擺",
      fit: "持有未上市公司股權的創辦人", limits: "涉及公司法與稅法，需專業人員執行", src: ["fo_case", "fo6"] }),
    P("hnw_insurance", { name: "高資產專屬保險商品與保費融資", cat: "保險", unit: "私人銀行（高雄高資產旗艦中心）", purpose: "以保單補足稅源或保障，保費融資讓既有資產配置不必變動",
      fit: "健康狀況許可、需要補足稅源的高資產客戶", limits: "已確診認知退化或重病者不建議新投保；需核保與適合度評估", src: ["hnw"] }),
    P("lombard", { name: "金融資產組合融資（Lombard Lending）", cat: "私人銀行", unit: "私人銀行（高雄高資產旗艦中心）", purpose: "以金融資產為擔保取得資金，不必賣出投資部位",
      fit: "需要短期流動性、資產以投資部位為主的高資產客戶", limits: "需具完全行為能力並通過授信審查；已確診者不適用", src: ["hnw"] }),
    P("funds", { name: "基金（含安養信託內基金交易指示）", cat: "基金", unit: "財富管理部", purpose: "照護資金中長期部分持續投資，對抗照護費上漲",
      fit: "照護年限長、需要資金成長的客戶", limits: "需完成風險屬性評估（KYC）與適合度；已確診者以信託內指示為主", src: ["trust_digital", "wm"] }),
    P("sme_credit", { name: "中小企業營運週轉評估", cat: "企業金融", unit: "企業金融部", purpose: "創辦人失能、接班期間，確認公司授信、印鑑與授權人安排，避免營運資金斷線",
      fit: "本人是公司負責人或連帶保證人的企業主", limits: "依授信審查；需公司董事會配合", src: ["sme"] }),
    P("contact_alert", { name: "大額交易指定聯絡人", cat: "信託", unit: "分行／信託部", purpose: "未放入信託的帳戶出現大額或異常交易時通知聯絡人",
      fit: "所有高齡或已確診客戶", limits: "需客戶同意指定", src: [] }),
    P("tax_referral", { name: "保單與遺產稅檢視（轉介會計師）", cat: "外部專業", unit: "合作會計師", purpose: "檢查保單是否可能被實質課稅、試算遺產稅與稅源",
      fit: "有躉繳、高齡投保或受益人安排可能被質疑的保單", limits: "銀行不提供稅務意見", fee: "會計師另計", src: [] }),
    P("legal_referral", { name: "意定監護與遺囑（轉介律師）", cat: "外部專業", unit: "合作律師", purpose: "指定未來監護人；遺囑安排信託以外的財產", fit: "所有規劃失能前安排的客戶",
      limits: "銀行不提供法律意見", fee: "律師另計", src: [] }),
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
      products: ["funds", "care_trust"], action: health === "early_cognitive" ? "基金直接轉入信託，由信託內交易指示管理" : "完成 KYC 與適合度後，基金轉入信託" });
    if (r.tax && !r.tax.skipped && r.tax.estate_tax > 0) {
      const ins = health === "healthy" ? ["insurance_trust", "hnw_insurance"] : ["insurance_trust"];
      add({ key: "tax", need: "身故後 6 個月內要繳遺產稅，現金不夠就得賣資產", priority: r.tax.gap > 0 ? "高" : "中",
        evidence: `遺產稅估算 ${wan(r.tax.estate_tax)}（保守 ${wan(r.tax.estate_tax_conservative)}），低風險保單可支應 ${wan(r.tax.safe_insurance_cash)}，缺口 ${r.tax.gap ? wan(r.tax.gap) : "0"}`,
        products: ins, action: r.tax.gap ? (health === "healthy" ? `評估期繳壽險補足 ${wan(r.tax.gap)} 稅源` : `信託內預留稅源 ${wan(r.tax.reserve_in_trust)}，不新投保`) : "現有保單放入保險金信託" });
    }
    if (r.tax && r.tax.risky_policies && r.tax.risky_policies.length) add({ key: "policy_risk", need: "部分保單可能被國稅局實質課稅", priority: "高",
      evidence: `${r.tax.risky_policies.length} 張保單符合 3 項以上常見態樣`, products: ["tax_referral"], action: "轉會計師檢視保單，必要時調整受益人或繳費方式" });
    if (equity > 0) {
      add({ key: "succession", need: "創辦人失能時，股權沒人行使、接班停擺", priority: equity / total >= 0.15 ? "高" : "中",
        evidence: `未上市股權 ${wan(equity)}，占總資產 ${Math.round((equity / total) * 100)}%；${c.wishes.business_succession ? `客戶意願：${c.wishes.business_succession}` : "尚無接班安排"}`,
        products: ["succession", "family_office", "securities_trust"], action: "安排家族辦公室諮詢：股權架構、表決權與接班人" });
      add({ key: "company", need: "公司負責人失能，授信與印鑑授權可能卡住", priority: "中",
        evidence: "客戶持有公司股權，可能同時是負責人或連帶保證人（需確認）", products: ["sme_credit"], action: "轉企業金融部確認授信條件、授權人與連帶保證安排" });
    }
    if (re.length > 1 || !r.goals.keep_home) add({ key: "rent", need: "不動產占比高、現金流不足", priority: "低",
      evidence: `不動產 ${re.length} 筆`, products: ["rent_trust"], action: "評估自住以外不動產出租，租金進信託" });
    if (liquid / total < 0.3 && health === "healthy") add({ key: "liquidity", need: "資產集中在不動產與股權，短期流動性不足", priority: "中",
      evidence: `可動用的存款、基金、債券占 ${Math.round((liquid / total) * 100)}%`, products: ["lombard"], action: "評估以金融資產擔保融資，不必賣出部位" });
    if (!c.wishes.voluntary_guardian || !hasDoc("will")) add({ key: "legal", need: c.wishes.voluntary_guardian ? "信託以外的財產沒有遺囑安排" : "沒有指定意定監護人", priority: "中",
      evidence: c.wishes.voluntary_guardian ? "尚未上傳遺囑" : "客戶意願中沒有監護人人選", products: ["legal_referral"], action: "轉介律師" });
    const order = { 高: 0, 中: 1, 低: 2 };
    N.sort((a, b) => order[a.priority] - order[b.priority]);
    N.forEach((n) => (n.unit = n.products[0].unit)); // 主責單位＝第一個服務的承接單位，其餘為協辦
    const units = [...new Set(N.map((n) => n.unit))];
    return { needs: N, units, profile: { total, liquid, equity, liquid_share: liquid / total, hnw: liquid >= 1e8 } };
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
    trust_rate: 0.10, avg_trust: 50000000, trust_fee_rate: 0.003, fund_share: 0.9, fund_fee_rate: 0.005,
    ins_trust_rate: 0.15, avg_insured: 20000000, ins_trust_setup: 5000,
    life_rate: 0.08, avg_premium: 3000000, life_commission: 0.05,
    owner_share: 0.4, fo_rate: 0.10, avg_equity: 50000000, fo_fee: 300000, heirs_per_family: 1.5,
    minutes_saved: 60, hourly_cost: 1000 };
  function roi(x = {}) {
    const a = { ...ROI_DEFAULTS, ...x };
    const served = Math.round(a.clients * a.coverage);
    const n = (r) => Math.round(served * r);
    const trustN = n(a.trust_rate), insN = n(a.ins_trust_rate), lifeN = n(a.life_rate), foN = n(a.owner_share * a.fo_rate);
    const rows = [
      { id: "care_trust", product: "安養信託（含預開型）", unit: "信託部", rate: a.trust_rate, n: trustN, scale: trustN * a.avg_trust, scale_label: "信託資產",
        fee: Math.round(trustN * a.avg_trust * a.trust_fee_rate), kind: "新增", basis: `每戶 ${a.avg_trust / 1e4} 萬 × 管理費 ${a.trust_fee_rate * 100}%／年` },
      { id: "fund_keep", product: "基金轉入信託繼續投資", unit: "財富管理部", rate: a.trust_rate, n: trustN, scale: Math.round(trustN * a.avg_trust * a.fund_share), scale_label: "基金規模",
        fee: Math.round(trustN * a.avg_trust * a.fund_share * a.fund_fee_rate), kind: "保全", basis: `信託內 ${a.fund_share * 100}% 為基金 × ${a.fund_fee_rate * 100}%／年；原本就在華南，不算新增` },
      { id: "ins_trust", product: "保險金信託", unit: "信託部", rate: a.ins_trust_rate, n: insN, scale: insN * a.avg_insured, scale_label: "保險金",
        fee: insN * a.ins_trust_setup, kind: "新增（一次）", basis: `每戶保險金 ${a.avg_insured / 1e4} 萬；簽約費每件 ${a.ins_trust_setup.toLocaleString()} 元` },
      { id: "life", product: "期繳壽險補稅源（限健康客戶）", unit: "財富管理部", rate: a.life_rate, n: lifeN, scale: lifeN * a.avg_premium, scale_label: "年繳保費",
        fee: Math.round(lifeN * a.avg_premium * a.life_commission), kind: "新增（首年）", basis: `每戶年繳 ${a.avg_premium / 1e4} 萬 × 首年佣金 ${a.life_commission * 100}%` },
      { id: "family_office", product: "家族辦公室、接班規劃", unit: "私人銀行", rate: a.owner_share * a.fo_rate, n: foN, scale: foN * a.avg_equity, scale_label: "股權",
        fee: foN * a.fo_fee, kind: "新增", basis: `有公司股權者 ${a.owner_share * 100}% × 轉介 ${a.fo_rate * 100}%；諮詢費每戶 ${a.fo_fee / 1e4} 萬` },
      { id: "sme", product: "企金營運週轉與授權安排", unit: "企業金融部", rate: a.owner_share * a.fo_rate, n: foN, scale: 0, scale_label: "既有授信",
        fee: 0, kind: "保全", basis: "創辦人失能時授信不中斷；不估金額" },
    ];
    const sum = (f) => rows.filter(f).reduce((s, r) => s + r.fee, 0);
    const new_fee = sum((r) => r.kind.startsWith("新增")), kept_fee = sum((r) => r.kind === "保全");
    const accounts = trustN + insN + lifeN + foN;
    const heirs = Math.round(foN * a.heirs_per_family);
    const hours = Math.round((served * a.minutes_saved) / 60);
    return { a, served, cases: trustN, rows, new_fee, kept_fee, kept_aum: rows[1].scale, trust_aum: rows[0].scale, accounts, heirs,
      products_per_client: accounts / served, hours, hour_value: hours * a.hourly_cost,
      new_trust_fee: rows[0].fee + rows[2].fee };
  }
  function scenarios(x = {}) {
    const base = { ...ROI_DEFAULTS, ...x };
    const k = (m, cov) => roi({ ...base, coverage: cov, trust_rate: base.trust_rate * m, ins_trust_rate: base.ins_trust_rate * m, life_rate: base.life_rate * m, fo_rate: base.fo_rate * m });
    return { low: k(0.5, Math.max(base.coverage - 0.1, 0)), base: roi(base), high: k(1.5, Math.min(base.coverage + 0.1, 1)) };
  }

  const api = { SRC, PRODUCTS, byId, match, lifeEvents, roi, scenarios, ROI_DEFAULTS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBProducts = api;
})(typeof window !== "undefined" ? window : globalThis);
