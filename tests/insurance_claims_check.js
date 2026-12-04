"use strict";
/* 保險給付狀態回歸檢查（第一批：任務 2、3）。
 * 執行：node tests/insurance_claims_check.js
 * 只載入 public/health.js（含 engine.js、products.js、care.js），不需要瀏覽器、網路或 AWS。
 * 所有客戶與保單皆為虛構示範資料。 */
const assert = require("assert");
const H = require("../public/health.js");

const LIFE = { name: "定期壽險", type: "life", sum_assured: 5e6, confirmed: true };
const client = (policies) => ({ id: "T", name: "測試客戶（虛構）", age: 65, sex: "M",
  finance: { deposits: 12e6, funds: 15e6, bonds: 3e6, realEstateHome: 25e6, realEstateOther: 0, liabilities: 0, monthlyIncome: 20000, monthlyLiving: 80000, policies: [LIFE, ...policies] },
  family: { spouse: true, children: 2, careCapacity: "enough", carePreference: "home" }, goals: { riskTolerance: 3, legacyTarget: 1e7, successTarget: 0.85 } });
const scenario = (id, extra) => Object.assign({ scenarioId: id, scenarioName: id, chronicLoad: 0, chronicCount: 0, horizonAge: 80, phases: [], oneTime: [] }, extra);
const ACUTE = scenario("C", { oneTime: [{ year: 2, cost: "acute_event", label: "重大疾病住院與手術" }] });
const ASSIST = scenario("D", { oneTime: [{ year: 2, cost: "assistive", label: "輔具與居家無障礙改善" }] });
const LTC = scenario("D", { phases: [{ from: 1, years: 3, cost: "home_care", label: "居家照護", ltc: 5 }] });
const run = (policies, sc) => {
  const c = client(policies), cost = H.estimateHealthcareCosts(sc, c, {}), cf = H.calculateLifetimeCashflow(c, cost, H.currentAllocation(c), {}, {});
  return { c, cost, cf, ins: cf.rows.reduce((s, r) => s + r.insurance, 0) };
};
const med = (extra) => Object.assign({ name: "醫療險", type: "medical", lump_sum: 300000 }, extra);
const ltc = (extra) => Object.assign({ name: "長照險", type: "ltc", monthly_benefit: 30000 }, extra);

let failed = 0;
const t = (name, fn) => { try { fn(); console.log("  ok   " + name); } catch (e) { failed++; console.log("  FAIL " + name + "\n       " + (e && e.message)); } };

