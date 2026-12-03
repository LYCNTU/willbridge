/* WillBridge V3 — 華南金融商品資料庫（85 項：基金 53、保險 17、信託 15）
 *
 * 來源：public/data/hncb-catalog.json（由 data/products/WillBridge_HNCB_金融商品資料庫.xlsx 匯出；
 *       更新方式見 scripts/validate_catalog.py 與 README「商品資料庫」一節）
 *
 * 原則（與 prompts/product-matching.md 一致）：
 *  - 保留原始中文欄位（raw），另外產生標準化欄位（canonical）。
 *  - 不知道 ≠ 0、不知道 ≠ 符合：缺少資料的欄位為 null，並列入 missingInformation。
 *  - 未確認現行銷售／受理的商品，最多只能是 pending_verification。
 *  - 兩階段媒合：硬性條件（KYC 風險等級、用途標籤、幣別、年齡、家庭條件）先篩 → 通過者才計分比較。
 *  - 媒合分數是 Demo 規則（RULES.scoring），不是銀行正式核准的適合度制度。
 */
(function (root) {
  "use strict";

  const RULES = {
    version: "catalog-rules-2026-12-04",
    // KYC 風險屬性 → 可承作的最高商品風險等級（台灣常見對照：保守 RR1 … 積極 RR5）
    kycMaxRR: { 1: 1, 2: 2, 3: 3, 4: 4, 5: 5 },
    // 外幣商品占金融資產上限（validatePlan 幣別集中檢查）
    maxForeignShare: 0.3,
    // 基金「Agent用途（設計標籤）」→ 可用的資金桶
    fundTag: [
      { re: /短期流動性/, buckets: ["cash"], label: "短期流動性（非存款、非保本）" },
      { re: /中期固定收益/, buckets: ["income"], label: "中期固定收益" },
      { re: /中長期分散配置/, buckets: ["growth"], label: "中長期分散配置（含股票／高收益債曝險）" },
      { re: /長期成長/, buckets: ["growth"], label: "長期成長（不可用於短期照護支出）" },
      { re: /信用風險部位/, buckets: ["growth"], label: "信用風險部位（不可視為照護準備金）" },
    ],
    // 保險類型 → 需求
    insuranceType: { "分紅終身壽險": ["legacy"], "利率變動型終身壽險": ["legacy"], "小額終身壽險": ["legacy"], "投資型壽險": ["legacy"], "投資型年金": ["retirement_income"], "癌症健康險": ["cancer"], "醫療終身險": ["medical"] },
    // 信託內部 ID → 需求（依「類別／Agent用途」人工對照，2026-12-04）
    trustNeeds: {
      "T-001": ["care_payment", "pre_arrangement", "legacy"], "T-002": ["retirement"], "T-003": ["dependent_care"], "T-004": ["pre_arrangement"],
      "T-005": ["care_payment", "retirement"], "T-006": ["child_support"], "T-007": ["insurance_proceeds"], "T-008": ["real_estate_transaction"],
      "T-009": ["employee_benefit"], "T-010": ["charity"], "T-011": ["real_estate_development"], "T-012": ["securities"],
      "T-013": ["care_payment"], "T-014": ["investment_channel"], "T-015": ["legacy"],
    },
    unavailableEvidence: /停售|下架|暫停受理|不受理|已清算|合併消滅/,
    scoring: { purposeFit: 30, rrKnown: 10, ccyKnown: 5, feeKnown: 10, detailObtained: 10, lowCost: 15, twd: 10, saleEvidence: 5, size: 5 },
  };
  const NEED_LABEL = { cash: "短期流動性", income: "中期收益", growth: "長期成長", medical: "醫療保障", cancer: "癌症保障", ltc: "長期照護保障", legacy: "身故保障／傳承", retirement_income: "退休收入",
    care_payment: "照護支付", pre_arrangement: "失能前預先安排", insurance_proceeds: "保險金管理", securities: "有價證券傳承", dependent_care: "身心障礙家屬照護", retirement: "退休資金", child_support: "子女教養" };
  const STATUS_LABEL = { eligible_candidate: "初步符合（候選）", pending_verification: "待人工確認", ineligible: "不符合", unavailable: "無法提供" };

  /* ---------------- 標準化 ---------------- */
  const isNum = (x) => typeof x === "number" && isFinite(x);
  function pct(x, notes, field) {
    // 目錄中的費率以「小數」表示（0.03 = 3%）；若出現 >1 的值視為百分數並換算，留下紀錄
    if (x == null || x === "") return null;
    let v = typeof x === "string" ? parseFloat(x.replace(/[%％\s]/g, "")) : x;
    if (!isNum(v)) { notes.push(`${field}：無法辨識「${x}」→ 視為未知`); return null; }
    if (v > 1) { notes.push(`${field}：${v} 視為百分數換算為 ${+(v / 100).toFixed(5)}`); v = v / 100; }
    return +v.toFixed(6);
  }
  const date = (s) => (s && /^\d{4}-\d{2}-\d{2}/.test(s) ? s.slice(0, 10) : null);
  const rrNum = (s) => { const m = /RR\s*([1-5])/i.exec(s || ""); return m ? +m[1] : null; };

  function normFund(r) {
    const notes = [], miss = [];
    const tagRaw = r["Agent用途（設計標籤）"] || "";
    const tag = RULES.fundTag.find((t) => t.re.test(tagRaw));
    const rr = rrNum(r.RR);
    const ccy = r["計價幣別"] || null;
    const fees = { subscription: pct(r["申購費率（公示）"], notes, "申購費率"), management: pct(r["最高管理年費"], notes, "管理費"), custody: pct(r["保管費率"], notes, "保管費") };
    if (rr == null) miss.push("風險等級（RR）");
    if (!ccy) miss.push("計價幣別");
    if (fees.subscription == null) miss.push("申購手續費率");
    if (fees.management == null) miss.push("經理費率");
    const evidence = r["受理狀態證據"] || "";
    miss.push("現行銷售／受理狀態（" + (evidence || "無資料") + "）");
    return {
      productId: "F-" + r["基金代號"], code: r["基金代號"], category: "fund", productName: r["基金名稱（簡稱；警語另列）"], provider: r["基金公司"],
      type: r["基金類型"], domicile: r["境內外"], currency: ccy, riskLevel: rr, buckets: tag ? tag.buckets : [], purposeTag: tagRaw, purposeLabel: tag ? tag.label : "未分類",
      fees, redemptionRule: r["贖回費規則"] || null, region: r["投資區域"] || null, summary: r["投資標的摘要"] || null,
      nav: isNum(r["淨值"]) ? r["淨值"] : null, navDate: date(r["淨值日期"]), aum: isNum(r["規模（億元）"]) ? r["規模（億元）"] : null, inception: date(r["成立日期"]),
      saleEvidence: evidence, saleVerified: false, unavailable: RULES.unavailableEvidence.test(evidence), dataCompleteness: r["資料完整度"] || null,
      warning: r["風險警語（摘要）"] || null, sourceURL: r["詳情／主要來源URL"] || r["總表／輔助來源"] || null, sourceDate: date(r["查詢日期"]),
      missingInformation: miss, normalizationNotes: notes, raw: r,
    };
  }
  function normInsurance(r) {
    const type = r["保險類型"] || "", miss = [], notes = [];
    for (const [k, label] of [["最低投保年齡", "最低投保年齡"], ["最高投保年齡", "最高投保年齡"], ["保費", "保費"], ["保額／給付", "保額與給付"], ["等待期", "等待期"], ["除外責任", "除外責任"], ["核保限制", "核保限制"]]) if (r[k] == null) miss.push(label);
    if (!r["幣別"]) miss.push("幣別");
    miss.push("現行銷售狀態（" + (r["資料狀態"] || "無資料") + "）");
    const m = /至\s*(\d{2,3})\s*歲/.exec(r["保障期間（非投保年齡）"] || "");
    return {
      productId: r["內部ID"], category: "insurance", productName: r["商品名稱"], provider: r["承保公司"], type, currency: r["幣別"] || null,
      needs: RULES.insuranceType[type] || [], purposeTag: r["Agent用途（設計標籤）"] || "", payTerm: r["繳費類別"] || null,
      coverageEnd: r["保障期間（非投保年齡）"] || null, coverageEndAge: m ? +m[1] : null, minAge: isNum(r["最低投保年齡"]) ? r["最低投保年齡"] : null, maxAge: isNum(r["最高投保年齡"]) ? r["最高投保年齡"] : null,
      premium: r["保費"] == null ? null : r["保費"], benefit: r["保額／給付"] || null, waitingPeriod: r["等待期"] || null, exclusions: r["除外責任"] || null, underwriting: r["核保限制"] || null,
      investmentLinked: /投資型/.test(type), channel: r["通路角色"] || null, saleEvidence: r["資料狀態"] || "", saleVerified: false, unavailable: RULES.unavailableEvidence.test(r["資料狀態"] || ""),
      limitation: r["使用限制"] || null, sourceURL: r["官方來源URL"] || null, sourceDate: date(r["查詢日期"]), missingInformation: miss, normalizationNotes: notes, raw: r,
    };
  }
  function normTrust(r) {
    const notes = [], miss = [];
    const fees = { setup: isNum(r["簽約金（TWD）"]) ? r["簽約金（TWD）"] : null, annualRate: pct(r["管理年費率"], notes, "管理年費率"), monthlyMin: isNum(r["每月最低費（TWD）"]) ? r["每月最低費（TWD）"] : null };
    if (fees.setup == null) miss.push("簽約金"); if (fees.annualRate == null) miss.push("管理年費率"); if (fees.monthlyMin == null) miss.push("每月最低管理費");
    if (!r["承作門檻"]) miss.push("承作門檻");
    miss.push("契約條件、啟動方式與現行費率（" + (r["使用限制"] || "待確認") + "）");
    return {
      productId: r["內部ID"], category: "trust", productName: r["信託商品／服務"], provider: r["受託銀行"], type: r["類別"], needs: RULES.trustNeeds[r["內部ID"]] || [],
      purposeTag: r["Agent用途（設計標籤）"] || "", assets: r["信託財產"] || null, threshold: r["承作門檻"] || null, fees, feeNote: r["費用說明"] || null, mechanism: r["服務機制摘要"] || null,
      saleEvidence: r["使用限制"] || "", saleVerified: false, unavailable: false, limitation: r["使用限制"] || null,
      sourceURL: r["主要來源URL"] || null, feeSourceURL: r["費率來源URL"] || null, sourceDate: date(r["查詢日期"]), currency: "TWD", missingInformation: miss, normalizationNotes: notes, raw: r,
    };
  }

  function build(json) {
    const funds = (json.funds || []).map(normFund), insurance = (json.insurance || []).map(normInsurance), trusts = (json.trusts || []).map(normTrust);
    const all = [...funds, ...insurance, ...trusts];
    const byId = Object.fromEntries(all.map((p) => [p.productId, p]));
    const dup = all.length - Object.keys(byId).length;
    return { asOf: json.as_of || null, scope: json.scope || "", funds, insurance, trusts, all, byId,
      stats: { funds: funds.length, insurance: insurance.length, trusts: trusts.length, total: all.length, duplicateIds: dup, saleVerified: all.filter((p) => p.saleVerified).length } };
  }
  async function load(fetcher) {
    const txt = await fetcher("data/hncb-catalog.json");
    return build(typeof txt === "string" ? JSON.parse(txt) : txt);
  }

  /* ---------------- 第一階段：硬性條件 ---------------- */
  // ctx: { client, profile }；回傳 { status, hardFails[], pendingReasons[] }
  function assess(p, purpose, ctx) {
    const client = ctx.client || {}, goals = client.goals || {}, fam = client.family || {};
    const kyc = goals.riskTolerance || 3, maxRR = RULES.kycMaxRR[kyc] || 3, age = client.age;
    const dx = ((ctx.profile && ctx.profile.medicalHistory) || []).map((d) => d.code);
    const fails = [], pend = [];
    if (p.unavailable) return { status: "unavailable", hardFails: ["資料顯示停售或不受理：" + p.saleEvidence], pendingReasons: [] };
    if (p.category === "fund") {
      if (!["cash", "income", "growth"].includes(purpose)) fails.push(`基金不適用於「${NEED_LABEL[purpose] || purpose}」需求`);
      else if (!p.buckets.includes(purpose)) fails.push(`用途標籤「${p.purposeTag || "無"}」不適合${NEED_LABEL[purpose]}資金`);
      if (p.riskLevel != null && p.riskLevel > maxRR) fails.push(`風險等級 RR${p.riskLevel} 高於客戶 KYC 上限 RR${maxRR}（風險屬性 ${kyc}）`);
      if (purpose === "cash" && p.currency && p.currency !== "TWD") fails.push(`短期支出資金不宜承擔匯率風險（${p.currency} 計價）`);
      if (p.riskLevel == null) pend.push("風險等級（RR）未知，無法確認是否符合 KYC");
      if (!p.currency) pend.push("計價幣別未知");
      if (p.fees.subscription == null || p.fees.management == null) pend.push("費率未取得，成本無法試算");
      if (p.currency && p.currency !== "TWD") pend.push(`${p.currency} 計價：有匯率風險，需納入幣別集中檢查`);
    } else if (p.category === "insurance") {
      if (!p.needs.includes(purpose)) fails.push(`保險類型「${p.type}」不對應「${NEED_LABEL[purpose] || purpose}」需求`);
      if (age && p.coverageEndAge && age >= p.coverageEndAge) fails.push(`客戶 ${age} 歲已達保障期間上限（${p.coverageEnd}）`);
      if (p.minAge != null && age < p.minAge) fails.push(`未達最低投保年齡 ${p.minAge}`);
      if (p.maxAge != null && age > p.maxAge) fails.push(`超過最高投保年齡 ${p.maxAge}`);
      if (p.minAge == null || p.maxAge == null) pend.push("投保年齡範圍未取得");
      pend.push("核保條件、保費與給付內容未取得，不能判定可投保或試算理賠");
      if (dx.length) pend.push(`已有病史（${dx.join("、")}）：可能拒保、加費或除外，需保險公司核保`);
      if (p.investmentLinked) pend.push("投資型保險：需確認連結標的風險等級與 KYC");
      if (dx.some((c) => ["mci", "dementia"].includes(c))) pend.push("有認知相關紀錄：投保與契約行為需先確認意思能力");
    } else if (p.category === "trust") {
      if (!p.needs.includes(purpose)) fails.push(`信託類別「${p.type}」不對應「${NEED_LABEL[purpose] || purpose}」需求`);
      if (purpose === "dependent_care" && !(fam.disabledDependents > 0)) fails.push("客戶沒有身心障礙家屬資料");
      if (p.productId === "T-013") pend.push("需持有符合條件的基富通基金資產（移轉條件待核）");
      if (dx.some((c) => ["mci", "dementia"].includes(c))) pend.push("有認知相關紀錄：簽約前需醫師評估意思能力");
      pend.push("契約條件、啟動方式與現行費率待人工確認");
    }
    if (!p.saleVerified) pend.push("現行銷售／受理狀態未確認");
    const status = fails.length ? "ineligible" : pend.length ? "pending_verification" : "eligible_candidate";
    return { status, hardFails: fails, pendingReasons: [...new Set(pend)] };
  }

  /* ---------------- 第二階段：Demo 計分（僅比較通過硬性條件者） ---------------- */
  function score(p, purpose) {
    const W = RULES.scoring; let s = 0; const why = [];
    if (p.category === "fund") {
      if (p.buckets[0] === purpose) { s += W.purposeFit; why.push(`用途標籤符合${NEED_LABEL[purpose]}`); }
      if (p.riskLevel != null) s += W.rrKnown;
      if (p.currency) s += W.ccyKnown;
      if (p.fees.subscription != null && p.fees.management != null) {
        s += W.feeKnown;
        const annual = p.fees.subscription / 3 + p.fees.management + (p.fees.custody || 0);
        const c = Math.round(W.lowCost * Math.max(0, 1 - annual / 0.03)); s += c; if (c >= W.lowCost / 2) why.push(`費用較低（年化約 ${(annual * 100).toFixed(2)}%，申購費攤 3 年）`);
      }
      if (/詳情已取得/.test(p.dataCompleteness || "")) { s += W.detailObtained; why.push("已取得基金詳情頁資料"); }
      if (p.currency === "TWD") { s += W.twd; why.push("新臺幣計價，無匯率風險"); }
      if (/○/.test(p.saleEvidence) || /申購入口/.test(p.saleEvidence)) s += W.saleEvidence;
      if (p.aum != null && p.aum >= 10) { s += W.size; why.push(`規模 ${p.aum} 億元`); }
    } else if (p.category === "trust") {
      s += W.purposeFit; why.push(`信託類別「${p.type}」對應${NEED_LABEL[purpose] || purpose}`);
      if (p.fees.setup != null) { s += W.feeKnown + W.lowCost; why.push("費率有公會標準契約資料"); }
      if (p.provider === "華南商業銀行") s += W.saleEvidence;
    } else {
      s += W.purposeFit; why.push(`保險類型「${p.type}」對應${NEED_LABEL[purpose] || purpose}`);
      if (p.currency === "TWD") { s += W.twd; why.push("新臺幣計價"); }
      if (p.coverageEndAge) s += W.detailObtained;
    }
    return { score: s, scoreReasons: why };
  }

  function searchPool(cat, pool, purpose, ctx, maxResults) {
    const rows = pool.map((p) => { const a = assess(p, purpose, ctx); return { p, ...a, ...(a.status === "ineligible" || a.status === "unavailable" ? { score: 0, scoreReasons: [] } : score(p, purpose)) }; });
    const ok = rows.filter((r) => r.status === "eligible_candidate" || r.status === "pending_verification").sort((a, b) => b.score - a.score || a.p.productId.localeCompare(b.p.productId));
    const bad = rows.filter((r) => r.status === "ineligible" || r.status === "unavailable");
    const reasons = {};
    for (const r of bad) for (const f of r.hardFails) { const k = f.replace(/「[^」]*」/g, "「…」").replace(/RR\d/g, "RR?").replace(/\d+ 歲/g, "N 歲"); reasons[k] = (reasons[k] || 0) + 1; }
    return { category: cat, purpose, purposeLabel: NEED_LABEL[purpose] || purpose, searched: pool.length, candidates: ok.slice(0, maxResults || 5), candidateCount: ok.length,
      ineligibleCount: bad.length, ineligibleReasons: reasons, ineligibleSamples: bad.slice(0, 3),
      noMatch: ok.length === 0 ? `目前資料庫無符合條件的${cat === "fund" ? "基金" : cat === "insurance" ? "保險" : "信託"}商品（${NEED_LABEL[purpose] || purpose}）` : null };
  }
  const searchFunds = (C, bucket, ctx, n) => searchPool("fund", C.funds, bucket, ctx, n);
  const searchInsurance = (C, need, ctx, n) => searchPool("insurance", C.insurance, need, ctx, n);
  const searchTrusts = (C, need, ctx, n) => searchPool("trust", C.trusts, need, ctx, n || 6);

  /* ---------------- 成本（未知 → null，不當作 0） ---------------- */
  function cost(p, amount) {
    const a = isNum(amount) ? amount : null;
    if (p.category === "fund") {
      const f = p.fees, known = f.subscription != null && f.management != null;
      return { productId: p.productId, amount: a, oneTime: a != null && f.subscription != null ? Math.round(a * f.subscription) : null,
        annual: a != null && f.management != null ? Math.round(a * (f.management + (f.custody || 0))) : null,
        basis: known ? `申購 ${(f.subscription * 100).toFixed(2)}%（公示上限，實際依通路優惠）＋經理費 ${(f.management * 100).toFixed(2)}%${f.custody != null ? `＋保管費 ${(f.custody * 100).toFixed(2)}%` : ""}／年` : "費率未取得：成本未知（不是 0）",
        unknown: !known };
    }
    if (p.category === "trust") {
      const f = p.fees, known = f.setup != null && f.annualRate != null;
      return { productId: p.productId, amount: a, oneTime: known ? f.setup : null, annual: known && a != null ? Math.round(Math.max(a * f.annualRate, (f.monthlyMin || 0) * 12)) : null,
        basis: known ? `簽約金 ${f.setup.toLocaleString()} 元＋管理費 ${(f.annualRate * 100).toFixed(1)}%／年（每月最低 ${(f.monthlyMin || 0).toLocaleString()} 元；公會標準契約，現行費率待確認）` : "費率未取得：成本未知（不是 0）", unknown: !known };
    }
    return { productId: p.productId, amount: a, oneTime: null, annual: null, basis: "保費未取得：需保險公司依年齡與核保試算", unknown: true };
  }

  // 給模型／報告用的精簡描述
  function brief(p, extra) {
    const o = { productId: p.productId, category: p.category, productName: p.productName, provider: p.provider, currency: p.currency };
    if (p.category === "fund") Object.assign(o, { riskLevel: p.riskLevel != null ? "RR" + p.riskLevel : "未知", purposeTag: p.purposeTag, subscriptionFee: p.fees.subscription, managementFee: p.fees.management });
    if (p.category === "insurance") Object.assign(o, { type: p.type, coverage: p.coverageEnd, purposeTag: p.purposeTag });
    if (p.category === "trust") Object.assign(o, { type: p.type, purposeTag: p.purposeTag, setupFee: p.fees.setup, annualFeeRate: p.fees.annualRate });
    return Object.assign(o, extra || {});
  }

  const api = { RULES, NEED_LABEL, STATUS_LABEL, build, load, assess, score, searchFunds, searchInsurance, searchTrusts, cost, brief, normFund, normInsurance, normTrust };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBCatalog = api;
})(typeof window !== "undefined" ? window : globalThis);
