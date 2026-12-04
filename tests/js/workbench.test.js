// 前端共用模組 public/workbench.js 單元測試（node:test，不需安裝套件）。用法：node --test tests/js/workbench.test.js
// 後端回應以假的 fetch 模擬；真正的前後端串接見 integration.test.js。
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const W = require(path.join(__dirname, "..", "..", "public", "workbench.js"));

const Z = { client_id: "zhang_handout_2026", mode: "detailed", member_id: "mr", scenario_id: "sim_mr_dementia_at_70", label: "張氏夫婦" };
const LIN = { client_id: "C-0001", mode: "quick", label: "林先生" };
const CHEN = { client_id: "C-0002", mode: "quick", label: "陳先生" };

function fakeFetch(handler) {
  const calls = [];
  const f = async (url, init = {}) => {
    calls.push({ url, method: init.method, body: init.body ? JSON.parse(init.body) : null });
    const r = await handler(url, init, calls.length);
    return { status: r.status, json: async () => { if (r.body === undefined) throw new Error("not json"); return r.body; } };
  };
  f.calls = calls;
  return f;
}
const deferred = () => { let resolve; const p = new Promise((r) => (resolve = r)); return { p, resolve }; };

test("客戶狀態：切換客戶 epoch 加一；選同一位客戶不變；通知訂閱者", () => {
  const s = W.createStore(), seen = [];
  s.subscribe((c, e) => seen.push([c.client_id, e]));
  assert.equal(s.select(LIN), 1);
  assert.equal(s.select({ ...LIN }), 1);
  assert.equal(s.select(CHEN), 2);
  assert.equal(s.select(Z), 3);
  assert.deepEqual(seen, [["C-0001", 1], ["C-0002", 2], ["zhang_handout_2026", 3]]);
  assert.ok(s.isCurrent(3) && !s.isCurrent(2));
});

test("客戶狀態：詳細模式缺 member_id 或 scenario_id 時拒絕；缺 client_id 拒絕", () => {
  const s = W.createStore();
  assert.throws(() => s.select({ client_id: "zhang_handout_2026", mode: "detailed", member_id: "mr" }), { code: "context_invalid" });
  assert.throws(() => s.select({ mode: "quick" }), { code: "client_invalid" });
  assert.equal(s.current, null);
});

test("API 識別欄位：快速模式只有 client_id；詳細模式帶 member_id 與 scenario_id；瀏覽器內資料不能呼叫後端", () => {
  assert.deepEqual(W.apiPayload(LIN), { client_id: "C-0001" });
  assert.deepEqual(W.apiPayload(Z), { client_id: "zhang_handout_2026", member_id: "mr", scenario_id: "sim_mr_dementia_at_70" });
  assert.throws(() => W.apiPayload({ mode: "local", local_kind: "elder" }), { code: "no_backend_client" });
});

test("工具請求帶明確客戶識別", async () => {
  const f = fakeFetch(async () => ({ status: 200, body: { ok: true, data: {} } }));
  const api = W.createApi({ fetch: f });
  await api.tool(Z, "care_funding_pipeline", {}, { detail: "full" });
  await api.tool(CHEN, "estate_tax_estimate", { death_date: "2027-03-01" });
  assert.deepEqual(f.calls[0].body, { client_id: "zhang_handout_2026", member_id: "mr", scenario_id: "sim_mr_dementia_at_70", name: "care_funding_pipeline", args: {}, detail: "full" });
  assert.equal(f.calls[1].body.client_id, "C-0002");
  assert.equal(f.calls[1].body.member_id, undefined);
  assert.equal(f.calls[0].url, "/api/tool");
});

test("相同請求進行中只送一次；同一客戶內快取；切換客戶後快取清除", async () => {
  const d = deferred();
  const f = fakeFetch(async () => { await d.p; return { status: 200, body: { ok: true, data: { v: 1 } } }; });
  const store = W.createStore(); store.select(Z);
  const api = W.createApi({ fetch: f, store });
  const a = api.tool(Z, "product_sets_plan", { directions: ["A"] }), b = api.tool(Z, "product_sets_plan", { directions: ["A"] });
  assert.equal(api.inflightCount(), 1);
  d.resolve();
  const [ra, rb] = await Promise.all([a, b]);
  assert.equal(f.calls.length, 1);
  assert.ok(ra.ok && rb.ok);
  const rc = await api.tool(Z, "product_sets_plan", { directions: ["A"] });
  assert.equal(rc.cached, true);
  assert.equal(f.calls.length, 1);
  store.select(LIN); store.select(Z);
  await api.tool(Z, "product_sets_plan", { directions: ["A"] });
  assert.equal(f.calls.length, 2);
});

