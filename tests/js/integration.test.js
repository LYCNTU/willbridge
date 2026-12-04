// 前端與 Python 後端整合測試：啟動本機 scripts/dev_server.py，用 public/workbench.js 呼叫真正的 /api/tool、/api/agent、/api/extract。
// 需要 Python（py 啟動器或 WB_PYTHON 指定的 python.exe）。預設略過；設定 WB_INTEGRATION=1 才執行：
//   $env:WB_INTEGRATION = "1"; node --test tests/js/integration.test.js
// 不連 AWS；會清除子程序環境中的 BEDROCK_MODEL_ID 與 WILLBRIDGE_API_TOKEN，所以 Bedrock 一律為未設定狀態。
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn, execFileSync } = require("node:child_process");
const ROOT = path.join(__dirname, "..", "..");
const W = require(path.join(ROOT, "public", "workbench.js"));

const RUN = process.env.WB_INTEGRATION === "1";
const Z = { client_id: "zhang_handout_2026", mode: "detailed", member_id: "mr", scenario_id: "sim_mr_dementia_at_70" };
const LIN = { client_id: "C-0001", mode: "quick" }, CHEN = { client_id: "C-0002", mode: "quick" };

function pythonExe() {
  if (process.env.WB_PYTHON) return process.env.WB_PYTHON;
  // 直接啟動 python.exe（不經 py 啟動器），測試結束時才能確實關閉伺服器
  return execFileSync("py", ["-c", "import sys; print(sys.executable)"], { encoding: "utf8" }).trim();
}
async function waitFor(url, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { const r = await fetch(url); if (r.status === 200) return; } catch (e) { /* 尚未啟動 */ }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error(`後端 ${ms / 1000} 秒內沒有啟動：${url}`);
}

