/* WillBridge 顧問工作台共用模組（第三批，瀏覽器與 Node 共用）
   - 客戶狀態：目前選取的客戶（client_id、模式、家戶成員、照護情境）與世代編號 epoch；切換客戶時 epoch 加一，
     舊客戶尚未完成的 API 回應會被丟棄，不會覆蓋新客戶的畫面。
   - API：/api/tool、/api/agent；每次呼叫都帶明確客戶識別；相同請求進行中只送一次；成功結果在同一位客戶內快取。
   - 畫面：照護資金、金融商品組合、銀行收益、AI 回答的 HTML 產生函式。只顯示後端計算結果，不在前端重算任何金額。
   不包含 API 權杖或任何 AWS 憑證。 */
(function (root) {
  "use strict";
  const VERSION = "workbench/0.1 (2026-12-03)";

  /* ---------- 格式 ---------- */
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isNum = (x) => typeof x === "number" && Number.isFinite(x);
  const twd = (x) => (isNum(x) ? `${Math.round(x).toLocaleString("en-US")} 元` : "—");
  const wan = (x) => (isNum(x) ? `${Math.round(x / 1e4).toLocaleString("en-US")} 萬` : "—");
  const pct = (x) => (isNum(x) ? `${Math.round(x * 100)}%` : "—");
  const rate = (x) => (isNum(x) ? `${+(x * 100).toFixed(2)}%` : "—");
  /** 是／否／未知：只有明確 true／false 才顯示是或否，其餘一律「未知（待確認）」 */
  function unknownText(v, yes = "是", no = "否") {
    if (v === true) return yes;
    if (v === false) return no;
    return "未知（待確認）";
  }

  /* ---------- 客戶狀態 ---------- */
  const MODES = ["quick", "detailed", "local"];
  function normalizeCtx(ctx) {
    if (!ctx || !MODES.includes(ctx.mode)) throw Object.assign(new Error("客戶模式無效"), { code: "context_invalid" });
    if (ctx.mode === "local") return { client_id: null, mode: "local", member_id: null, scenario_id: null, label: ctx.label || "瀏覽器內資料", local_kind: ctx.local_kind || null };
    if (typeof ctx.client_id !== "string" || !ctx.client_id) throw Object.assign(new Error("缺少 client_id"), { code: "client_invalid" });
    if (ctx.mode === "detailed" && !(ctx.member_id && ctx.scenario_id)) throw Object.assign(new Error("家戶詳細模式需要 member_id 與 scenario_id"), { code: "context_invalid" });
    return { client_id: ctx.client_id, mode: ctx.mode, member_id: ctx.mode === "detailed" ? ctx.member_id : null,
      scenario_id: ctx.mode === "detailed" ? ctx.scenario_id : null, label: ctx.label || ctx.client_id, local_kind: null };
  }
  const sameCtx = (a, b) => !!a && !!b && ["client_id", "mode", "member_id", "scenario_id", "local_kind"].every((k) => a[k] === b[k]);
  function createStore() {
    let cur = null, epoch = 0;
    const subs = new Set();
    return {
      get current() { return cur ? { ...cur } : null; },
      get epoch() { return epoch; },
      select(ctx) {
        const next = normalizeCtx(ctx);
        if (sameCtx(cur, next)) return epoch;
        cur = next; epoch += 1;
        const snap = { ...cur }, e = epoch;
        subs.forEach((f) => f(snap, e));
        return epoch;
      },
      isCurrent(e) { return e === epoch; },
      subscribe(f) { subs.add(f); return () => subs.delete(f); },
    };
  }
  /** 後端要求的客戶識別欄位；瀏覽器內資料（長輩版、Agent 建檔、空白）沒有後端客戶，不能呼叫後端工具 */
  function apiPayload(ctx) {
    const c = normalizeCtx(ctx);
    if (c.mode === "local") throw Object.assign(new Error("這份資料只在瀏覽器中，尚未登記為後端客戶；AI 助理與後端計算不可用"), { code: "no_backend_client" });
    return c.mode === "detailed" ? { client_id: c.client_id, member_id: c.member_id, scenario_id: c.scenario_id } : { client_id: c.client_id };
  }
  /** 只在發出請求時的客戶仍是目前客戶時才回傳結果；否則回傳 { stale: true } */
  function guard(store, epoch, promise) {
    return Promise.resolve(promise).then((v) => (store.isCurrent(epoch) ? v : { stale: true }),
      (e) => (store.isCurrent(epoch) ? Promise.reject(e) : { stale: true }));
  }

  /* ---------- API ---------- */
  function normalize(status, body) {
    if (status === 0) return { ok: false, status, body, error: body.error };
    if (!body || typeof body !== "object") return { ok: false, status, body: null, error: { code: "bad_response", message: `伺服器回應格式錯誤（HTTP ${status}）` } };
    if (status >= 400 || body.ok === false) {
      const err = body.error && typeof body.error === "object" ? body.error : { code: `http_${status}`, message: String(body.error || `HTTP ${status}`) };
      return { ok: false, status, body, error: err };
    }
    return { ok: true, status, body, error: null };
  }
  function createApi(opts = {}) {
    const fetchFn = opts.fetch || (typeof fetch !== "undefined" ? fetch.bind(root) : null);
    const base = opts.base || "", store = opts.store || null, defTimeout = opts.timeoutMs || 120000;
    const inflight = new Map(), cache = new Map();
    let cacheEpoch = store ? store.epoch : 0;
    const syncCache = () => { if (store && store.epoch !== cacheEpoch) { cache.clear(); cacheEpoch = store.epoch; } };
    async function request(method, path, body, timeoutMs = defTimeout) {
      if (!fetchFn) return normalize(0, { ok: false, error: { code: "network_error", message: "此環境無法呼叫後端" } });
      const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
      try {
        const r = await fetchFn(base + path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined, signal: ctl ? ctl.signal : undefined });
        let j = null;
        try { j = await r.json(); } catch (e) { j = null; }
        return normalize(r.status, j);
      } catch (e) {
        const timeout = e && e.name === "AbortError";
        return normalize(0, { ok: false, error: { code: timeout ? "timeout" : "network_error",
          message: timeout ? `等候超過 ${Math.round(timeoutMs / 1000)} 秒，已停止等待（後端可能仍在計算）` : "無法連線到後端（本機伺服器未啟動或網路中斷）" } });
      } finally { if (timer) clearTimeout(timer); }
    }
    function once(key, make) {
      if (inflight.has(key)) return inflight.get(key);
      const p = make().finally(() => inflight.delete(key));
      inflight.set(key, p);
      return p;
    }
    return {
      inflightCount: () => inflight.size,
      clearCache: () => cache.clear(),
      toolIndex: () => once("GET /api/tool", () => request("GET", "/api/tool", null, 15000)),
      agentStatus: () => once("GET /api/agent", () => request("GET", "/api/agent", null, 8000)),
      tool(ctx, name, args = {}, o = {}) {
        const payload = { ...apiPayload(ctx), name, args, detail: o.detail || "summary" };
        const key = JSON.stringify(payload);
        syncCache();
        if (!o.noCache && cache.has(key)) return Promise.resolve({ ...cache.get(key), cached: true });
        const e = cacheEpoch;
        return once(key, () => request("POST", "/api/tool", payload, o.timeoutMs).then((res) => {
          if (res.ok && !o.noCache && (!store || store.epoch === e)) cache.set(key, res);
          return res;
        }));
      },
      agent(ctx, message, o = {}) {
        const payload = { ...apiPayload(ctx), message };
        return once("agent:" + JSON.stringify(payload), () => request("POST", "/api/agent", payload, o.timeoutMs));
      },
    };
  }

  /* ---------- 共用區塊 ---------- */
  const list = (title, items, cls = "") => (items && items.length ? `<div class="wb-note ${cls}"><b>${esc(title)}</b><ul>${items.map((x) => `<li>${esc(typeof x === "string" ? x : x.message || JSON.stringify(x))}</li>`).join("")}</ul></div>` : "");
  const pendingHtml = (items) => list("待確認", items, "wb-pending");
  const reviewHtml = (items) => list("需顧問人工審核", items, "wb-review");
  const limitsHtml = (items) => list("計算限制", items, "wb-limit");
  function errorHtml(res) {
    const e = (res && res.error) || { code: "unknown", message: "未知錯誤" };
    return `<div class="wb-error" role="alert"><b>無法完成計算</b>（${esc(e.code)}）<br>${esc(e.message)}<br><small>系統不會改用其他客戶資料或自行估算金額。</small></div>`;
  }
  const kpis = (pairs) => `<div class="kpis num">${pairs.map(([k, v, s]) => `<div><span>${esc(k)}</span><b>${v}</b>${s ? `<small class="wb-sub">${esc(s)}</small>` : ""}</div>`).join("")}</div>`;
  const srcLine = (env) => `<p class="cap">來源：${esc(env.tool)}｜結果 ${esc(env.result_id)}｜${esc(env.version)}｜客戶 ${esc(env.context.client_id)}${env.context.member_id ? `／${esc(env.context.member_id)}／${esc(env.context.scenario_id)}` : ""}</p>`;

  /* ---------- 照護資金（care_funding_pipeline） ---------- */
  function careFundingHtml(env) {
    if (!env || !env.ok) return errorHtml(env);
    const b = env.body || env, d = b.data, full = b.full_result;
    const ns = d.nominal_summary;
    const phase = d.by_phase.map((p) => `<tr><td><b>${esc(p.phase_id)}</b>${p.months_beyond_step3 ? `<br><small>其中 ${p.months_beyond_step3} 個月超出已驗證期間</small>` : ""}</td><td class="n">${p.months}</td><td class="n">${twd(p.gross_care_monthly_twd)}</td><td class="n">${twd(p.gross_total_twd)}</td><td class="n">${twd(p.public_service_offset_total_twd + p.public_cash_subsidy_total_twd)}</td><td class="n">${twd(p.insurance_recurring_used_total_twd + p.insurance_lump_total_twd)}</td><td class="n">${twd(p.one_off_total_twd)}</td><td class="n"><b>${twd(p.net_need_total_twd)}</b></td></tr>`).join("");
    const yearly = d.yearly.map((y) => `<tr><td>第 ${y.year} 年${y.beyond_step3_months ? "＊" : ""}</td><td class="n">${twd(y.gross_twd)}</td><td class="n">${twd(y.public_service_offset_twd + y.public_cash_subsidy_twd)}</td><td class="n">${twd(y.insurance_twd)}</td><td class="n">${twd(y.one_off_twd)}</td><td class="n"><b>${twd(y.net_twd)}</b></td><td class="n">${twd(y.nominal_base_twd)}</td><td class="n">${twd(y.nominal_stress_twd)}</td></tr>`).join("");
    const monthly = full && full.monthly ? `<details class="wb-details"><summary>逐月現金流（${full.monthly.length} 個月，後端原始資料）</summary><div class="wb-scroll"><table class="db"><thead><tr><th>月</th><th>階段</th><th>毛照護費</th><th>政府服務抵減</th><th>政府現金補助</th><th>保險（定期）</th><th>保險（一次）</th><th>一次性支出</th><th>自付淨需求</th></tr></thead><tbody>${full.monthly.map((r) => `<tr${r.beyond_step3 ? ' class="wb-beyond"' : ""}><td>${r.month}</td><td>${esc(r.phase_id)}</td><td class="n">${twd(r.gross_care_twd)}</td><td class="n">${twd(r.public_service_offset_twd)}</td><td class="n">${twd(r.public_cash_subsidy_twd)}</td><td class="n">${twd(r.recurring_insurance_used_twd)}</td><td class="n">${twd(r.lump_and_annual_insurance_twd)}</td><td class="n">${twd(r.one_off_expense_twd)}</td><td class="n"><b>${twd(r.net_cash_need_twd)}</b></td></tr>`).join("")}</tbody></table></div></details>` : "";
    const beyond = d.months_beyond_step3 ? `<div class="wb-note wb-limit"><b>超過 300 個月的部分為保守估算</b><br>第 301 個月起共 ${d.months_beyond_step3} 個月以毛照護費計（${twd(d.beyond_step3_gross_twd)}），不延長也不計入任何保險或政府給付；給付是否延續須人工確認。表中「＊」為含這些月份的年度。</div>` : "";
    return `<div class="wb-block">
      <h4>照護資金需求（詳細模式，來自 care_pipeline）</h4>
      <div class="wb-status">${esc(d.public_benefit_status.message)}</div>
      <div class="wb-status">${esc(d.insurance_status.message)}</div>
      ${kpis([["長期資金缺口（今日幣值，基準情境）", twd(d.funding_gap_twd), "累積自付淨需求的最高點"],
        ["含尚未核准的理賠", twd(d.funding_gap_expected_claims_twd), "敏感度"], ["含所有可能給付", twd(d.funding_gap_with_potential_twd), "敏感度，不可當保證"],
        ["未來 12 個月最高累積需求", twd(d.first_12m_peak_twd)], ["一次性支出合計", twd(d.one_off_total_twd), "已含於缺口，不另加"],
        ["照護期間", `${d.months_total} 個月`]])}
      <h4>成長率情境<span class="assume">模型假設，非官方統計</span></h4>
      ${kpis([[`基準 ${rate(ns.base.rate)}：名目自付總額`, twd(ns.base.total_twd), `累積最高 ${twd(ns.base.peak_cumulative_twd)}`],
        [`壓力測試 ${rate(ns.stress.rate)}：名目自付總額`, twd(ns.stress.total_twd), `累積最高 ${twd(ns.stress.peak_cumulative_twd)}`],
        ["今日幣值自付總額", twd(ns.today_value_total_twd)]])}
      <p class="cap">${esc(ns.note)}</p>
      ${beyond}
      <h4>各照護階段</h4>
      <div class="wb-scroll"><table class="db"><thead><tr><th>階段</th><th>月數</th><th>每月毛照護費</th><th>毛照護費合計</th><th>已確認政府給付</th><th>保險理賠</th><th>一次性支出</th><th>實際自付</th></tr></thead><tbody>${phase}</tbody></table></div>
      <details class="wb-details"><summary>逐年彙總（今日幣值＋2%／3% 名目）</summary><div class="wb-scroll"><table class="db"><thead><tr><th>年度</th><th>毛照護費</th><th>政府給付</th><th>保險</th><th>一次性</th><th>自付（今日幣值）</th><th>自付（基準名目）</th><th>自付（壓力名目）</th></tr></thead><tbody>${yearly}</tbody></table></div></details>
      ${monthly}
      <p class="cap">${esc(d.explanation)}</p>
      <p class="cap">近似值對照（非詳細結果，不可混用）：${esc(d.approximation.label)}，固定月額 ${twd(d.approximation.constant_monthly_twd)}。</p>
      ${limitsHtml(d.limitations)}${pendingHtml(b.pending_confirmation)}${reviewHtml(b.human_review_required)}${list("提醒", (b.warnings || []).slice(0, 8))}
      ${srcLine(b)}</div>`;
  }

  /* ---------- 金融商品組合（product_sets_plan） ---------- */
  /** 排序：先可行、再依方向代號；刻意不依銀行收益排序 */
  function productSetsView(envBody) {
    const d = envBody.data, cand = new Set(d.candidates || []);
    const sets = [...d.sets].sort((a, b) => (a.status === "feasible" ? 0 : 1) - (b.status === "feasible" ? 0 : 1) || String(a.set_id).localeCompare(String(b.set_id)));
    return { sets: sets.map((s) => ({ ...s, candidate: cand.has(s.set_id) })), ordering: "依可行性與方向代號排序，不依銀行收益排序" };
  }
  /** 銀行收益：新增收益＝信託管理費＋新申購基金通路費；既有基金留存另列，不加入新增；客戶待報價費用不重複加總 */
  function revenueView(set) {
    const r = set.revenue_breakdown;
    if (!r) return null;
    return { new_total: r.bank_new_revenue_annual_twd,
      new_rows: [["信託管理費（新成立信託）", r.trust_management_fee_twd], ["新申購基金通路服務費", r.new_fund_distribution_twd]],
      retained: { holdings: r.retained_fund_holdings_twd, fee: r.retained_fund_distribution_twd },
      client_cost: { confirmed: r.client_cost_confirmed_annual_twd, premiums: r.client_cost_premiums_annual_twd, requires_quote: r.client_cost_requires_quote },
      reconciles: r.reconciles_with_product_sets, basis: r.basis, notes: r.notes, insurance: r.insurance_commission, rates: r.rates };
  }
  function revenueHtml(set) {
    const v = revenueView(set);
    if (!v) return "";
    return `<div class="wb-rev"><b>銀行收益與客戶費用</b><span class="assume">${esc(v.basis)}</span>
      <table class="db"><tbody>${v.new_rows.map(([k, x]) => `<tr><td>${esc(k)}</td><td class="n">${twd(x)}／年</td></tr>`).join("")}
      <tr><td><b>銀行新增收益合計</b></td><td class="n"><b>${twd(v.new_total)}／年</b></td></tr>
      <tr><td>既有基金留存（不計入新增收益）</td><td class="n">資產 ${twd(v.retained.holdings)}；原有通路費 ${twd(v.retained.fee)}／年</td></tr>
      <tr><td>保險相關收益</td><td class="n">${esc(v.insurance)}</td></tr>
      <tr><td>客戶已確認費用</td><td class="n">${twd(v.client_cost.confirmed)}／年＋保費 ${twd(v.client_cost.premiums)}／年</td></tr>
      ${v.client_cost.requires_quote.map((q) => `<tr><td>客戶費用待報價：${esc(q.kind)}</td><td class="n">示範 ${twd(q.indicative_twd)}（與信託管理費同一筆，不重複加總）</td></tr>`).join("")}
      </tbody></table>${v.reconciles ? "" : `<p class="warn">收益拆分與後端總額不一致，請勿使用。</p>`}
      <p class="cap">${v.notes.map(esc).join(" ")}</p></div>`;
  }
  function productSetsHtml(env) {
    if (!env || !env.ok) return errorHtml(env);
    const b = env.body || env, d = b.data, v = productSetsView(b);
    const cards = v.sets.map((s) => {
      const m = s.metrics;
      return `<div class="wb-set ${s.status === "feasible" ? "ok" : "no"}">
        <h4>Set ${esc(s.set_id)}｜${esc(s.label)} <span class="pri ${s.status === "feasible" ? "低" : "高"}">${s.status === "feasible" ? "可行" : "不可行"}</span>${s.candidate ? ' <span class="pri 中">候選（未被其他方案支配）</span>' : ""}</h4>
        ${s.conflicts && s.conflicts.length ? `<div class="wb-note wb-limit"><b>不適用原因</b><ul>${s.conflicts.map((c) => `<li>${esc(c.code)}：${esc(c.detail)}</li>`).join("")}</ul></div>` : ""}
        ${kpis([["逐月現金流成功率", pct(m.plan_success_prob)], ["照護費 3% 壓力成功率", pct(m.care_growth_stress_success_prob)], ["12 個月內可用資產", twd(m.available_12m_twd)],
          ["流動月數", isNum(m.liquidity_months) ? `${m.liquidity_months} 個月` : "—"], ["模型風險分數", isNum(m.weighted_risk) ? String(m.weighted_risk) : "—", "非商品 RR 等級"], ["稅源覆蓋率", pct(m.estate_tax_liquidity_coverage)]])}
        ${s.earmarks.length ? `<table class="db"><thead><tr><th>目標專款</th><th>需求</th><th>已指定</th><th>工具</th></tr></thead><tbody>${s.earmarks.map((e) => `<tr><td>${esc(e.goal_id)}</td><td class="n">${twd(e.required_twd)}</td><td class="n">${twd(e.amount_twd)}${e.fully_funded ? "" : "（不足）"}</td><td>${esc(e.vehicle)}</td></tr>`).join("")}</tbody></table>` : ""}
        ${s.trusts.length ? `<p class="cap">信託規劃：${s.trusts.map((t) => `${esc(t.type)}（${esc(t.status)}${isNum(t.amount_twd) ? `，${twd(t.amount_twd)}` : ""}）`).join("；")}</p>` : ""}
        ${s.new_insurance_proposals.length ? `<p class="cap">新保單：${s.new_insurance_proposals.map((p) => `${esc(p.purpose)}需求 ${twd(p.need_twd)}，${p.counted ? "已計入" : "待核保與報價，未計入"}`).join("；")}</p>` : ""}
        ${m.cost_complete ? "" : `<p class="cap">成本不完整：${(m.cost_unknown_items || []).map(esc).join("、")}</p>`}
        ${revenueHtml(s)}
        <details class="wb-details"><summary>說明與取捨</summary><ul class="plain">${s.explanation.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details></div>`;
    }).join("");
    const c = d.care;
    return `<div class="wb-block"><h4>金融商品組合（詳細模式，來自 product_sets_plan）</h4>
      ${kpis([["照護資金需求（今日幣值）", twd(c.reserve_twd)], ["可行方案", d.feasible_sets.length ? d.feasible_sets.join("、") : "無"], ["結果", d.outcome === "feasible_sets_available" ? "有可行方案" : "沒有可行方案"]])}
      <p class="cap">照護需求來源：${esc(c.care_source)}（${esc(c.care_funding_id)}）。${esc(v.ordering)}。</p>
      ${d.no_solution_reason ? `<div class="wb-error">${esc(d.no_solution_reason.message)}</div>` : ""}
      ${list("資料待確認", (d.data_issues || []).filter((i) => i.severity !== "info").map((i) => `${i.code}：${i.detail}`), "wb-pending")}
      ${cards}
      <p class="cap">${esc(d.revenue_note)}</p>
      ${pendingHtml(b.pending_confirmation)}${reviewHtml(d.human_review_required || b.human_review_required)}
      ${srcLine(b)}</div>`;
  }

  /* ---------- AI 回答 ---------- */
  function bedrockStatusText(status, last) {
    if (last && last.body && last.body.bedrock === "called" && last.body.connected === true) return { level: "on", text: "已連上 Amazon Bedrock（最近一次回答由 Bedrock 產生）" };
    if (!status || !status.ok) return { level: "off", text: "無法取得 Bedrock 狀態（後端未連線）；後端計算工具也無法使用" };
    if (status.body.configured) return { level: "configured", text: "已設定 Bedrock（尚未驗證連線）" };
    return { level: "off", text: "Bedrock 未設定：AI 自由提問不可用；後端計算工具仍可使用" };
  }
  function agentReplyView(res) {
    if (!res || res.stale) return { kind: "stale" };
    const b = res.body || {};
    const extras = { pending: b.pending_confirmation || [], review: b.human_review_required || [], warnings: b.warnings || [], limitations: b.limitations || [],
      tools: (b.trace || []).map((t) => `${t.tool}${t.ok ? "" : "（失敗）"}`) };
    if (res.status === 503 || b.offline) return { kind: "offline", text: "Amazon Bedrock 尚未連線，AI 自由提問暫時無法使用。非 AI 的後端計算（照護資金、商品組合）仍可使用。", ...extras };
    if (!res.ok) return { kind: "error", text: `AI 無法回應（${(res.error || {}).code}）：${(res.error || {}).message || ""}`, ...extras };
    const source = b.bedrock === "mock" ? "MOCK 測試回答（非 Amazon Bedrock）" : "Amazon Bedrock";
    if (b.answer != null) return { kind: "verified", source, text: b.answer, check: b.amount_check, ...extras };
    if (b.answer_unverified != null) return { kind: "unverified", source, text: b.answer_unverified, check: b.amount_check, ...extras };
    return { kind: "error", text: (b.error && b.error.message) || "AI 沒有產生回答", ...extras };
  }
  function agentReplyHtml(v) {
    if (v.kind === "stale") return "";
    const head = { verified: `<div class="wb-tag ok">金額已核對工具結果｜${esc(v.source)}｜仍需顧問審核，不是正式金融建議</div>`,
      unverified: `<div class="wb-tag bad">未驗證：回答中有金額無法追溯到計算工具，不得作為正式金融建議｜${esc(v.source)}</div>`,
      offline: `<div class="wb-tag">Bedrock 未連線</div>`, error: `<div class="wb-tag bad">錯誤</div>` }[v.kind] || "";
    return `${head}<div class="wb-ans ${v.kind}">${esc(v.text)}</div>${v.tools && v.tools.length ? `<div class="tools">呼叫工具：${v.tools.map(esc).join("、")}</div>` : ""}
      ${limitsHtml(v.limitations)}${pendingHtml(v.pending)}${v.kind === "verified" || v.kind === "unverified" ? reviewHtml(v.review) : ""}${list("提醒", (v.warnings || []).slice(0, 5))}`;
  }

  /* ---------- 第四批：七步驟流程導覽 ---------- */
  // targets：依序找第一個「存在且可見」的元素；tab：要切換的分頁
  const FLOW = {
    quick: [
      { n: 1, title: "客戶建檔", tab: "tAgent", targets: ["agSlot"] },
      { n: 2, title: "健康與照護需求", tab: "tPlan", targets: ["sHealthCard", "sEmpty"] },
      { n: 3, title: "保障缺口", tab: "tPlan", targets: ["sTaxCard", "sEmpty"] },
      { n: 4, title: "信託與金融規劃", tab: "tMatch", targets: ["mFundCard"] },
      { n: 5, title: "方案比較", tab: "tMatch", targets: ["mEventsCard"] },
      { n: 6, title: "銀行商業價值", tab: "tMatch", targets: ["mContribCard"] },
      { n: 7, title: "顧問審核", tab: "tMatch", targets: ["mTodoCard"] },
    ],
    detailed: [
      { n: 1, title: "客戶建檔", tab: "tHouse", targets: ["hIntro"], note: "張氏案例資料來自後端登記的家戶案例" },
      { n: 2, title: "健康與照護需求", tab: "tHouse", targets: ["hCareCard"] },
      { n: 3, title: "保障缺口", tab: "tHouse", targets: ["hGapStatus", "hCareCard"] },
      { n: 4, title: "信託與金融規劃", tab: "tHouse", targets: ["hPsCard"] },
      { n: 5, title: "方案比較", tab: "tHouse", targets: ["hPsSets", "hPsCard"] },
      { n: 6, title: "銀行商業價值", tab: "tHouse", targets: ["hPsRevenue", "hPsCard"] },
      { n: 7, title: "顧問審核", tab: "tHouse", targets: ["hReview", "wbBar"] },
    ],
  };
  function flowSteps(mode) {
    return (FLOW[mode === "detailed" ? "detailed" : "quick"]).map((s) => ({ ...s, targets: [...s.targets] }));
  }

  /* ---------- 第四批：健康階段卡 ---------- */
  // 醫療健康狀態、意思能力／法律行為能力、核保、商品適合度與系統規劃限制分開呈現；不以健康狀態推論法律結論
  function healthStageView(health) {
    const h = ["healthy", "early_cognitive"].includes(health) ? health : "unknown";
    const medical = { healthy: "健康（依顧問輸入，需有文件佐證）", early_cognitive: "已確診認知退化初期（依診斷資料）", unknown: "未知（需進一步確認）" }[h];
    const capacity = h === "early_cognitive" ? "需人工審核：建議取得醫師意思能力評估，並由法律專業確認簽約方式" : "需人工審核：由醫師評估與法律專業確認，系統不自動判定";
    const rule = h === "healthy"
      ? "可納入新申購與新保單規劃（仍須通過 KYC、適合度評估與核保）"
      : "系統風險控管規則：本規劃不納入新申購與新投保。這是系統的保守規劃限制，不代表法律上禁止申購或投保；如有需要，由顧問依核保與法律審核另行評估";
    return { health: h, allows_new_in_plan: h === "healthy", rows: [
      ["醫療健康狀態", medical],
      ["意思能力與法律行為能力", capacity],
      ["新保單核保條件", h === "healthy" ? "依核保結果" : "依核保結果（需進一步確認）"],
      ["商品適合度", "需完成 KYC 風險屬性與適合度評估"],
      ["系統規劃限制", rule],
    ] };
  }
  function healthStageHtml(health) {
    const v = healthStageView(health);
    return `<h3>健康階段與規劃限制<small>醫療、意思能力、核保、適合度分開判斷</small></h3>
      <dl class="kv">${v.rows.map(([k, x]) => `<dt>${esc(k)}</dt><dd style="text-align:left">${esc(x)}</dd>`).join("")}</dl>`;
  }

  /* ---------- 第四批：基金標的與每年預留資金 ---------- */
  // picks 來自 products.js pickFunds；缺少淨值或匯率時不產生單位數，顯示原因
  function fundPickRows(picks, fx, navAsOf, fxAsOf) {
    return (picks || []).map((p) => {
      const rate = fx ? fx[p.ccy] : undefined;
      let units, unitsNote = "";
      if (!isNum(p.nav)) { units = null; unitsNote = "無參考淨值，無法估算單位數"; }
      else if (!isNum(rate)) { units = null; unitsNote = `缺少 ${p.ccy}／TWD 匯率，無法估算單位數`; }
      else units = isNum(p.units) ? p.units : null;
      return { code: p.code, name: p.name, ccy: p.ccy, nav: isNum(p.nav) ? p.nav : null,
        navText: isNum(p.nav) ? `${p.nav}（${p.ccy}，資料日 ${navAsOf || "未載明"}）` : "—（無參考淨值）",
        fxText: p.ccy === "TWD" ? "新臺幣計價" : isNum(rate) ? `${p.ccy}／TWD ${rate}（${fxAsOf || "日期未載明"}）` : `—（缺少 ${p.ccy} 匯率）`,
        amount: p.amount, units, unitsText: units === null ? `—（${unitsNote}）` : `約 ${units.toLocaleString("en-US")} 單位`,
        feeRate: p.fee_rate, fee: p.fee_cost };
    });
  }
  function fundPicksHtml(sp, fx) {
    const rows = sp.buckets.flatMap((b) => fundPickRows(b.picks, fx, sp.navAsOf, sp.fxAsOf).map((r) => ({ ...r, bucket: b.bucket })));
    return `<table class="db"><thead><tr><th>新申購示意標的</th><th>幣別／參考淨值</th><th>投入金額</th><th>估算單位數</th><th>申購手續費</th></tr></thead><tbody>${rows.map((r) => `<tr><td><b>${esc(r.name)}</b><br><small>代號 ${esc(r.code)}｜${esc(r.bucket)}</small></td><td>${esc(r.navText)}<br><small>${esc(r.fxText)}</small></td><td class="n">${twd(r.amount)}</td><td class="n">${esc(r.unitsText)}</td><td class="n">${twd(r.fee)}<br><small>示意費率 ${rate(r.feeRate)}</small></td></tr>`).join("") || `<tr><td colspan="5">沒有新申購金額</td></tr>`}</tbody></table>
      <p class="cap">示意標的：依類別取前兩檔，未做 KYC 與適合度評估，不構成正式推薦。申購手續費只計新申購部分，依各標的示意費率試算（客戶負擔），與銀行收益表的申購費收入假設不同口徑，不可相加。</p>`;
  }
  function reserveText(amount, years) {
    return { title: `每年預留資金試算（假設分 ${years} 年準備）`, amount,
      notes: ["實際保費須由保險公司核保及報價。", "預留資金不是已確認保費，也不是銀行收益。", "不計入正式商品組合（詳細模式）的保費結果。"] };
  }

  const api = { VERSION, esc, twd, wan, pct, unknownText, normalizeCtx, createStore, apiPayload, guard, normalize, createApi,
    flowSteps, healthStageView, healthStageHtml, fundPickRows, fundPicksHtml, reserveText,
    errorHtml, pendingHtml, reviewHtml, careFundingHtml, productSetsView, revenueView, revenueHtml, productSetsHtml,
    bedrockStatusText, agentReplyView, agentReplyHtml };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBWorkbench = api;
})(typeof window !== "undefined" ? window : globalThis);