test("切換客戶後，舊客戶尚未完成的回應被丟棄", async () => {
  const d = deferred();
  const f = fakeFetch(async () => { await d.p; return { status: 200, body: { ok: true, data: { client: "zhang" } } }; });
  const store = W.createStore(); store.select(Z);
  const api = W.createApi({ fetch: f, store });
  const ep = store.epoch;
  const pending = W.guard(store, ep, api.tool(Z, "care_funding_pipeline"));
  store.select(LIN);
  d.resolve();
  assert.deepEqual(await pending, { stale: true });
  const ok = await W.guard(store, store.epoch, Promise.resolve({ ok: true }));
  assert.deepEqual(ok, { ok: true });
});

test("錯誤一律結構化：HTTP 錯誤、網路錯誤、非 JSON", async () => {
  const api = W.createApi({ fetch: fakeFetch(async () => ({ status: 400, body: { ok: false, error: { code: "client_invalid", message: "缺少 client_id" } } })) });
  const r1 = await api.tool(LIN, "plan_trust");
  assert.deepEqual([r1.ok, r1.status, r1.error.code], [false, 400, "client_invalid"]);
  const r2 = await W.createApi({ fetch: async () => { throw new TypeError("fetch failed"); } }).tool(LIN, "plan_trust");
  assert.deepEqual([r2.ok, r2.status, r2.error.code], [false, 0, "network_error"]);
  const r3 = await W.createApi({ fetch: fakeFetch(async () => ({ status: 502, body: undefined })) }).tool(LIN, "plan_trust");
  assert.equal(r3.error.code, "bad_response");
  const html = W.errorHtml(r1);
  assert.match(html, /client_invalid/);
  assert.match(html, /不會改用其他客戶資料/);
});

test("AI 回答：已驗證、未驗證、MOCK、離線、錯誤分開標示", () => {
  const base = { ok: true, status: 200 };
  const v1 = W.agentReplyView({ ...base, body: { ok: true, bedrock: "called", connected: true, answer: "缺口 100 元 [R1]", amount_check: { status: "passed" }, trace: [{ tool: "care_funding_pipeline", ok: true }] } });
  assert.equal(v1.kind, "verified");
  assert.equal(v1.source, "Amazon Bedrock");
  assert.match(W.agentReplyHtml(v1), /仍需顧問審核，不是正式金融建議/);
  const v2 = W.agentReplyView({ ...base, body: { ok: true, bedrock: "called", answer_unverified: "建議準備 12,345,678 元", amount_check: { status: "failed" } } });
  assert.equal(v2.kind, "unverified");
  const h2 = W.agentReplyHtml(v2);
  assert.match(h2, /未驗證/);
  assert.match(h2, /不得作為正式金融建議/);
  assert.doesNotMatch(h2, /金額已核對工具結果/);
  const v3 = W.agentReplyView({ ...base, body: { ok: true, bedrock: "mock", connected: false, answer: "x" } });
  assert.match(v3.source, /MOCK/);
  assert.doesNotMatch(v3.source, /^Amazon Bedrock$/);
  const v4 = W.agentReplyView({ ok: false, status: 503, body: { ok: false, offline: true, connected: false }, error: { code: "bedrock_not_configured" } });
  assert.equal(v4.kind, "offline");
  assert.match(v4.text, /非 AI 的後端計算/);
  const v5 = W.agentReplyView({ ok: false, status: 502, body: { ok: false }, error: { code: "bedrock_error", message: "Bedrock 呼叫失敗" } });
  assert.equal(v5.kind, "error");
  assert.equal(W.agentReplyView({ stale: true }).kind, "stale");
  const v6 = W.agentReplyView({ ...base, body: { ok: true, bedrock: "called", answer: "a", pending_confirmation: ["待確認甲"], limitations: [{ message: "限制乙" }], human_review_required: ["審核丙"] } });
  const h6 = W.agentReplyHtml(v6);
  for (const s of ["待確認甲", "限制乙", "審核丙"]) assert.match(h6, new RegExp(s));
});