test("前端 × Python 後端整合", { skip: RUN ? false : "設定 WB_INTEGRATION=1 才執行（需要 Python 後端）", timeout: 600000 }, async (t) => {
  const port = 8700 + Math.floor(Math.random() * 200);
  const env = { ...process.env, PYTHONDONTWRITEBYTECODE: "1", PYTHONIOENCODING: "utf-8" };
  delete env.BEDROCK_MODEL_ID; delete env.BEDROCK_MEDIA_MODEL_ID; delete env.WILLBRIDGE_API_TOKEN;
  const srv = spawn(pythonExe(), ["-B", path.join(ROOT, "scripts", "dev_server.py"), String(port)], { cwd: ROOT, env, stdio: "ignore" });
  t.after(() => srv.kill());
  const base = `http://127.0.0.1:${port}`;
  await waitFor(`${base}/api/tool`, 30000);
  const store = W.createStore();
  const api = W.createApi({ fetch: globalThis.fetch, base, store, timeoutMs: 300000 });
  const raw = async (p, body) => { const r = await fetch(base + p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); return [r.status, await r.json()]; };

  await t.test("客戶清單來自後端，家戶案例附成員與情境", async () => {
    const idx = await api.toolIndex();
    assert.ok(idx.ok);
    assert.deepEqual(idx.body.clients.map((c) => c.client_id).sort(), ["C-0001", "C-0002", "zhang_handout_2026"]);
    const z = idx.body.clients.find((c) => c.client_id === "zhang_handout_2026");
    assert.ok(z.scenarios.some((s) => s.id === Z.scenario_id && s.member === "mr"));
  });

  await t.test("缺少客戶識別或模型夾帶其他客戶時被拒絕", async () => {
    const [s1, b1] = await raw("/api/tool", { name: "plan_trust", args: {} });
    assert.deepEqual([s1, b1.error.code], [400, "client_invalid"]);
    const [s2, b2] = await raw("/api/tool", { client_id: "C-0001", name: "estate_tax_estimate", args: { client_id: "C-0002" } });
    assert.deepEqual([s2, b2.error.code], [400, "forbidden_argument"]);
    const [s3, b3] = await raw("/api/tool", { client_id: "zhang_handout_2026", name: "care_funding_pipeline", args: {} });
    assert.deepEqual([s3, b3.error.code], [400, "context_invalid"]);
  });

  await t.test("林董與陳董的結果不混用", async () => {
    store.select(LIN);
    const a = await api.tool(LIN, "estate_tax_estimate", { death_date: "2027-03-01" });
    store.select(CHEN);
    const b = await api.tool(CHEN, "estate_tax_estimate", { death_date: "2027-03-01" });
    assert.deepEqual([a.body.context.client_id, a.body.data.estate_tax.gross_estate], ["C-0001", 205000000]);
    assert.deepEqual([b.body.context.client_id, b.body.data.estate_tax.gross_estate], ["C-0002", 275000000]);
    assert.ok(b.body.pending_confirmation.some((x) => /trust_supervisor/.test(x)));
    const p = await api.tool(CHEN, "get_client_profile");
    assert.equal("trust_supervisor" in p.body.data.client_record.wishes, false);
  });

  let care;
  await t.test("張姓照護資金：畫面金額＝後端結果；未核定給付不寫成不符合資格", async () => {
    store.select(Z);
    care = await api.tool(Z, "care_funding_pipeline", {}, { detail: "full" });
    assert.ok(care.ok, JSON.stringify(care.error));
    const d = care.body.data, html = W.careFundingHtml(care);
    assert.equal(care.body.full_result.monthly.length, 300);
    for (const v of [d.funding_gap_twd, d.nominal_summary.base.total_twd, d.nominal_summary.stress.total_twd]) assert.ok(html.includes(W.twd(v)), W.twd(v));
    assert.match(html, /尚未確認給付，本次未納入/);
    assert.equal(d.public_benefit_status.code, "none_provided");
    assert.equal(care.body.context.member_id, "mr");
    const again = await api.tool(Z, "care_funding_pipeline", {}, { detail: "full" });
    assert.equal(again.cached, true);  // 同一客戶不重複執行昂貴計算
  });

  await t.test("300 個月以上的情境顯示保守估算與限制", async () => {
    const ctx = { ...Z, scenario_id: "sim_mr_dementia_at_70_to_90" };
    store.select(ctx);
    const r = await api.tool(ctx, "care_funding_pipeline", {}, { detail: "full" });
    assert.equal(r.body.data.months_beyond_step3, 60);
    assert.match(W.careFundingHtml(r), /超過 300 個月的部分為保守估算/);
  });

  await t.test("商品組合使用同一份照護資金結果；收益拆分與後端一致", async () => {
    store.select(Z);
    const ps = await api.tool(Z, "product_sets_plan", { directions: ["A", "C"] });
    assert.ok(ps.ok, JSON.stringify(ps.error));
    assert.equal(ps.body.data.care.care_funding_id, care.body.result_id);
    assert.equal(ps.body.data.care.reserve_twd, care.body.data.funding_gap_twd);
    const html = W.productSetsHtml(ps);
    for (const s of ps.body.data.sets) {
      const rb = s.revenue_breakdown;
      assert.ok(rb.reconciles_with_product_sets);
      assert.equal(rb.bank_new_revenue_annual_twd, rb.trust_management_fee_twd + rb.new_fund_distribution_twd);
      assert.ok(html.includes(W.twd(rb.bank_new_revenue_annual_twd)));
    }
  });

  await t.test("切換客戶時，舊客戶尚未完成的回應被丟棄", async () => {
    store.select(Z);
    const ep = store.epoch;
    const pending = W.guard(store, ep, api.tool(Z, "product_sets_data_issues", {}, { noCache: true }));
    store.select(LIN);
    assert.deepEqual(await pending, { stale: true });
  });

  await t.test("Bedrock 未設定：狀態不假裝連線；AI 回覆離線；非 AI 計算仍可用", async () => {
    const st = await api.agentStatus();
    assert.equal(st.body.connection_verified, false);
    assert.match(W.bedrockStatusText(st).text, /未設定/);
    const ag = await api.agent(LIN, "林董的遺產稅？");
    assert.equal(ag.status, 503);
    const v = W.agentReplyView(ag);
    assert.equal(v.kind, "offline");
    assert.doesNotMatch(W.agentReplyHtml(v), /Amazon Bedrock（最近一次/);
    const [s, b] = await raw("/api/agent", { message: "x" });
    assert.deepEqual([s, b.error.code], [400, "client_invalid"]);
    const calc = await api.tool(LIN, "tax_risk_lint");
    assert.ok(calc.ok);
  });

  await t.test("/api/extract 路由存在；未設定 Bedrock 時回 503，不假裝讀取", async () => {
    const [s, b] = await raw("/api/extract", { name: "x.pdf", mime: "application/pdf", b64: "AA==" });
    assert.deepEqual([s, b.offline], [503, true]);
  });

  await t.test("靜態頁面可由本機伺服器載入", async () => {
    for (const p of ["/", "/hncb.html", "/workbench.js", "/engine.js"]) {
      const r = await fetch(base + p);
      assert.equal(r.status, 200, p);
    }
    const html = await (await fetch(base + "/")).text();
    assert.match(html, /workbench\.js/);
  });
});