t("沒有任何狀態的醫療險（預設 held）不抵扣", () => {
  const r = run([med()], ACUTE);
  assert.strictEqual(H.claimState(med()), "held");
  assert.strictEqual(r.ins, 0);
});
t("四種狀態：只有 confirmed／approved 抵扣", () => {
  for (const [s, want] of [["held", 0], ["possible", 0], ["confirmed", 300000], ["approved", 300000]]) {
    assert.strictEqual(run([med({ claimStatus: s })], ACUTE).ins, want, s);
    assert.strictEqual(H.claimCounts(med({ claimStatus: s })), want > 0, s);
  }
});
t("有 oneTime 支出不代表理賠：輔具情境即使已確認適用也不抵扣（預設只涵蓋重大疾病住院／手術）", () => {
  const r = run([med({ claimStatus: "confirmed" })], ASSIST);
  assert.ok(r.cost.years[2].oneTime > 0, "情境應有輔具支出");
  assert.strictEqual(r.ins, 0);
});
t("條款已載明涵蓋輔具（covers 含 assistive）才抵扣輔具支出", () => {
  assert.strictEqual(run([med({ claimStatus: "confirmed", covers: ["acute_event", "assistive"] })], ASSIST).ins, 300000);
  assert.strictEqual(run([med({ claimStatus: "confirmed", covers: ["assistive"] })], ACUTE).ins, 0);
});
t("舊資料 confirmed:true → confirmed（相容）；confirmed:false 或沒有 → held", () => {
  assert.strictEqual(H.claimState(med({ confirmed: true })), "confirmed");
  assert.strictEqual(run([med({ confirmed: true })], ACUTE).ins, 300000);
  assert.strictEqual(run([med({ confirmed: true })], ASSIST).ins, 0);
  assert.strictEqual(run([med({ confirmed: false })], ACUTE).ins, 0);
});
t("claimStatus 優先於舊的 confirmed 布林值", () => {
  assert.strictEqual(H.claimState(med({ claimStatus: "possible", confirmed: true })), "possible");
  assert.strictEqual(run([med({ claimStatus: "held", confirmed: true })], ACUTE).ins, 0);
});
t("一次性支出記錄類別（oneTimeItems）", () => {
  const items = run([], ACUTE).cost.years[2].oneTimeItems;
  assert.strictEqual(items.length, 1);
  assert.strictEqual(items[0].cost, "acute_event");
});
t("每張醫療險各抵扣一次，不會每年重複", () => {
  const sc = scenario("C", { oneTime: [{ year: 1, cost: "acute_event", label: "a" }, { year: 4, cost: "acute_event", label: "b" }] });
  assert.strictEqual(run([med({ claimStatus: "confirmed" })], sc).ins, 300000);
  assert.strictEqual(run([med({ claimStatus: "confirmed" }), med({ name: "醫療險二", claimStatus: "approved", lump_sum: 100000 })], sc).ins, 400000);
});
t("現金流回報每張保單的狀態與是否計入（insuranceCounting）", () => {
  const rows = run([med({ claimStatus: "possible" }), ltc({ claimStatus: "approved" })], ACUTE).cf.insuranceCounting;
  const by = Object.fromEntries(rows.map((x) => [x.type, x]));
  assert.deepStrictEqual([by.medical.state, by.medical.counted, by.ltc.state, by.ltc.counted], ["possible", false, "approved", true]);
  assert.deepStrictEqual(by.medical.covers, ["acute_event"]);
});
t("長照險：held／possible 不計入，confirmed／approved 每個照護年計入月給付×12", () => {
  assert.strictEqual(run([ltc({ claimStatus: "held" })], LTC).ins, 0);
  assert.strictEqual(run([ltc({ claimStatus: "possible" })], LTC).ins, 0);
  assert.strictEqual(run([ltc({ claimStatus: "confirmed" })], LTC).ins, 3 * 30000 * 12);
  assert.strictEqual(run([ltc({ confirmed: true })], LTC).ins, 3 * 30000 * 12);
});
t("ltcBenefitIfApprovedTotal 只是假設性估算：有基準說明，且不進入現金流", () => {
  const r = run([], LTC);
  assert.ok(r.cost.ltcBenefitIfApprovedTotal > 0);
  assert.strictEqual(r.cost.ltcBenefitIfApprovedTotal, 3 * 12 * r.cost.costTable.ltc_benefit_cms5);
  assert.ok(/未核定/.test(r.cost.ltcBenefitBasis) && /今日幣值/.test(r.cost.ltcBenefitBasis) && /不可與名目費用相減/.test(r.cost.ltcBenefitBasis));
  assert.strictEqual(r.ins, 0, "沒有已確認保單時，現金流的保險欄必須為 0，不能含假設性給付");
});
t("analyzeInsuranceGap：只扣已確認且涵蓋重大疾病的醫療險；其餘列為待確認", () => {
  const gap = (policies) => { const x = run(policies, ACUTE); return H.analyzeInsuranceGap(x.c, null, [x.cost], [x.cf]); };
  const need = gap([]).gaps.find((g) => g.need === "突發重大疾病").gapLump;
  assert.ok(need > 300000);
  const held = gap([med({ claimStatus: "held" })]);
  assert.strictEqual(held.gaps[0].gapLump, need);
  assert.deepStrictEqual(held.unconfirmed, ["醫療險"]);
  assert.strictEqual(held.unconfirmedDetail[0].state, "held");
  assert.strictEqual(gap([med({ claimStatus: "confirmed" })]).gaps[0].gapLump, need - 300000);
  assert.strictEqual(gap([med({ claimStatus: "confirmed", covers: ["assistive"] })]).gaps[0].gapLump, need);
});
t("detectMissingInformation：未確認的醫療險／長照險會列為待確認，確認後消失", () => {
  const hp = { fields: {}, person: { age: 65 }, icope: {}, pendingRecords: [] };
  const ids = (policies) => H.detectMissingInformation({ client: client(policies), provided: {}, icope: {} }, hp).items.map((x) => x.id);
  assert.ok(ids([med()]).includes("medicalPolicyConfirm"));
  assert.ok(ids([ltc({ claimStatus: "possible" })]).includes("ltcPolicyConfirm"));
  assert.ok(!ids([med({ claimStatus: "confirmed" }), ltc({ claimStatus: "approved" })]).some((x) => /PolicyConfirm/.test(x)));
});

console.log(failed ? `\n${failed} 項失敗` : "\n全部通過");
process.exit(failed ? 1 : 0);