test("Bedrock 狀態不假裝已連線", () => {
  assert.match(W.bedrockStatusText({ ok: true, body: { configured: true, connection_verified: false } }).text, /尚未驗證連線/);
  assert.match(W.bedrockStatusText({ ok: true, body: { configured: false } }).text, /後端計算工具仍可使用/);
  assert.match(W.bedrockStatusText({ ok: false }).text, /後端未連線/);
  const mock = { ok: true, body: { bedrock: "mock", connected: false } };
  assert.doesNotMatch(W.bedrockStatusText({ ok: true, body: { configured: true } }, mock).text, /已連上/);
  const real = { ok: true, body: { bedrock: "called", connected: true } };
  assert.match(W.bedrockStatusText({ ok: true, body: { configured: true } }, real).text, /已連上 Amazon Bedrock/);
});

function careEnv() {
  const msg = "尚未確認給付，本次未納入：案例沒有政府長照核定資料（不代表不符合長照資格）。";
  return { ok: true, status: 200, body: { ok: true, tool: "care_funding_pipeline", result_id: "cf-test", version: "care_pipeline/0.1",
    context: { client_id: "zhang_handout_2026", member_id: "mr", scenario_id: "sim_x" },
    pending_confirmation: ["待確認：KYC"], human_review_required: ["需顧問審核"], warnings: [],
    data: { funding_gap_twd: 1234567, funding_gap_expected_claims_twd: 1234567, funding_gap_with_potential_twd: 1000000,
      first_12m_peak_twd: 0, one_off_total_twd: 0, months_total: 310, months_beyond_step3: 10, beyond_step3_gross_twd: 300000,
      nominal_summary: { today_value_total_twd: 2000000, base: { rate: 0.02, total_twd: 2100000, peak_cumulative_twd: 2100000 },
        stress: { rate: 0.03, total_twd: 2200000, peak_cumulative_twd: 2200000 }, note: "名目金額：只對毛照護費套用成長率" },
      by_phase: [{ phase_id: "<b>a</b>", months: 310, gross_care_monthly_twd: 30000, gross_total_twd: 9300000, public_service_offset_total_twd: 0,
        public_cash_subsidy_total_twd: 0, insurance_recurring_used_total_twd: 0, insurance_lump_total_twd: 0, one_off_total_twd: 0,
        net_need_total_twd: 9300000, months_beyond_step3: 10 }],
      yearly: [{ year: 26, gross_twd: 300000, public_service_offset_twd: 0, public_cash_subsidy_twd: 0, insurance_twd: 0, one_off_twd: 0,
        net_twd: 300000, nominal_base_twd: 400000, nominal_stress_twd: 500000, beyond_step3_months: 10 }],
      public_benefit_status: { code: "none_provided", message: msg }, insurance_status: { code: "none_provided", message: "目前成員沒有保單條款資料" },
      explanation: "資金缺口＝…", approximation: { label: "近似估算", constant_monthly_twd: 30000 },
      limitations: [{ code: "beyond_step3_horizon", message: "第 301 個月起超出 STEP 3 已驗證期間" }] },
    full_result: { monthly: [{ month: 301, phase_id: "a", gross_care_twd: 30000, public_service_offset_twd: 0, public_cash_subsidy_twd: 0,
      recurring_insurance_used_twd: 0, lump_and_annual_insurance_twd: 0, one_off_expense_twd: 0, net_cash_need_twd: 30000, beyond_step3: true }] } } };
}

