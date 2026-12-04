// 第四批：流程導覽、健康階段卡、基金示意標的與單位換算、每年預留資金用語。用法：node --test tests/js/batch4.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const PUB = path.join(__dirname, "..", "..", "public");
global.WB = require(path.join(PUB, "engine.js"));
const MP = require(path.join(PUB, "products.js"));
const W = require(path.join(PUB, "workbench.js"));
const chen = require(path.join(__dirname, "..", "..", "data", "demo_client_chen.json"));
const lin = require(path.join(__dirname, "..", "..", "data", "demo_client.json"));

const ORDER = ["客戶建檔", "健康與照護需求", "保障缺口", "信託與金融規劃", "方案比較", "銀行商業價值", "顧問審核"];
const TABS = new Set(["tAgent", "tPlan", "tHouse", "tMatch", "tFlow", "tROI", "tAI"]);

test("七步驟流程導覽：兩種模式同樣順序；快速模式對應既有分頁，詳細模式對應家戶詳細規劃", () => {
  for (const mode of ["quick", "detailed"]) {
    const s = W.flowSteps(mode);
    assert.deepEqual(s.map((x) => x.title), ORDER);
    assert.deepEqual(s.map((x) => x.n), [1, 2, 3, 4, 5, 6, 7]);
    s.forEach((x) => { assert.ok(TABS.has(x.tab), x.tab); assert.ok(x.targets.length >= 1); });
  }
  const q = W.flowSteps("quick"), d = W.flowSteps("detailed");
  assert.deepEqual(q.slice(1, 3).map((x) => x.tab), ["tPlan", "tPlan"]);
  assert.ok(q.slice(3).every((x) => x.tab === "tMatch"));
  assert.ok(d.slice(1).every((x) => x.tab === "tHouse"));
  assert.deepEqual(W.flowSteps("local").map((x) => x.tab), q.map((x) => x.tab));  // 瀏覽器內資料走快速模式
  q[0].targets.push("x");
  assert.notDeepEqual(W.flowSteps("quick")[0].targets, q[0].targets);  // 回傳副本
});

test("健康階段卡：醫療、意思能力、核保、適合度分開；不以健康狀態下法律結論；未知不填否", () => {
  for (const h of ["healthy", "early_cognitive", "unknown", undefined, "guess"]) {
    const v = W.healthStageView(h);
    assert.equal(v.rows.length, 5);
    const map = Object.fromEntries(v.rows);
    assert.ok(v.rows.every(([, x]) => x !== "否" && x !== "是"));
    assert.match(map["意思能力與法律行為能力"], /需人工審核/);
    assert.match(map["新保單核保條件"], /依核保結果/);
    assert.match(map["商品適合度"], /KYC/);
    assert.equal(v.allows_new_in_plan, h === "healthy");
    if (h !== "healthy") assert.match(map["系統規劃限制"], /系統風險控管規則.*不代表法律上禁止/);
    assert.doesNotMatch(map["系統規劃限制"], /^(禁止|不得|不可)/);
  }
  assert.equal(Object.fromEntries(W.healthStageView("unknown").rows)["醫療健康狀態"], "未知（需進一步確認）");
  assert.equal(W.healthStageView("guess").health, "unknown");
});

test("新申購示意標的：申購手續費只計新申購；既有轉入不申購；金額加總一致", () => {
  const r = WB.plan(chen, { care_monthly: 250000, care_years: 20 }, {}, "healthy", "2026-12-01", true);
  const fp = MP.fundInsurancePlan(chen, r, "healthy");
  const sp = MP.subscriptionPlan(fp);
  assert.ok(sp.newSub > 0);
  assert.equal(sp.fromExisting, fp.fromExisting);
  assert.equal(sp.buckets.reduce((s, b) => s + b.amount, 0), fp.newSub);
  sp.buckets.forEach((b) => assert.equal(b.picks.reduce((s, p) => s + p.amount, 0), b.amount));
  const fees = sp.buckets.flatMap((b) => b.picks).map((p) => { assert.equal(p.fee_cost, Math.round(p.amount * p.fee_rate)); return p.fee_cost; });
  assert.equal(sp.subFee, fees.reduce((a, b) => a + b, 0));
  // 舊版 fp.buyFee 以全部基金（含既有轉入）計算申購費；新呈現只計新申購，因此不會更高
  assert.ok(sp.subFee <= fp.buyFee);
  assert.equal(sp.navAsOf, "2026-11-30");
});

