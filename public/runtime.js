/* WillBridge V3 — Agent 工具執行層（瀏覽器端）＋ 統一 Agent Run State
 *
 * 架構：
 *   瀏覽器（本檔） ──messages──▶ /api/plan（後端載入 prompts/ 的 System Prompt＋tools.json，呼叫一次 Bedrock Converse）
 *                  ◀─assistant 訊息（text＋toolUse）──
 *   本檔依 toolUse 的名稱與參數「實際執行」工具（WBHealth 健康／財務引擎＋WBCatalog 商品資料庫），
 *   把結果以 toolResult 回傳，直到模型呼叫 generateReport 或達到回合上限。
 *
 * - 所有數字都由工具計算；模型只決定「呼叫哪個工具、帶什麼參數、如何解讀」。
 * - 每次呼叫都記錄在 state.log（by: "ai" | "rule"），報告的執行紀錄就是這份真實紀錄。
 * - Bedrock 無法使用時，可改用規則式 Orchestrator（runRule）驅動「同一組工具」，畫面會清楚標示，不假裝是 AI。
 * - 七個頁面共用同一份 state；輸入改變時 inputHash 不同 → 舊結果失效。
 */
(function (root) {
  "use strict";
  const H = root.WBHealth || (typeof require === "function" ? require("./health.js") : null);
  const CAT = root.WBCatalog || (typeof require === "function" ? require("./catalog.js") : null);

  const wan = (x) => (x == null || !isFinite(x) ? null : Math.round(x / 1e4));
  const pct = (x) => (x == null ? null : Math.round(x * 1000) / 10);
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
  const SCEN = ["A", "B", "C", "D", "E", "F", "G", "H"];

  /* ---------------- Run State ---------------- */
  function hashInput(input) {
    const s = JSON.stringify({ c: input.client, d: (input.docs || []).map((d) => [d.name, d.kind, (d.content || "").length, (d.content || "").slice(0, 200)]), m: input.manual, i: input.icope, x: input.diagnoses, o: input.costOpts });
    let h = 2166136261; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return (h >>> 0).toString(16);
  }
  function createRun(input, catalog, opts = {}) {
    const id = "run-" + new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14) + "-" + Math.random().toString(36).slice(2, 6);
    return { runId: id, status: "pending", mode: opts.mode || "ai", createdAt: new Date().toISOString(), updatedAt: null, inputHash: hashInput(input), version: 0,
      promptVersion: null, model: null, usage: { inputTokens: 0, outputTokens: 0 }, turns: 0, aiError: null,
      input: clone(input), catalog, ctx: freshCtx(), log: [], decisions: [], messages: [], report: null };
  }
  function freshCtx() {
    return { parsedReport: null, parsedBank: null, profile: null, risks: null, completeness: null, questions: [], scenarioSet: null, costs: {}, costLevel: {}, cashflows: {}, mc: {}, liquidity: {},
      currentAlloc: null, optimized: null, activeAlloc: null, activeAllocKind: null, extras: {}, cfStamp: 0, planning: null, withdrawal: null, insGap: null, searches: [], selections: [],
      homeEquity: null, trust: null, estate: null, spending: null, validations: [], numbers: [], reportRejected: 0 };
  }
  const isStale = (state, input) => state && state.inputHash !== hashInput(input);

  /* ---------------- 工具實作 ---------------- */
  class ToolError extends Error {}
  const need = (cond, msg) => { if (!cond) throw new ToolError(msg); };
  const client = (st) => st.input.client;
  const scIds = (c) => (c.scenarioSet ? c.scenarioSet.selected : []);
  const checkSc = (c, id) => { need(SCEN.includes(id), `未知情境代碼 ${id}`); need(c.scenarioSet, "先呼叫 generateLifeScenarios"); need(scIds(c).includes(id), `情境 ${id} 不在已選情境（${scIds(c).join("、")}）中；如需分析請先用 generateLifeScenarios include 加入`); };
  const levelKey = (l) => (l === "low" ? "lowEstimate" : l === "high" ? "highEstimate" : "baseEstimate");
  const docsOf = (st, kinds) => (st.input.docs || []).filter((d) => kinds.includes(d.kind));
  function docModel(res) {
    return { documents: res.documents.length, parsedOk: res.parsedCount, failed: res.failed,
      extracted: res.documents.filter((d) => !d.error).map((d) => ({ name: d.name, values: (d.records || []).map((r) => `${r.key}=${r.value}${r.unit ? " " + r.unit : ""}${r.date ? " @" + r.date : ""}${r.status && !["ok", "manual"].includes(r.status) ? " [" + r.status + "]" : ""}`),
        diagnoses: (d.diagnoses || []).map((x) => x.label || x.code), icope: d.icope && Object.keys(d.icope).length ? d.icope : undefined, warnings: (d.warnings || []).slice(0, 3) })) };
  }
  function planningOf(c) {
    const ids = Object.keys(c.cashflows); if (!ids.length) return null;
    return ids.reduce((a, b) => (c.cashflows[b].endLiquid < c.cashflows[a].endLiquid ? b : a));
  }
  function candModel(r) {
    return CAT.brief(r.p, { eligibilityStatus: r.status, score: r.score, scoreReasons: r.scoreReasons, pendingReasons: r.pendingReasons.slice(0, 4) });
  }

  const TOOLS = {
    parseHealthPDF(st) {
      const docs = docsOf(st, ["pdf", "text"]);
      if (!docs.length) { st.ctx.parsedReport = { documents: [], parsedCount: 0, failed: [] }; return { model: { documents: 0, note: "沒有健檢報告文件（PDF／文字檔）" }, summary: "沒有健檢報告文件" }; }
      const res = H.parseHealthDocuments(docs.map((d) => ({ ...d, kind: "text" })));
      st.ctx.parsedReport = res;
      return { model: docModel(res), summary: `解析 ${res.parsedCount}/${docs.length} 份健檢報告，${res.documents.reduce((s, d) => s + (d.records || []).length, 0)} 筆數值` + (res.failed.length ? `；失敗 ${res.failed.map((f) => f.name).join("、")}` : "") };
    },
    importHealthBank(st) {
      const docs = docsOf(st, ["json", "xml"]);
      if (!docs.length) { st.ctx.parsedBank = { documents: [], parsedCount: 0, failed: [] }; return { model: { documents: 0, note: "沒有健康存摺檔案" }, summary: "沒有健康存摺檔案" }; }
      const res = H.parseHealthDocuments(docs);
      st.ctx.parsedBank = res;
      return { model: { ...docModel(res), formatNote: "健康存摺格式為 WillBridge 模擬格式（WB-MHB-DEMO-1），不是政府正式介面" }, summary: `匯入 ${res.parsedCount}/${docs.length} 份健康存摺（模擬格式），${res.documents.reduce((s, d) => s + (d.records || []).length, 0)} 筆數值、${res.documents.reduce((s, d) => s + (d.diagnoses || []).length, 0)} 筆病史` };
    },
    buildHealthProfile(st) {
      const c = st.ctx, inp = st.input;
      need(!docsOf(st, ["pdf", "text"]).length || c.parsedReport, "有健檢報告尚未解析：先呼叫 parseHealthPDF");
      need(!docsOf(st, ["json", "xml"]).length || c.parsedBank, "有健康存摺檔案尚未匯入：先呼叫 importHealthBank");
      const parsed = [...((c.parsedReport || {}).documents || []), ...((c.parsedBank || {}).documents || [])].filter((d) => !d.error);
      const cl = client(st);
      c.profile = H.buildHealthProfile({ person: { age: cl.age, sex: cl.sex }, parsed, manual: inp.manual, icope: inp.icope, diagnoses: inp.diagnoses, lifestyle: inp.lifestyle, familyHistory: inp.familyHistory });
      const p = c.profile, F = H.FIELDS;
      const known = Object.entries(p.fields).filter(([, v]) => v).map(([k, v]) => `${F[k] ? F[k].label : k}=${v.value}${v.unit ? " " + v.unit : ""}（${v.source}${v.date ? "，" + v.date : ""}${v.trend ? `；趨勢 ${v.trend.from}→${v.trend.to}` : ""}${v.status === "conflict" ? "；有衝突" : ""}）`);
      return { model: { age: p.person.age, sex: p.person.sex, knownFields: known, medicalHistory: p.medicalHistory.map((d) => `${d.label || d.code}（${d.source || "文件"}）`), icope: p.icope, lifestyle: p.lifestyle,
        confirmations: p.confirmations, sources: p.sources.map((s) => `${s.name}：${s.records} 筆${s.error ? "（" + s.error + "）" : ""}`) },
        summary: `已知 ${p.knownFieldCount} 項數值、${p.medicalHistory.length} 項病史；待確認 ${p.confirmations.length} 項` };
    },
    assessHealthRisks(st) {
      const c = st.ctx; need(c.profile, "先呼叫 buildHealthProfile");
      c.risks = H.assessHealthRisks(c.profile);
      c.completeness = H.checkDataCompleteness(client(st), c.profile, c.risks);
      const hi = c.risks.filter((r) => H.PRI[r.planningPriority] >= 2);
      return { model: { risks: c.risks.map((r) => ({ riskId: r.riskId, category: r.riskCategory, planningPriority: r.planningPriority, riskFactors: r.riskFactors, missingInformation: r.missingInformation })),
        completeness: { canProceed: c.completeness.canProceed, blockingMissing: c.completeness.blocking, suggestions: c.completeness.requests.slice(0, 8) }, note: "planningPriority 是財務規劃優先度，不是醫療診斷" },
        summary: hi.length ? hi.map((r) => `${r.riskCategory}：${H.PRI_LABEL[r.planningPriority]}`).join("、") : "沒有達「中」以上的規劃風險" };
    },
    requestMissingInfo(st, a) {
      const c = st.ctx; const qs = (a.questions || []).map(String).filter(Boolean).slice(0, 10);
      need(qs.length, "questions 不可為空");
      c.questions.push(...qs.map((q) => ({ q, blocking: !!a.blocking })));
      if (a.blocking) st.status = "needs_input";
      return { model: { recorded: qs.length, blocking: !!a.blocking, note: a.blocking ? "任務暫停，等待理專補齊資料後重新執行" : "已列入待確認事項，繼續規劃" }, summary: `${a.blocking ? "暫停並" : ""}請理專補充：${qs.join("；")}` };
    },
    generateLifeScenarios(st, a) {
      const c = st.ctx, cl = client(st); need(c.risks, "先呼叫 assessHealthRisks");
      need(c.completeness.canProceed, `缺少必要資料（${c.completeness.blocking.join("、")}），請呼叫 requestMissingInfo（blocking=true）`);
      const set = H.generateLifeScenarios(c.profile, c.risks, cl), adj = [];
      for (const id of a.include || []) if (SCEN.includes(id) && !set.selected.includes(id)) { set.selected.push(id); set.why.push({ scenarioId: id, reason: `AI 加入：${a.reason || "未說明"}`, triggeringRiskFactors: [], byAI: true }); adj.push(`加入 ${id}`); }
      for (const id of a.exclude || []) if (id !== "A" && set.selected.includes(id)) { set.selected = set.selected.filter((x) => x !== id); set.skipped.push({ scenarioId: id, reason: `AI 排除：${a.reason || "未說明"}`, byAI: true }); adj.push(`排除 ${id}`); }
      set.selected.sort((x, y) => SCEN.indexOf(x) - SCEN.indexOf(y));
      set.scenarios = set.selected.map((id) => H.makeScenario(id, set, cl));
      set.aiAdjustments = adj; set.aiReason = a.reason || null;
      Object.assign(c, { scenarioSet: set, costs: {}, costLevel: {}, cashflows: {}, mc: {}, liquidity: {}, planning: null });
      return { model: { selected: set.scenarios.map((s) => ({ scenarioId: s.scenarioId, name: s.scenarioName, reason: (set.why.find((w) => w.scenarioId === s.scenarioId) || {}).reason, triggeringRiskFactors: s.triggeringRiskFactors, careMode: ["D", "E", "G"].includes(s.scenarioId) ? s.longTermCareMode : undefined, assumptions: s.planningAssumptions })),
        skipped: set.skipped, aiAdjustments: adj }, summary: `情境 ${set.selected.map((id) => id + " " + H.SC_NAME[id]).join("、")}${adj.length ? "（AI 調整：" + adj.join("、") + "）" : ""}` };
    },
    estimateMedicalCosts(st, a) { return costTool(st, a, "medical"); },
    estimateCareCosts(st, a) { return costTool(st, a, "care"); },
    calculateCashflow(st, a) {
      const c = st.ctx, cl = client(st); need(c.scenarioSet, "先呼叫 generateLifeScenarios");
      const miss = scIds(c).filter((id) => !c.costs[id]); need(!miss.length, `以下情境尚未估算費用：${miss.join("、")}（先呼叫 estimateMedicalCosts 或 estimateCareCosts）`);
      const kind = a.allocation === "optimized" ? "optimized" : "current";
      if (kind === "optimized") need(c.optimized, "尚未有最佳化配置：先呼叫 optimizeAssetAllocation");
      const alloc = kind === "optimized" ? c.optimized : H.currentAllocation(cl);
      const extras = {};
      if (a.includeHomeEquity) { need(c.homeEquity, "先呼叫 evaluateHomeEquity"); need(c.homeEquity.available, `安養房貸不可行：${c.homeEquity.reason}`); extras.homeEquity = c.homeEquity; }
      const lf = a.livingFactor == null ? 1 : +a.livingFactor; need(lf > 0.3 && lf <= 1.5, "livingFactor 必須介於 0.3–1.5"); if (lf !== 1) extras.livingFactor = lf;
      if (!c.currentAlloc) c.currentAlloc = H.currentAllocation(cl);
      c.cashflows = {}; c.mc = {}; c.liquidity = {};
      for (const id of scIds(c)) c.cashflows[id] = H.calculateLifetimeCashflow(cl, c.costs[id], alloc, extras);
      Object.assign(c, { activeAlloc: alloc, activeAllocKind: kind, extras, cfStamp: c.cfStamp + 1, planning: planningOf(c) });
      const rows = scIds(c).map((id) => { const f = c.cashflows[id]; return { scenarioId: id, totalNeedPV: f.totalNeedPV, fundingGapPV: f.fundingGapPV, depletedAge: f.depletedAge, endLiquid: f.endLiquid, minAssets: f.minAssets, liquidityRequirement: f.liquidityRequirement, horizonAge: f.horizonAge }; });
      return { model: { allocation: kind, expectedReturn: alloc.mu, weights: { cash: pct(alloc.weights.cash), income: pct(alloc.weights.income), growth: pct(alloc.weights.growth) }, homeEquityIncluded: !!extras.homeEquity, livingFactor: lf,
        scenarios: rows, planningScenario: c.planning, note: "planningScenario＝期末流動資產最低的情境；金額單位：元；費用已含醫療通膨" },
        summary: `${kind === "optimized" ? "最佳化" : "目前"}配置（報酬 ${(alloc.mu * 100).toFixed(1)}%）${extras.homeEquity ? "＋安養房貸" : ""}${lf !== 1 ? `、生活費 ×${lf}` : ""}：最吃緊 ${c.planning}（期末 ${wan(c.cashflows[c.planning].endLiquid).toLocaleString()} 萬${c.cashflows[c.planning].depletedAge ? `，${c.cashflows[c.planning].depletedAge} 歲耗盡` : ""}）` };
    },
    runMonteCarlo(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.cashflows[a.scenarioId], "先呼叫 calculateCashflow");
      const mc = H.runMonteCarloSimulation(client(st), c.cashflows[a.scenarioId], c.activeAlloc, { sims: 1000 });
      c.mc[a.scenarioId] = { ...mc, cfStamp: c.cfStamp };
      const g = client(st).goals || {};
      return { model: { scenarioId: a.scenarioId, sims: mc.sims, successProb: mc.successProb, successTarget: g.successTarget || 0.85, legacyProb: mc.legacyProb, legacyTarget: g.legacyTarget || 0, p50End: mc.p50End, p10End: mc.p10End, medianDepletionAge: mc.medianDepletionAge, assumptions: mc.assumptions },
        summary: `${a.scenarioId}：撐到規劃年限機率 ${Math.round(mc.successProb * 100)}%、期末中位數 ${wan(mc.p50End).toLocaleString()} 萬` };
    },
    evaluateLiquidity(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.cashflows[a.scenarioId], "先呼叫 calculateCashflow");
      const l = H.evaluateLiquidity(client(st), c.cashflows[a.scenarioId], c.activeAlloc); c.liquidity[a.scenarioId] = { ...l, cfStamp: c.cfStamp };
      return { model: { scenarioId: a.scenarioId, ...l }, summary: l.ok ? `現金 ${wan(l.cashReserve)} 萬 ≥ 需求 ${wan(l.requirement)} 萬` : `現金準備缺 ${wan(l.gap)} 萬` };
    },
    optimizeAssetAllocation(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.cashflows[a.scenarioId], "先呼叫 calculateCashflow");
      c.optimized = H.optimizeAssetAllocation(client(st), c.cashflows[a.scenarioId]); c.optimized.basedOn = a.scenarioId;
      const o = c.optimized;
      return { model: { basedOn: a.scenarioId, weights: { cash: pct(o.weights.cash), income: pct(o.weights.income), growth: pct(o.weights.growth) }, amounts: o.amounts, expectedReturn: o.mu, volatility: o.sd, riskTolerance: o.riskTolerance, growthCap: o.growthCap, rule: o.rule,
        note: "尚未套用：需呼叫 calculateCashflow(allocation=\"optimized\") 才會反映在現金流與驗證" }, summary: `現金 ${pct(o.weights.cash)}%／收益 ${pct(o.weights.income)}%／成長 ${pct(o.weights.growth)}%（報酬 ${(o.mu * 100).toFixed(1)}%）` };
    },
    calculateWithdrawalPlan(st, a) {
      const c = st.ctx, cl = client(st); checkSc(c, a.scenarioId); need(c.cashflows[a.scenarioId] && c.activeAlloc, "先呼叫 calculateCashflow");
      const cf = c.cashflows[a.scenarioId], al = c.activeAlloc, rows = cf.rows;
      const short = (from, to) => rows.slice(from, to).reduce((s, r) => s + Math.max(0, -r.net), 0);
      const life = (cl.finance.policies || []).filter((p) => p.type === "life").reduce((s, p) => s + (p.sum_assured || 0), 0);
      const trustSel = c.selections.filter((s) => s.category === "trust" && s.purpose !== "insurance_proceeds" && s.amount > 0).reduce((s, x) => s + x.amount, 0);
      const layers = [
        { layer: 1, name: "緊急與近期照護準備（0–2 年）", bucket: "cash", amount: al.amounts.cash, needs: short(0, 2) + (cl.finance.monthlyLiving || 0) * 12, use: "前 2 年支出缺口＋12 個月生活費；存款／貨幣型商品" },
        { layer: 2, name: "中期支出（第 3–10 年）", bucket: "income", amount: al.amounts.income, needs: short(2, 10), use: "慢性病、復健、照護前期支出；固定收益商品" },
        { layer: 3, name: "長期成長（10 年以上）", bucket: "growth", amount: al.amounts.growth, needs: short(10, rows.length), use: "對抗醫療通膨與長壽；不可用於短期照護" },
        { layer: 4, name: "保障與傳承", bucket: "legacy", amount: life + trustSel, needs: (cl.goals || {}).legacyTarget || 0, use: `既有壽險 ${wan(life)} 萬${trustSel ? `、信託本金 ${wan(trustSel)} 萬` : ""}；自住房產 ${wan(cl.finance.realEstateHome || 0)} 萬另計` },
      ].map((l) => ({ ...l, coverage: l.needs ? +(l.amount / l.needs).toFixed(2) : null }));
      const order = rows.slice(0, 15).map((r) => ({ age: r.age, shortfall: Math.max(0, -r.net), from: r.t < 2 ? 1 : r.t < 10 ? 2 : 3 })).filter((x) => x.shortfall > 0);
      c.withdrawal = { scenarioId: a.scenarioId, layers, order };
      return { model: { scenarioId: a.scenarioId, layers, refill: "每年由第 3 層補回第 1、2 層，維持 2 年現金準備", firstYearsDrawdown: order.slice(0, 6) }, summary: layers.map((l) => `L${l.layer} ${wan(l.amount)} 萬`).join("／") };
    },
    analyzeInsuranceGap(st) {
      const c = st.ctx; need(Object.keys(c.costs).length, "先估算情境費用");
      const costs = scIds(c).filter((id) => c.costs[id]).map((id) => c.costs[id]);
      c.insGap = H.analyzeInsuranceGap(client(st), c.profile, costs, Object.values(c.cashflows));
      return { model: { gaps: c.insGap.gaps, confirmedLtcMonthly: c.insGap.confirmedLtc, confirmedMedicalLump: c.insGap.confirmedMed, unconfirmedPolicies: c.insGap.unconfirmed, note: c.insGap.note },
        summary: c.insGap.gaps.length ? c.insGap.gaps.map((g) => g.need + (g.gapMonthly != null ? `每月缺 ${wan(g.gapMonthly)} 萬` : `一次缺 ${wan(g.gapLump)} 萬`)).join("；") : "沒有保障缺口" };
    },
    searchFundProducts(st, a) {
      need(["cash", "income", "growth"].includes(a.bucket), "bucket 必須是 cash/income/growth");
      const r = CAT.searchFunds(st.catalog, a.bucket, { client: client(st), profile: st.ctx.profile }, Math.min(8, a.maxResults || 5));
      return searchOut(st, r, { bucketAmount: st.ctx.activeAlloc ? st.ctx.activeAlloc.amounts[a.bucket] : null });
    },
    searchInsuranceProducts(st, a) {
      const r = CAT.searchInsurance(st.catalog, a.need, { client: client(st), profile: st.ctx.profile }, Math.min(8, a.maxResults || 5));
      if (a.need === "ltc") r.noMatch = "目前資料庫無符合條件的商品：資料庫 17 項保險中沒有長期照顧（長照）保險";
      return searchOut(st, r, { principle: "保險僅能列為待確認候選：資料庫沒有保費、核保與給付條件；不為展示商品而強迫投保" });
    },
    searchTrustProducts(st, a) {
      const r = CAT.searchTrusts(st.catalog, a.need, { client: client(st), profile: st.ctx.profile });
      return searchOut(st, r, {});
    },
    getProductDetails(st, a) {
      const p = st.catalog.byId[a.productId]; need(p, `資料庫沒有 ${a.productId}（只能使用搜尋結果中的 productId）`);
      const { raw, ...rest } = p;
      return { model: { ...rest, missingInformation: p.missingInformation }, summary: `${p.productId} ${p.productName}` };
    },
    compareProducts(st, a) {
      const ids = (a.productIds || []).slice(0, 6); need(ids.length >= 2, "至少比較 2 項商品");
      const rows = ids.map((id) => { const p = st.catalog.byId[id]; need(p, `資料庫沒有 ${id}`); const k = CAT.cost(p, 1e6); return CAT.brief(p, { costPerMillion: { oneTime: k.oneTime, annual: k.annual, basis: k.basis }, missingInformation: p.missingInformation.slice(0, 4) }); });
      return { model: { compared: rows, note: "成本以每 100 萬元試算；null 代表資料未取得（不是 0）" }, summary: `比較 ${ids.join("、")}` };
    },
    validateProductSuitability(st, a) {
      const p = st.catalog.byId[a.productId]; need(p, `資料庫沒有 ${a.productId}`);
      const r = CAT.assess(p, a.purpose, { client: client(st), profile: st.ctx.profile });
      return { model: { productId: p.productId, purpose: a.purpose, eligibilityStatus: r.status, hardFails: r.hardFails, pendingReasons: r.pendingReasons }, summary: `${p.productId} → ${CAT.STATUS_LABEL[r.status]}` };
    },
    calculateProductCosts(st, a) {
      const items = (a.items || []).slice(0, 20); need(items.length, "items 不可為空");
      const rows = items.map((it) => { const p = st.catalog.byId[it.productId]; need(p, `資料庫沒有 ${it.productId}`); return { productName: p.productName, ...CAT.cost(p, it.amount) }; });
      const known = rows.filter((r) => !r.unknown);
      return { model: { items: rows, totalKnownOneTime: known.reduce((s, r) => s + (r.oneTime || 0), 0), totalKnownAnnual: known.reduce((s, r) => s + (r.annual || 0), 0), unknownCostItems: rows.filter((r) => r.unknown).map((r) => r.productId), note: "unknownCostItems 的成本未知，未計入合計（不是 0）" },
        summary: `已知費用：一次 ${known.reduce((s, r) => s + (r.oneTime || 0), 0).toLocaleString()} 元、每年 ${known.reduce((s, r) => s + (r.annual || 0), 0).toLocaleString()} 元；未知 ${rows.length - known.length} 項` };
    },
    selectProducts(st, a, by) {
      const c = st.ctx, items = (a.items || []).slice(0, 20); need(items.length, "items 不可為空");
      if (a.mode === "replace") { const ps = new Set(items.map((i) => i.purpose)); c.selections = c.selections.filter((s) => !ps.has(s.purpose)); }
      const accepted = [], rejected = [];
      for (const it of items) {
        const p = st.catalog.byId[it.productId];
        if (!p) { rejected.push({ productId: it.productId, reason: "資料庫沒有此商品（不得自行創造商品）" }); continue; }
        const as = CAT.assess(p, it.purpose, { client: client(st), profile: c.profile });
        if (as.status === "ineligible" || as.status === "unavailable") { rejected.push({ productId: p.productId, purpose: it.purpose, reason: as.hardFails.join("；") }); continue; }
        if (it.amount != null && (!(it.amount >= 0) || !isFinite(it.amount))) { rejected.push({ productId: p.productId, reason: "amount 必須是非負數字（元）" }); continue; }
        c.selections = c.selections.filter((s) => !(s.productId === p.productId && s.purpose === it.purpose));
        if (it.amount === 0) { accepted.push({ productId: p.productId, purpose: it.purpose, removed: true }); continue; }
        const k = CAT.cost(p, it.amount);
        const sel = { productId: p.productId, category: p.category, productName: p.productName, purpose: it.purpose, amount: it.amount == null ? null : Math.round(it.amount), heldInTrust: it.heldInTrust || null,
          relatedRiskIds: it.relatedRiskIds || [], relatedScenarioIds: it.relatedScenarioIds || [], planningPurpose: it.planningPurpose || "", matchReasons: it.matchReasons || [],
          eligibilityStatus: as.status, pendingReasons: as.pendingReasons, estimatedCost: k, currency: p.currency, sourceURL: p.sourceURL, sourceDate: p.sourceDate,
          missingInformation: p.missingInformation, requiresHumanReview: true, by };
        c.selections.push(sel); accepted.push({ productId: p.productId, purpose: it.purpose, amount: sel.amount, eligibilityStatus: as.status });
      }
      return { model: { accepted, rejected, totalSelected: c.selections.length, note: rejected.length ? "被拒絕的商品不得寫入方案，請改選其他候選" : "已寫入方案；全部需理專人工確認" },
        summary: `寫入 ${accepted.filter((x) => !x.removed).length} 項${rejected.length ? `、拒絕 ${rejected.length} 項（${rejected.map((r) => r.productId).join("、")}）` : ""}` };
    },
    evaluateHomeEquity(st) {
      const c = st.ctx; need(c.profile, "先呼叫 buildHealthProfile");
      c.homeEquity = H.evaluateHomeEquity(client(st), c.profile);
      const h = c.homeEquity;
      return { model: h.available ? { available: true, monthly: h.monthly, years: h.years, rate: h.rate, creditLine: h.line, caution: h.caution } : { available: false, reason: h.reason },
        summary: h.available ? `安養房貸每月約 ${(h.monthly / 1e4).toFixed(1)} 萬、${h.years} 年` : `不可行：${h.reason}` };
    },
    planTrust(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.costs[a.scenarioId], `先估算情境 ${a.scenarioId} 的費用`);
      c.trust = H.planTrust(client(st), c.profile, c.costs[a.scenarioId], c.risks); c.trust.scenarioId = a.scenarioId;
      const t = c.trust;
      return { model: { scenarioId: a.scenarioId, trustPrincipal: t.trustTotal, careMonthly: t.careMonthly, careYears: t.careYears, successProb: t.successProb, healthStage: t.healthStage, urgency: t.urgency, trigger: t.contractTrigger, estateTax: t.tax.estateTax },
        summary: `信託本金 ${wan(t.trustTotal).toLocaleString()} 萬、每月撥付 ${(t.careMonthly / 1e4).toFixed(1)} 萬 × ${t.careYears} 年` };
    },
    estimateEstate(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.cashflows[a.scenarioId], "先呼叫 calculateCashflow");
      c.estate = H.estimateEstate(client(st), c.cashflows[a.scenarioId]); c.estate.scenarioId = a.scenarioId;
      const e = c.estate;
      return { model: { grossEstateNow: e.grossEstateNow, estateTaxNow: e.estateTaxNow, marginalRate: e.marginalRate, projectedEndEstate: e.projectedEndEstate, projectedEndLiquid: e.projectedEndLiquid, lifeInsuranceCash: e.lifeInsuranceCash, liquidityForTax: e.liquidityForTax, pending: e.pending },
        summary: `遺產稅約 ${wan(e.estateTaxNow).toLocaleString()} 萬；期末淨資產 ${wan(e.projectedEndEstate).toLocaleString()} 萬` };
    },
    solveSpendingAdjustment(st, a) {
      const c = st.ctx; checkSc(c, a.scenarioId); need(c.costs[a.scenarioId] && c.activeAlloc, "先呼叫 calculateCashflow");
      c.spending = H.solveSpendingAdjustment(client(st), c.costs[a.scenarioId], c.activeAlloc, { ...c.extras, livingFactor: undefined }); c.spending.scenarioId = a.scenarioId;
      return { model: { scenarioId: a.scenarioId, ...c.spending, note: "這是取捨選項，需由客戶決定，不可自動套用" }, summary: c.spending.factor ? `生活費需降到每月約 ${(c.spending.monthlyLiving / 1e4).toFixed(1)} 萬（${Math.round(c.spending.factor * 100)}%）` : c.spending.note };
    },
    validatePlan(st, a, by) { return validate(st, a.scenarioId, by); },
    generateReport(st, a, by) {
      const c = st.ctx; need(c.validations.length, "尚未驗證：先呼叫 validatePlan");
      const summary = String(a.advisorSummary || "").slice(0, 2000), actions = (a.keyActions || []).map(String).slice(0, 10);
      need(summary.length >= 20, "advisorSummary 太短");
      const bad = checkNumbers(st, summary + "\n" + actions.join("\n"));
      if (bad.length && c.reportRejected < 1) { c.reportRejected++; throw new ToolError(`以下數字無法對應任何工具輸出或客戶輸入：${bad.slice(0, 6).join("、")}。請只引用工具回傳的數字後重新呼叫 generateReport。`); }
      const last = c.validations[c.validations.length - 1];
      st.report = { advisorSummary: summary, keyActions: actions, by, generatedAt: new Date().toISOString(), unverifiedNumbers: bad, finalValidation: last };
      return { model: { accepted: true, unverifiedNumbers: bad, finalStatus: last.passed ? "passed" : "unmet" }, summary: `報告完成（${last.passed ? "方案通過驗證" : "方案未完全達標，已列出缺口"}）${bad.length ? `；${bad.length} 個數字無法驗證來源，已標示` : ""}` };
    },
  };

  function costTool(st, a, kind) {
    const c = st.ctx, cl = client(st); need(c.scenarioSet, "先呼叫 generateLifeScenarios");
    const ids = a.scenarioIds && a.scenarioIds.length ? a.scenarioIds : scIds(c);
    for (const id of ids) checkSc(c, id);
    const level = a.costLevel || "base", out = [];
    for (const id of ids) {
      const sc = c.scenarioSet.scenarios.find((s) => s.scenarioId === id);
      const k = H.estimateHealthcareCosts(sc, cl, { ...(st.input.costOpts || {}), level: levelKey(level) });
      if (c.costs[id] && c.costLevel[id] !== level) { c.cashflows = {}; c.mc = {}; c.liquidity = {}; }
      c.costs[id] = k; c.costLevel[id] = level;
      out.push(kind === "medical"
        ? { scenarioId: id, recurringMedicalMonthly: k.recurringMedicalCost, oneTimeMedical: k.oneTimeMedicalCost, rehabilitation: k.rehabilitationCost, totalHealthCostToday: k.totalHealthCostToday, costLevel: level }
        : { scenarioId: id, careYears: k.careYears, careStartAge: k.careStartAge, longTermCareMonthly: k.longTermCareCost, familyCareMonthly: k.familyCareCost, ltcBenefitIfApprovedTotal: k.ltcBenefitIfApprovedTotal, careMode: sc.longTermCareMode, costLevel: level });
    }
    return { model: { costs: out, notes: ["今日幣值（元）；現金流試算時才套醫療通膨", "示範假設，可在輸入頁調整；長照 2.0 給付需核定，主試算不扣除"] },
      summary: out.map((o) => kind === "medical" ? `${o.scenarioId} 健康支出 ${wan(o.totalHealthCostToday).toLocaleString()} 萬` : `${o.scenarioId} ${o.careYears ? `照護 ${o.careYears} 年、每月 ${((o.longTermCareMonthly + o.familyCareMonthly) / 1e4).toFixed(1)} 萬` : "無照護期"}`).join("；") + (level !== "base" ? `（${level}）` : "") };
  }
  function searchOut(st, r, extra) {
    st.ctx.searches.push({ category: r.category, purpose: r.purpose, candidateIds: r.candidates.map((x) => x.p.productId), candidateCount: r.candidateCount, ineligibleCount: r.ineligibleCount, ineligibleReasons: r.ineligibleReasons, noMatch: r.noMatch, results: r.candidates.map((x) => ({ productId: x.p.productId, status: x.status, score: x.score, scoreReasons: x.scoreReasons, pendingReasons: x.pendingReasons })) });
    return { model: { purpose: r.purpose, searched: r.searched, candidates: r.candidates.map(candModel), candidateCount: r.candidateCount, ineligibleCount: r.ineligibleCount, ineligibleReasons: r.ineligibleReasons, noMatch: r.noMatch || undefined, ...extra,
      note: "score 是 Demo 媒合規則，不是銀行正式適合度；pending_verification 需人工確認" },
      summary: r.noMatch ? r.noMatch : `${r.purposeLabel}：候選 ${r.candidateCount} 項（前 ${r.candidates.length}：${r.candidates.map((x) => x.p.productId).join("、")}）、不符 ${r.ineligibleCount} 項` };
  }

  /* ---------------- validatePlan ---------------- */
  function validate(st, sid, by) {
    const c = st.ctx, cl = client(st); checkSc(c, sid);
    const cf = c.cashflows[sid]; need(cf, "先呼叫 calculateCashflow");
    let auto = [];
    if (!c.mc[sid] || c.mc[sid].cfStamp !== c.cfStamp) { c.mc[sid] = { ...H.runMonteCarloSimulation(cl, cf, c.activeAlloc, { sims: 1000 }), cfStamp: c.cfStamp }; auto.push("runMonteCarlo"); }
    if (!c.liquidity[sid] || c.liquidity[sid].cfStamp !== c.cfStamp) { c.liquidity[sid] = { ...H.evaluateLiquidity(cl, cf, c.activeAlloc), cfStamp: c.cfStamp }; auto.push("evaluateLiquidity"); }
    const base = H.validateFinancialPlan(cl, { cashflow: cf, mc: c.mc[sid], liquidity: c.liquidity[sid], alloc: c.activeAlloc, needsTrust: false });
    const checks = base.checks.map((x) => ({ ...x }));
    const add = (id, label, ok, detail) => checks.push({ id, label, ok: !!ok, value: detail });
    const L = H.liquidOf(cl), al = c.activeAlloc, sel = c.selections;
    // 規劃情境
    add("planningScenario", "以最吃緊的情境驗證", sid === c.planning || c.cashflows[sid].endLiquid <= c.cashflows[c.planning].endLiquid, `驗證 ${sid}；最吃緊 ${c.planning}`);
    // 配置一致：現金流用的配置＝最新配置
    add("allocationApplied", "現金流已套用最新的資產配置", !c.optimized || c.activeAllocKind === "optimized" || c.optimized === null, c.optimized && c.activeAllocKind !== "optimized" ? "已最佳化但現金流仍用目前配置" : "一致");
    // 照護與財產管理安排
    const needsTrust = c.scenarioSet.scenarios.some((s) => s.financialManagementRequirement || ["D", "G"].includes(s.scenarioId));
    if (needsTrust) add("trust", "有失能或照護人力不足情境：已試算並選定照護支付／預先安排信託", c.trust && sel.some((s) => s.category === "trust" && ["care_payment", "pre_arrangement"].includes(s.purpose)), c.trust ? `試算本金 ${wan(c.trust.trustTotal)} 萬` : "尚未 planTrust");
    // 商品資格（重新檢查）
    const inel = sel.map((s) => ({ s, a: CAT.assess(st.catalog.byId[s.productId], s.purpose, { client: cl, profile: c.profile }) })).filter((x) => ["ineligible", "unavailable"].includes(x.a.status));
    add("productEligibility", "已選商品皆未違反硬性條件（KYC、用途、年齡、家庭條件）", !inel.length, inel.map((x) => `${x.s.productId}：${x.a.hardFails.join("、")}`).join("；") || "通過");
    // 配置不超過可用資產
    const bucketSum = (b) => sel.filter((s) => s.category === "fund" && s.purpose === b).reduce((t, s) => t + (s.amount || 0), 0);
    const over = ["cash", "income", "growth"].filter((b) => bucketSum(b) > al.amounts[b] * 1.01 + 1);
    add("bucketLimit", "各資金桶的商品金額不超過該桶配置", !over.length, over.map((b) => `${b} 選 ${wan(bucketSum(b))} 萬 > 配置 ${wan(al.amounts[b])} 萬`).join("；") || "通過");
    const trustIds = new Set(sel.filter((s) => s.category === "trust").map((s) => s.productId));
    const fundOutside = sel.filter((s) => s.category === "fund" && !(s.heldInTrust && trustIds.has(s.heldInTrust))).reduce((t, s) => t + (s.amount || 0), 0);
    const trustLiquid = sel.filter((s) => s.category === "trust" && s.purpose !== "insurance_proceeds").reduce((t, s) => t + (s.amount || 0), 0);
    add("withinAssets", "商品與信託本金合計不超過可用金融資產", fundOutside + trustLiquid <= L * 1.001, `基金（信託外）${wan(fundOutside)} 萬＋信託本金 ${wan(trustLiquid)} 萬 vs 金融資產 ${wan(L)} 萬`);
    // 重複計算
    const dupe = [], seen = new Set();
    for (const s of sel) { const k = s.productId + "|" + s.purpose; if (seen.has(k)) dupe.push(k); seen.add(k); }
    for (const t of sel.filter((s) => s.category === "trust" && s.amount)) { const inside = sel.filter((s) => s.heldInTrust === t.productId).reduce((x, s) => x + (s.amount || 0), 0); if (inside > t.amount * 1.001) dupe.push(`${t.productId} 內的基金 ${wan(inside)} 萬 > 信託本金 ${wan(t.amount)} 萬`); }
    for (const s of sel.filter((x) => x.heldInTrust && !trustIds.has(x.heldInTrust))) dupe.push(`${s.productId} 標示放在 ${s.heldInTrust}，但該信託未被選入`);
    const life = (cl.finance.policies || []).filter((p) => p.type === "life").reduce((x, p) => x + (p.sum_assured || 0), 0);
    const ip = sel.filter((s) => s.purpose === "insurance_proceeds").reduce((x, s) => x + (s.amount || 0), 0);
    if (ip > life) dupe.push(`保險金信託 ${wan(ip)} 萬 > 既有壽險保額 ${wan(life)} 萬`);
    add("noDoubleCounting", "保險、信託與投資沒有重複計算", !dupe.length, dupe.join("；") || "通過");
    // 幣別集中
    const fx = sel.filter((s) => s.category === "fund" && s.currency && s.currency !== "TWD").reduce((x, s) => x + (s.amount || 0), 0);
    add("currencyConcentration", `外幣商品不超過金融資產 ${Math.round(CAT.RULES.maxForeignShare * 100)}%`, fx <= L * CAT.RULES.maxForeignShare, `外幣 ${wan(fx)} 萬（${L ? Math.round(fx / L * 100) : 0}%）`);
    // KYC 不因健康改變
    add("kycUnchanged", "風險屬性維持客戶 KYC（健康只影響現金流與流動性）", (al.riskTolerance || (cl.goals || {}).riskTolerance || 3) === ((cl.goals || {}).riskTolerance || 3), `KYC ${(cl.goals || {}).riskTolerance || 3}`);
    const passed = checks.every((x) => x.ok), failed = checks.filter((x) => !x.ok).map((x) => x.id);
    const v = { iteration: c.validations.length + 1, scenarioId: sid, checks, passed, failed, by, autoComputed: auto,
      snapshot: { allocation: c.activeAllocKind, weights: { cash: pct(al.weights.cash), income: pct(al.weights.income), growth: pct(al.weights.growth) }, expectedReturn: al.mu, homeEquity: !!c.extras.homeEquity, livingFactor: c.extras.livingFactor || 1,
        successProb: c.mc[sid].successProb, p50End: c.mc[sid].p50End, endLiquid: cf.endLiquid, depletedAge: cf.depletedAge, cashReserve: c.liquidity[sid].cashReserve, liquidityNeed: c.liquidity[sid].requirement, selections: sel.length } };
    c.validations.push(v);
    const hints = { sustain: "可重新配置（optimizeAssetAllocation→calculateCashflow optimized）、評估安養房貸，或用 solveSpendingAdjustment 算取捨", legacy: "同上；或與客戶討論傳承目標", liquidity: "提高現金桶（optimizeAssetAllocation）", suitability: "降低成長型比重",
      planningScenario: `改用最吃緊情境 ${c.planning} 驗證`, allocationApplied: "呼叫 calculateCashflow(allocation=optimized)", trust: "planTrust 後用 searchTrustProducts(care_payment) 並 selectProducts", productEligibility: "移除或替換不符商品", bucketLimit: "降低該桶商品金額（selectProducts mode=replace）",
      withinAssets: "降低金額，或用 heldInTrust 標示信託內投資", noDoubleCounting: "修正重複項目或 heldInTrust 標示", currencyConcentration: "改選新臺幣計價商品或降低外幣金額" };
    return { model: { scenarioId: sid, iteration: v.iteration, passed, checks: checks.map((x) => ({ id: x.id, label: x.label, ok: x.ok, value: x.value })), failed, howToFix: failed.map((f) => `${f}：${hints[f] || ""}`), autoComputed: auto.length ? auto : undefined },
      summary: passed ? `第 ${v.iteration} 次驗證：全部通過` : `第 ${v.iteration} 次驗證：未通過 ${failed.join("、")}` };
  }

  /* ---------------- 數字來源檢查（報告只能引用工具輸出） ---------------- */
  function collectNumbers(x, out) {
    if (typeof x === "number" && isFinite(x)) out.push(x, Math.abs(x));
    else if (typeof x === "string") { for (const m of x.matchAll(/\d[\d,]*(?:\.\d+)?/g)) out.push(parseFloat(m[0].replace(/,/g, ""))); }
    else if (Array.isArray(x)) x.forEach((v) => collectNumbers(v, out));
    else if (x && typeof x === "object") Object.values(x).forEach((v) => collectNumbers(v, out));
  }
  function checkNumbers(st, text) {
    const pool = [...st.ctx.numbers];
    collectNumbers(st.input.client, pool);
    const forms = new Set();
    for (const p of pool) { forms.add(p); forms.add(p / 1e4); if (Math.abs(p) <= 1) forms.add(p * 100); forms.add(p / 1e8); }
    const F = [...forms];
    const bad = [];
    for (const m of text.matchAll(/(\d[\d,]*(?:\.\d+)?)\s*(萬|億|%|％|歲|年|元|個月|倍)?/g)) {
      const v = parseFloat(m[1].replace(/,/g, "")), u = m[2] || "";
      // 商品代號／內部 ID（F-008007、008052、T-001、RR3、3069 基金代號）不是金額
      const before = text.slice(Math.max(0, m.index - 3), m.index);
      if (/[A-Za-z]-?$/.test(before) || (/^0\d/.test(m[1]) && !u) || (st.catalog && st.catalog.byId["F-" + m[1]] && !u)) continue;
      if (!u && v <= 12) continue;
      if (/^(19|20)\d\d$/.test(m[1]) && (!u || u === "年")) continue;
      if (u === "年" && v <= 40) continue;
      if (u === "個月" && v <= 24) continue;
      const tol = Math.max(0.51, Math.abs(v) * 0.002);
      if (!F.some((f) => Math.abs(f - v) <= tol)) bad.push(m[0]);
    }
    return [...new Set(bad)];
  }

  /* ---------------- 執行單一工具 ---------------- */
  function execTool(st, name, args, by, turn, why) {
    const fn = TOOLS[name];
    const t0 = now(); let res = null, err = null;
    if (!fn) err = `沒有這個工具：${name}`;
    else { try { res = fn(st, args || {}, by); } catch (e) { err = e instanceof ToolError ? e.message : `工具執行錯誤：${e.message}`; if (!(e instanceof ToolError) && typeof console !== "undefined") console.error(e); } }
    const ms = Math.round(now() - t0);
    if (res) collectNumbers(res.model, st.ctx.numbers);
    st.log.push({ step: st.log.length + 1, turn: turn == null ? null : turn, by, tool: name, args: args || {}, ok: !err, error: err, ms, why: why || null, summary: err ? `錯誤：${err}` : res.summary });
    st.version++; st.updatedAt = new Date().toISOString();
    return { ok: !err, model: err ? { error: err } : res.model, error: err };
  }

  /* ---------------- AI Orchestrator（Bedrock） ---------------- */
  function kickoff(st) {
    const cl = st.input.client, f = cl.finance, fam = cl.family || {}, g = cl.goals || {}, docs = st.input.docs || [];
    const pol = (f.policies || []).map((p) => `${p.name}（${p.type}${p.sum_assured ? "，保額 " + p.sum_assured + " 元" : ""}${p.lump_sum ? "，給付 " + p.lump_sum + " 元" : ""}${p.monthly_benefit ? "，每月 " + p.monthly_benefit + " 元" : ""}，${p.confirmed ? "已確認" : "未確認"}）`).join("、") || "無";
    const manual = (st.input.manual || []).filter((m) => m.value !== "" && m.value != null);
    return [
      `任務 ${st.runId}：請為這位客戶完成健康驅動的財富規劃。以下皆為虛構示範資料（已去識別化，不含姓名與身分證字號）。`,
      `年齡 ${cl.age || "未知"}、性別 ${cl.sex || "未知"}。`,
      `金融資產：存款 ${f.deposits || 0} 元、基金 ${f.funds || 0} 元、債券 ${f.bonds || 0} 元；自住不動產 ${f.realEstateHome || 0} 元；負債 ${f.liabilities || 0} 元。`,
      `每月收入 ${f.monthlyIncome || 0} 元、每月生活費 ${f.monthlyLiving || 0} 元。既有保單：${pol}。`,
      `家庭：${fam.spouse ? "有配偶" : "無配偶"}、子女 ${fam.children || 0} 人、身心障礙家屬 ${fam.disabledDependents || 0} 人；家庭照顧人力「${{ enough: "足夠", limited: "有限", none: "沒有" }[fam.careCapacity] || "未知"}」、照護偏好「${{ home: "居家", institution: "機構" }[fam.carePreference] || "未知"}」。`,
      `目標：KYC 風險屬性 ${g.riskTolerance || "未知"}（1 保守–5 積極）、期望保留金融資產 ${g.legacyTarget || 0} 元、資產撐到規劃年限的機率目標 ${Math.round((g.successTarget || 0.85) * 100)}%。`,
      `健康資料：文件 ${docs.length} 份（${docs.map((d) => `${d.name}［${d.kind}］`).join("、") || "無"}）；手動輸入數值 ${manual.length} 項；ICOPE 自評 ${JSON.stringify(st.input.icope || {})}；手動勾選病史 ${(st.input.diagnoses || []).join("、") || "無"}。`,
      `請依 System Prompt 的流程使用工具，最後呼叫 generateReport。`,
    ].join("\n");
  }
  async function runAI(st, opts) {
    const post = opts.post, maxTurns = opts.maxTurns || 24, onUpdate = opts.onUpdate || (() => {});
    st.mode = "ai"; st.status = "running"; st.aiError = null;
    if (!st.messages.length) st.messages.push({ role: "user", content: [{ text: kickoff(st) }] });
    let nudged = false;
    while (st.turns < maxTurns) {
      if (opts.signal && opts.signal.aborted) { st.status = "partial"; st.aiError = "使用者中止"; break; }
      onUpdate(st, { phase: "thinking", turn: st.turns + 1 });
      let resp;
      try { resp = await post({ messages: st.messages, runId: st.runId }); }
      catch (e) { st.aiError = e.message || String(e); st.status = "failed"; onUpdate(st, { phase: "error" }); return st; }
      st.turns++;
      st.promptVersion = resp.promptVersion || st.promptVersion; st.model = resp.model || st.model;
      if (resp.usage) { st.usage.inputTokens += resp.usage.inputTokens || 0; st.usage.outputTokens += resp.usage.outputTokens || 0; }
      const msg = resp.message; st.messages.push(msg);
      const content = msg.content || [];
      const text = content.filter((b) => b.text).map((b) => b.text).join("\n").trim();
      if (text) st.decisions.push({ turn: st.turns, text });
      const uses = content.filter((b) => b.toolUse).map((b) => b.toolUse);
      if (resp.rejectedTools && resp.rejectedTools.length) st.decisions.push({ turn: st.turns, text: `（後端拒絕不在白名單的工具：${resp.rejectedTools.join("、")}）` });
      if (!uses.length) {
        if (st.report) { st.status = "completed"; break; }
        if (st.status === "needs_input") break;
        if (!nudged) { nudged = true; st.messages.push({ role: "user", content: [{ text: "你尚未呼叫 validatePlan 與 generateReport。請繼續使用工具完成規劃；若資料不足請呼叫 requestMissingInfo。" }] }); continue; }
        st.status = "partial"; break;
      }
      const results = [];
      for (const u of uses) {
        const r = execTool(st, u.name, u.input, "ai", st.turns);
        results.push({ toolResult: { toolUseId: u.toolUseId, content: [{ json: r.model }], status: r.ok ? "success" : "error" } });
        onUpdate(st, { phase: "tool", tool: u.name });
      }
      st.messages.push({ role: "user", content: results });
      if (st.report) { st.status = "completed"; break; }
      if (st.status === "needs_input") break;
    }
    if (st.status === "running") st.status = "partial";
    onUpdate(st, { phase: "done" });
    return st;
  }

  /* ---------------- 規則式 Orchestrator（Bedrock 不可用時的備援；同一組工具） ---------------- */
  function runRule(st, opts = {}) {
    st.mode = st.mode === "ai" && st.aiError ? "rule-fallback" : "rule";
    st.status = "running"; st.ctx = freshCtx(); st.report = null;
    const c = st.ctx, cl = client(st);
    const X = (name, args, why) => { const r = execTool(st, name, args || {}, "rule", null, why); if (!r.ok) throw new Error(`${name}：${r.error}`); return r.model; };
    try {
      if (docsOf(st, ["pdf", "text"]).length) X("parseHealthPDF", {}, "有健檢報告");
      if (docsOf(st, ["json", "xml"]).length) X("importHealthBank", {}, "有健康存摺檔案");
      X("buildHealthProfile", {}, "合併來源建立健康輪廓");
      X("assessHealthRisks", {}, "辨識健康風險與資料缺漏");
      if (!c.completeness.canProceed) { X("requestMissingInfo", { questions: c.completeness.blocking.map((b) => `請補充：${b}`), blocking: true }, "缺少必要資料"); return st; }
      if (c.completeness.requests.length) X("requestMissingInfo", { questions: c.completeness.requests.slice(0, 5), blocking: false }, "非必要缺漏：先以假設繼續，列入待確認");
      X("generateLifeScenarios", {}, "依風險挑選情境");
      const ids = scIds(c);
      X("estimateMedicalCosts", { scenarioIds: ids }, "估算醫療費用");
      const careIds = c.scenarioSet.scenarios.filter((s) => s.phases.length || s.components).map((s) => s.scenarioId);
      if (careIds.length) X("estimateCareCosts", { scenarioIds: careIds }, "估算照護費用");
      X("calculateCashflow", { allocation: "current" }, "以目前配置計算各情境現金流");
      const hasHealthCost = ids.some((id) => c.costs[id].longTermCareCost > 0 || c.costs[id].oneTimeMedicalCost > 0);
      if (hasHealthCost) X("analyzeInsuranceGap", {}, "情境有照護或重大疾病支出 → 檢查保障缺口");
      const needsTrust = c.scenarioSet.scenarios.some((s) => s.financialManagementRequirement || ["D", "G"].includes(s.scenarioId));
      const tried = { optimize: false, home: false };
      for (let it = 1; it <= 4; it++) {
        const sid = c.planning;
        X("runMonteCarlo", { scenarioId: sid }, "報酬隨機性檢查");
        X("evaluateLiquidity", { scenarioId: sid }, "檢查近期現金準備");
        if (needsTrust && !c.trust) X("planTrust", { scenarioId: sid }, "情境含失能後財產管理需求 → 試算安養信託");
        ruleSelect(st, X, it);
        const v = X("validatePlan", { scenarioId: sid }, "驗證方案");
        if (v.passed) break;
        const f = v.failed;
        if (!tried.optimize && f.some((x) => ["sustain", "legacy", "liquidity", "suitability"].includes(x))) {
          tried.optimize = true; X("optimizeAssetAllocation", { scenarioId: sid }, `未通過 ${f.join("、")} → 依現金流重新配置`); X("calculateCashflow", { allocation: "optimized" }, "套用新配置重算"); continue;
        }
        if (!tried.home && f.some((x) => ["sustain", "legacy"].includes(x))) {
          tried.home = true; const he = X("evaluateHomeEquity", {}, "金融資產不足 → 評估安養房貸");
          if (he.available) { X("calculateCashflow", { allocation: c.optimized ? "optimized" : "current", includeHomeEquity: true }, "納入安養房貸撥款重算"); continue; }
        }
        if (f.every((x) => ["productEligibility", "bucketLimit", "withinAssets", "noDoubleCounting", "currencyConcentration", "trust"].includes(x)) && it < 4) continue;
        X("solveSpendingAdjustment", { scenarioId: sid }, "工具已用盡仍未達標 → 計算生活費取捨，交由客戶決定");
        break;
      }
      const sid = c.planning;
      X("calculateWithdrawalPlan", { scenarioId: sid }, "四層資產提領計畫");
      X("estimateEstate", { scenarioId: sid }, "傳承與遺產稅流動性");
      const s = ruleSummary(st);
      X("generateReport", { advisorSummary: s.text, keyActions: s.actions }, "產生報告");
      st.status = "completed";
    } catch (e) { st.status = "failed"; st.aiError = st.aiError || null; st.ruleError = e.message; }
    return st;
  }
  function ruleSelect(st, X, it) {
    const c = st.ctx, cl = client(st), al = c.activeAlloc, risks = (c.risks || []).filter((r) => H.PRI[r.planningPriority] >= 2).map((r) => r.riskId);
    const sid = c.planning, scs = scIds(c);
    const pick = (bucket, n) => { const m = X("searchFundProducts", { bucket, maxResults: 5 }, `${bucket} 桶候選`); return m.candidates.slice(0, n); };
    const items = [];
    let trustId = null;
    if (c.trust) {
      const t = X("searchTrustProducts", { need: "care_payment" }, "照護支付信託候選");
      if (t.candidates.length) { trustId = t.candidates[0].productId; items.push({ productId: trustId, purpose: "care_payment", amount: Math.min(c.trust.trustTotal, al.amounts.cash + al.amounts.income), relatedRiskIds: risks.filter((r) => ["R-COG", "R-MOB"].includes(r)), relatedScenarioIds: scs.filter((x) => ["D", "E", "G", "H"].includes(x)), planningPurpose: "失能後照護費用專款專用、定期撥付", matchReasons: [`planTrust 試算本金 ${wan(c.trust.trustTotal)} 萬`, "以醫師診斷＋監察人確認啟動"] }); }
      if (risks.includes("R-COG")) { const p = X("searchTrustProducts", { need: "pre_arrangement" }, "認知風險 → 失能前預先安排"); const alt = p.candidates.find((x) => x.productId !== trustId); if (alt) items.push({ productId: alt.productId, purpose: "pre_arrangement", relatedRiskIds: ["R-COG"], relatedScenarioIds: scs.filter((x) => ["E", "H"].includes(x)), planningPurpose: "趁仍具意思能力先簽約，失能時啟動", matchReasons: ["認知退化風險：簽約時點重要"] }); }
    }
    const held = trustId ? { heldInTrust: trustId } : {};
    const cash = pick("cash", 1);
    if (cash[0] && al.amounts.cash > 0) items.push({ productId: cash[0].productId, purpose: "cash", amount: Math.round(al.amounts.cash * 0.3 / 1e4) * 1e4, ...held, relatedRiskIds: risks, relatedScenarioIds: [sid], planningPurpose: "第 1 層：近期照護與緊急準備（其餘維持存款）", matchReasons: cash[0].scoreReasons });
    const inc = pick("income", 2), gro = pick("growth", 2);
    const split = (arr, total, purpose, extra, why) => arr.forEach((p, i) => items.push({ productId: p.productId, purpose, amount: i === arr.length - 1 ? total - Math.round(total / arr.length / 1e4) * 1e4 * (arr.length - 1) : Math.round(total / arr.length / 1e4) * 1e4, ...extra, relatedRiskIds: risks, relatedScenarioIds: [sid], planningPurpose: why, matchReasons: p.scoreReasons }));
    if (inc.length && al.amounts.income > 0) split(inc, al.amounts.income, "income", held, "第 2 層：第 3–10 年支出");
    if (gro.length && al.amounts.growth > 0) split(gro, al.amounts.growth, "growth", {}, "第 3 層：10 年後才動用的長期成長資金");
    if (c.insGap && c.insGap.gaps.length) {
      X("searchInsuranceProducts", { need: "ltc" }, "長照缺口 → 長照險");
      const dx = c.profile.medicalHistory.map((d) => d.code);
      if (!dx.some((x) => ["dementia", "mci", "stroke", "cancer"].includes(x)) && cl.age <= 75) { const m = X("searchInsuranceProducts", { need: "medical" }, "醫療缺口 → 醫療險（無重大病史才考慮）"); if (m.candidates[0]) items.push({ productId: m.candidates[0].productId, purpose: "medical", relatedRiskIds: risks, relatedScenarioIds: scs.filter((x) => ["B", "C", "H"].includes(x)), planningPurpose: "補實支實付以外的醫療自付缺口（需核保）", matchReasons: m.candidates[0].scoreReasons }); }
    }
    const life = (cl.finance.policies || []).filter((p) => p.type === "life").reduce((s, p) => s + (p.sum_assured || 0), 0);
    if (life) { const t = X("searchTrustProducts", { need: "insurance_proceeds" }, "既有壽險理賠金管理"); if (t.candidates[0]) items.push({ productId: t.candidates[0].productId, purpose: "insurance_proceeds", amount: life, relatedRiskIds: [], relatedScenarioIds: scs.filter((x) => x === "F" || x === "A"), planningPurpose: "既有壽險理賠金專款用於遺產稅與家人生活", matchReasons: [`既有壽險保額 ${wan(life)} 萬`] }); }
    X("selectProducts", { items, mode: "replace" }, it > 1 ? "依新配置重新選商品" : "寫入商品方案");
    const withAmt = items.filter((i) => i.amount > 0).map((i) => ({ productId: i.productId, amount: i.amount }));
    if (withAmt.length) X("calculateProductCosts", { items: withAmt }, "試算商品費用");
  }
  function ruleSummary(st) {
    const c = st.ctx, v = c.validations[c.validations.length - 1], sid = v.scenarioId, cf = c.cashflows[sid], mc = c.mc[sid];
    const hi = c.risks.filter((r) => H.PRI[r.planningPriority] >= 2).map((r) => r.riskCategory);
    const parts = [
      `健康重點：${hi.length ? hi.join("、") + " 達中度以上規劃優先度" : "沒有達中度以上的規劃風險"}。`,
      `人生情境：分析 ${scIds(c).join("、")}，以最吃緊的 ${sid}（${H.SC_NAME[sid]}）作為規劃情境，總需求現值約 ${wan(cf.totalNeedPV).toLocaleString()} 萬。`,
      `財務結論：經 ${c.validations.length} 次驗證，資產撐到 ${cf.horizonAge} 歲的機率 ${Math.round(mc.successProb * 100)}%、期末中位數 ${wan(mc.p50End).toLocaleString()} 萬，${v.passed ? "方案通過驗證" : "仍未完全達標（" + v.failed.join("、") + "）"}。`,
      `商品方案：選入 ${c.selections.length} 項資料庫商品，全部為待人工確認候選。`,
      c.trust ? `信託：安養信託本金約 ${wan(c.trust.trustTotal).toLocaleString()} 萬。` : "",
      c.spending && c.spending.factor ? `取捨：生活費需降到每月約 ${(c.spending.monthlyLiving / 1e4).toFixed(1)} 萬，需客戶決定。` : "",
    ].filter(Boolean);
    const actions = ["與客戶確認 KYC、健康資料與照護偏好", "向商品窗口確認候選商品現行受理狀態與費率"];
    if (c.trust) actions.push("安排安養信託諮詢（如有認知紀錄，先取得醫師意思能力評估）");
    if (c.homeEquity && c.homeEquity.available && c.extras.homeEquity) actions.push("說明安養房貸的利息與對傳承的影響");
    if (c.questions.length) actions.push(`補齊 ${c.questions.length} 項待確認資料`);
    return { text: "（規則式備援產生，非 AI 撰寫）" + parts.join(""), actions };
  }

  /* ---------------- 給畫面用的 View（與 V2 頁面相容） ---------------- */
  function view(st) {
    const c = st.ctx; if (!c.scenarioSet) return null;
    const ids = scIds(c).filter((id) => c.costs[id]);
    const v = c.validations[c.validations.length - 1] || null, sid = v ? v.scenarioId : c.planning;
    const costs = ids.map((id) => c.costs[id]), cashflows = ids.map((id) => c.cashflows[id]).filter(Boolean);
    const planIndex = Math.max(0, ids.indexOf(sid));
    const final = sid && c.cashflows[sid] ? { scenarioId: sid, cashflow: c.cashflows[sid], mc: c.mc[sid] || null, liquidity: c.liquidity[sid] || null, validation: v, alloc: c.activeAlloc } : null;
    const recommendations = c.selections.map((s) => ({ cat: { fund: "基金", insurance: "保險", trust: "信託" }[s.category], name: `${s.productId} ${s.productName}`, why: s.planningPurpose, trace: [...s.relatedRiskIds, ...s.relatedScenarioIds], amount: s.amount, status: s.eligibilityStatus }));
    return { client: st.input.client, profile: c.profile, risks: c.risks, completeness: c.completeness, scenarioSet: c.scenarioSet, costs, cashflows, planIndex, final, alloc: c.activeAlloc, currentAlloc: c.currentAlloc, optimized: c.optimized,
      extras: c.extras, trust: c.trust, homeEquity: c.homeEquity, estate: c.estate, spending: c.spending, insGap: c.insGap, withdrawal: c.withdrawal, selections: c.selections, searches: c.searches, validations: c.validations, questions: c.questions,
      recommendations, log: st.log, status: v ? (v.passed ? "passed" : "unmet") : st.status, iterations: c.validations };
  }

  const api = { TOOLS, createRun, freshCtx, execTool, runAI, runRule, validate, checkNumbers, view, hashInput, isStale, kickoff };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBRuntime = api;
})(typeof window !== "undefined" ? window : globalThis);