test("照護資金畫面：直接顯示後端金額；未核定給付不寫成不符合資格；標示 300 個月限制與成長率假設", () => {
  const html = W.careFundingHtml(careEnv());
  assert.match(html, /1,234,567 元/);
  assert.match(html, /尚未確認給付，本次未納入/);
  assert.doesNotMatch(html, /(?<!不代表)不符合長照資格/);
  assert.match(html, /超過 300 個月的部分為保守估算/);
  assert.match(html, /模型假設，非官方統計/);
  assert.match(html, /基準 2%/);
  assert.match(html, /壓力測試 3%/);
  assert.match(html, /逐月現金流（1 個月/);
  assert.match(html, /&lt;b&gt;a&lt;\/b&gt;/);  // 內容一律跳脫
  assert.doesNotMatch(html, /<b>a<\/b>/);
  assert.match(html, /待確認：KYC/);
  assert.match(html, /cf-test/);
  assert.match(W.careFundingHtml({ ok: false, error: { code: "timeout", message: "等候超過" } }), /timeout/);
});

function setsEnv() {
  const rb = (trust, nf, old) => ({ bank_new_revenue_annual_twd: trust + nf, trust_management_fee_twd: trust, new_fund_distribution_twd: nf,
    new_fund_holdings_twd: nf * 200, retained_fund_holdings_twd: old * 200, retained_fund_distribution_twd: old,
    insurance_commission: "未估：新保單須核保與報價後才能計入", reconciles_with_product_sets: true,
    client_cost_confirmed_annual_twd: 0, client_cost_premiums_annual_twd: 0,
    client_cost_requires_quote: trust ? [{ kind: "trust_management_fee", indicative_twd: trust }] : [], rates: {}, basis: "示範估算（引擎假設費率，非華南正式費率）", notes: ["既有基金留存只列示"] });
  const set = (id, status, trust, nf, old) => ({ set_id: id, label: `方向 ${id}`, status, is_baseline: id === "A", conflicts: status === "feasible" ? [] : [{ code: "liquidity_committed_12m", detail: "12 個月流動性不足" }],
    metrics: { plan_success_prob: 0.9 }, bank_revenue_estimate: {}, revenue_breakdown: rb(trust, nf, old), earmarks: [], trusts: [], new_insurance_proposals: [], explanation: [] });
  return { ok: true, status: 200, body: { ok: true, tool: "product_sets_plan", result_id: "ps-test", version: "v", context: { client_id: "zhang_handout_2026" },
    data: { sets: [set("E", "infeasible", 900000, 900000, 0), set("C", "feasible", 30000, 10000, 50000), set("A", "feasible", 0, 0, 50000)],
      candidates: ["C"], feasible_sets: ["A", "C"], outcome: "feasible_sets_available", no_solution_reason: null,
      care: { reserve_twd: 1234567, care_source: "care_pipeline", care_funding_id: "cf-test" }, data_issues: [], revenue_note: "收益不是排序依據", human_review_required: [] } } };
}

test("商品組合：先依可行性排序，不依銀行收益排序；不可行方案列出原因", () => {
  const v = W.productSetsView(setsEnv().body);
  assert.deepEqual(v.sets.map((s) => s.set_id), ["A", "C", "E"]);  // E 收益最高但不可行，排最後
  const html = W.productSetsHtml(setsEnv());
  assert.match(html, /12 個月流動性不足/);
  assert.match(html, /1,234,567 元/);
  assert.match(html, /不依銀行收益排序/);
});

test("銀行收益：新增收益＝信託管理費＋新申購基金通路費；既有留存不計入；待報價客戶費用不重複加總", () => {
  const c = setsEnv().body.data.sets.find((s) => s.set_id === "C");
  const v = W.revenueView(c);
  assert.equal(v.new_total, 30000 + 10000);
  assert.equal(v.new_rows.reduce((s, [, x]) => s + x, 0), v.new_total);
  assert.equal(v.retained.fee, 50000);
  assert.notEqual(v.new_total, 30000 + 10000 + 50000);
  const html = W.revenueHtml(c);
  assert.match(html, /既有基金留存（不計入新增收益）/);
  assert.match(html, /與信託管理費同一筆，不重複加總/);
  assert.match(html, /示範估算/);
});

test("未知資料顯示為未知，不顯示為否", () => {
  assert.equal(W.unknownText(undefined), "未知（待確認）");
  assert.equal(W.unknownText(null), "未知（待確認）");
  assert.equal(W.unknownText(false), "否");
  assert.equal(W.unknownText(true), "是");
  assert.equal(W.twd(undefined), "—");
});