test("幣別與單位換算：有淨值與匯率才估單位數；缺淨值或缺匯率顯示原因，不產生數值", () => {
  const r = WB.plan(chen, { care_monthly: 250000, care_years: 20 }, {}, "healthy", "2026-12-01", true);
  const sp = MP.subscriptionPlan(MP.fundInsurancePlan(chen, r, "healthy"));
  const picks = sp.buckets.flatMap((b) => b.picks);
  const rows = W.fundPickRows(picks, MP.FX, sp.navAsOf, sp.fxAsOf);
  rows.forEach((row, i) => {
    const p = picks[i];
    if (p.nav == null) { assert.equal(row.units, null); assert.match(row.unitsText, /無參考淨值/); }
    else { assert.equal(row.units, +(p.amount / (p.nav * MP.FX[p.ccy])).toFixed(0)); assert.match(row.navText, /資料日 2026-11-30/); }
  });
  const fake = [{ code: "X1", name: "測試基金（虛構）", ccy: "EUR", nav: 10, units: 999, amount: 1000, fee_rate: 0.01, fee_cost: 10 },
    { code: "X2", name: "測試 ETF（虛構）", ccy: "TWD", nav: null, units: null, amount: 1000, fee_rate: 0.001, fee_cost: 1 }];
  const [eur, etf] = W.fundPickRows(fake, { TWD: 1 }, "2026-11-30", "2026-11-30");
  assert.equal(eur.units, null);
  assert.match(eur.unitsText, /缺少 EUR／TWD 匯率/);
  assert.match(eur.fxText, /缺少 EUR 匯率/);
  assert.equal(etf.units, null);
  assert.match(etf.navText, /無參考淨值/);
  const html = W.fundPicksHtml({ buckets: [{ bucket: "<x>", picks: fake }], navAsOf: "2026-11-30", fxAsOf: "2026-11-30" }, { TWD: 1 });
  assert.match(html, /示意標的：依類別取前兩檔，未做 KYC 與適合度評估，不構成正式推薦/);
  assert.match(html, /&lt;x&gt;/);
  assert.doesNotMatch(html, /999/);
});

test("subscriptionPlan 不改變既有快速模式結果（收益口徑不變）", () => {
  const r = WB.plan(chen, { care_monthly: 250000, care_years: 20 }, {}, "healthy", "2026-12-01", true);
  const before = JSON.stringify([MP.fundInsurancePlan(chen, r, "healthy"), MP.clientContribution(chen, r, "healthy")]);
  MP.subscriptionPlan(MP.fundInsurancePlan(chen, r, "healthy"));
  assert.equal(JSON.stringify([MP.fundInsurancePlan(chen, r, "healthy"), MP.clientContribution(chen, r, "healthy")]), before);
});

test("每年預留資金：不稱為保費；說明需核保報價、不是銀行收益、不計入正式商品組合", () => {
  const v = W.reserveText(1234567, 6);
  assert.equal(v.title, "每年預留資金試算（假設分 6 年準備）");
  assert.doesNotMatch(v.title, /保費/);
  const t = v.notes.join("");
  assert.match(t, /保險公司核保及報價/);
  assert.match(t, /不是已確認保費，也不是銀行收益/);
  assert.match(t, /不計入正式商品組合/);
});

test("已確診客戶：不提出新申購示意標的（系統規劃限制）", () => {
  const r = WB.plan(lin, {}, {}, "early_cognitive", "2026-12-01", true);
  const fp = MP.fundInsurancePlan(lin, r, "early_cognitive");
  assert.equal(W.healthStageView("early_cognitive").allows_new_in_plan, false);
  assert.ok(fp.noNew);
  assert.equal(fp.lifePremium, 0);
});
