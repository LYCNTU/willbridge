"use strict";
/* 健康判讀規則與費率覆寫的回歸檢查。
 * 執行：node tests/health_rules_check.js
 * 檢查範圍：health_rules.js 的來源資料與國健署門檻邊界值、缺值不當成正常、health.js 如何使用它、costOverrides 只套用一次。
 * 不代表臨床驗證：只驗證程式實作與國健署頁面（開發時已讀取）一致；其他門檻本來就標示為待查證。 */
const assert = require("assert");
const HR = require("../public/health_rules.js");
const H = require("../public/health.js");

let failed = 0;
const t = (name, fn) => { try { fn(); console.log("  ok   " + name); } catch (e) { failed++; console.log("  FAIL " + name + "\n       " + (e && e.message)); } };
const ev = (o) => HR.evalMetabolicSyndrome(Object.assign({ sex: "M", fasting: "yes" }, o));
const status = (r, id) => r.components.find((c) => c.id === id).status;

t("來源：機構、URL、版本、查證狀態齊全，URL 與指定頁面一致", () => {
  for (const id of ["hpa_metabolic", "hpa_body"]) {
    const s = HR.SOURCES[id];
    assert.strictEqual(s.organization, "衛生福利部國民健康署");
    assert.ok(s.version && s.note && /^https:\/\/www\.hpa\.gov\.tw\//.test(s.url), id);
    assert.strictEqual(s.verification, "official_page_read");
  }
  assert.strictEqual(HR.SOURCES.hpa_metabolic.url, "https://www.hpa.gov.tw/221/s");
  assert.strictEqual(HR.SOURCES.hpa_body.url, "https://www.hpa.gov.tw/Pages/Detail.aspx?nodeid=542&pid=9737");
});
t("未取得來源的規則一律標示 pending，沒有機構與網址", () => {
  assert.ok(HR.PENDING_RULES.length > 0);
  assert.ok(HR.PENDING_RULES.every((r) => r.verification === "pending"));
  const h = HR.pendingHints({ systolicBP: 145 });
  assert.strictEqual(h.length, 1);
  assert.strictEqual(h[0].verification, "pending");
  assert.deepStrictEqual(HR.pendingHints({ systolicBP: 120, diastolicBP: 70, ldl: 100 }), []);
});
t("代謝症候群門檻邊界（男性）：腰圍≥90、血壓 130/85、空腹血糖≥100、空腹三酸甘油酯≥150、HDL<40", () => {
  assert.strictEqual(status(ev({ waist: 90 }), "waist"), "met");
  assert.strictEqual(status(ev({ waist: 89.9 }), "waist"), "not_met");
  assert.strictEqual(status(ev({ sbp: 130, dbp: 70 }), "bp"), "met");
  assert.strictEqual(status(ev({ sbp: 120, dbp: 85 }), "bp"), "met");
  assert.strictEqual(status(ev({ sbp: 129, dbp: 84 }), "bp"), "not_met");
  assert.strictEqual(status(ev({ fpg: 100 }), "fpg"), "met");
  assert.strictEqual(status(ev({ fpg: 99 }), "fpg"), "not_met");
  assert.strictEqual(status(ev({ tg: 150 }), "tg"), "met");
  assert.strictEqual(status(ev({ tg: 149 }), "tg"), "not_met");
  assert.strictEqual(status(ev({ hdl: 39 }), "hdl"), "met");
  assert.strictEqual(status(ev({ hdl: 40 }), "hdl"), "not_met");
});
t("代謝症候群門檻邊界（女性）：腰圍≥80、HDL<50", () => {
  const f = (o) => ev(Object.assign({ sex: "F" }, o));
  assert.strictEqual(status(f({ waist: 80 }), "waist"), "met");
  assert.strictEqual(status(f({ waist: 79 }), "waist"), "not_met");
  assert.strictEqual(status(f({ hdl: 49 }), "hdl"), "met");
  assert.strictEqual(status(f({ hdl: 50 }), "hdl"), "not_met");
});
t("缺值不是正常：只有收縮壓或舒張壓其中一項且未達標時為資料不足", () => {
  assert.strictEqual(status(ev({ sbp: 125 }), "bp"), "insufficient");
  assert.strictEqual(status(ev({}), "waist"), "insufficient");
  const r = ev({ waist: 80, sbp: 120, dbp: 70 }); // 兩項不符合，其餘三項沒有資料
  assert.strictEqual(r.notMetCount, 2);
  assert.strictEqual(r.insufficientCount, 3);
  assert.strictEqual(r.conclusion.code, "insufficient"); // 補齊後最多 3 項，不能說「不符合」也不能說「正常」
});
t("整合結論：符合／資料不足／不符合", () => {
  assert.strictEqual(ev({ waist: 92, sbp: 135, dbp: 80, fpg: 105, tg: 160, hdl: 38 }).conclusion.code, "meets");
  assert.strictEqual(ev({ waist: 92, sbp: 135, dbp: 80, fpg: 105 }).conclusion.code, "meets"); // 已有 3 項，其餘缺值不影響
  assert.strictEqual(ev({ waist: 80, sbp: 120, dbp: 70, fpg: 90, tg: 100, hdl: 55 }).conclusion.code, "not_meets");
  assert.strictEqual(ev({ waist: 92, sbp: 135, dbp: 80 }).metCount, 2);
  assert.strictEqual(ev({ waist: 92, sbp: 135, dbp: 80 }).conclusion.code, "insufficient");
});
t("空腹狀態：未空腹時血糖與三酸甘油酯都不能判定；未確認時三酸甘油酯不判定", () => {
  const no = ev({ fasting: "no", fpg: 130, tg: 300 });
  assert.strictEqual(status(no, "fpg"), "insufficient");
  assert.strictEqual(status(no, "tg"), "insufficient");
  const unk = ev({ fasting: "unknown", fpg: 130, tg: 300 });
  assert.strictEqual(status(unk, "tg"), "insufficient");
  assert.strictEqual(status(unk, "fpg"), "met"); // 欄位本身是「空腹血糖」
});
t("性別未知：腰圍與 HDL 不判定（不預設為男性）", () => {
  const r = ev({ sex: undefined, waist: 100, hdl: 30 });
  assert.strictEqual(status(r, "waist"), "insufficient");
  assert.strictEqual(status(r, "hdl"), "insufficient");
});
t("用藥：主要結論只看量測值；已用藥且量測未達標的項目只作對照", () => {
  const r = ev({ waist: 95, fpg: 105, sbp: 120, dbp: 70, meds: { bp: true } });
  assert.strictEqual(r.components.find((c) => c.id === "bp").treated, true);
  assert.strictEqual(status(r, "bp"), "not_met");
  assert.notStrictEqual(r.conclusion.code, "meets");
  assert.strictEqual(r.treatment.metCountIfTreatmentCounts, r.metCount + 1);
  assert.strictEqual(r.treatment.wouldChange, true);
  assert.strictEqual(r.treatment.verification, "pending");
});
t("BMI 分級（國健署成人健康體位標準）", () => {
  const id = (v) => HR.bmiCategory(v).id;
  assert.deepStrictEqual([18.4, 18.5, 23.9, 24, 26.9, 27].map(id), ["under", "normal", "normal", "over", "over", "obese"]);
  assert.strictEqual(HR.bmiCategory(null), null);
  assert.deepStrictEqual(HR.verifiedHints({ bmi: 22 }), []);
  assert.strictEqual(HR.verifiedHints({ bmi: 28 })[0].source, "hpa_body");
});

/* ---- health.js 整合 ---- */
const profile = (manual, ctx) => H.buildHealthProfile({ person: { age: 65, sex: "M" }, parsed: [], manual: manual.map(([key, value]) => ({ key, value })), icope: {}, diagnoses: [], lifestyle: {}, familyHistory: [], metabolic: ctx });
const meta = (hp) => H.assessHealthRisks(hp).find((r) => r.riskId === "R-META");
t("health.js：代謝症候群結果進入 HealthProfile 與風險評估（符合 → 規劃優先度至少「中」）", () => {
  const hp = profile([["waistCircumference", 95], ["systolicBP", 135], ["diastolicBP", 80], ["fastingGlucose", 110], ["triglycerides", 100], ["hdl", 45]], { fasting: "yes", meds: {} });
  assert.strictEqual(hp.metabolic.conclusion.code, "meets");
  const r = meta(hp);
  assert.ok(["medium", "high"].includes(r.planningPriority));
  assert.ok(r.riskFactors.some((x) => /國健署代謝症候群/.test(x)));
  assert.ok(r.riskFactors.every((x) => !/確診|罹患/.test(x)), "風險因子不得寫成診斷");
  assert.ok(r.evidence.some((e) => /代謝症候群/.test(e.item)));
});
t("health.js：資料不足時列出缺哪一項，不當成正常，也不拉高優先度", () => {
  const hp = profile([["waistCircumference", 95]], { fasting: "unknown", meds: {} });
  assert.strictEqual(hp.metabolic.conclusion.code, "insufficient");
  const r = meta(hp);
  assert.ok(r.missingInformation.some((x) => /^代謝症候群/.test(x)));
  assert.ok(!r.riskFactors.some((x) => /符合國健署代謝症候群/.test(x)));
});
t("health.js：風險評估的限制說明已揭露門檻查證範圍", () => {
  const r = meta(profile([["waistCircumference", 95]]));
  assert.ok(/待查證/.test(r.limitations) && /國健署/.test(r.limitations));
});

/* ---- 費率覆寫：通膨只套一次 ---- */
t("costOverrides 取代費用表的月費；現金流對照護費只套用長照成本成長率一次", () => {
  const client = { id: "T", age: 65, sex: "M", finance: { deposits: 12e6, funds: 15e6, bonds: 3e6, realEstateHome: 0, realEstateOther: 0, liabilities: 0, monthlyIncome: 0, monthlyLiving: 80000, policies: [] }, family: { careCapacity: "limited", carePreference: "home" }, goals: { riskTolerance: 3, legacyTarget: 0, successTarget: 0.85 } };
  const sc = { scenarioId: "G", scenarioName: "G", chronicLoad: 0, chronicCount: 0, horizonAge: 80, oneTime: [], phases: [{ from: 2, years: 3, cost: "live_in_caregiver", label: "住家看護", family: true }] };
  const cost = H.estimateHealthcareCosts(sc, client, { costOverrides: { live_in_caregiver: 26000 } });
  assert.strictEqual(cost.costTable.live_in_caregiver, 26000);
  assert.strictEqual(cost.years[2].familyCare, 26000 * 12);
  assert.strictEqual(H.estimateHealthcareCosts(sc, client, {}).costTable.live_in_caregiver, 32000); // 沒有覆寫時維持示範假設
  const cf = H.calculateLifetimeCashflow(client, cost, H.currentAllocation(client), {}, {});
  const g = cf.econ.ltcInflation;
  for (const r of cf.rows.filter((x) => x.today.care > 0)) assert.ok(Math.abs(r.care - Math.round(r.today.care * Math.pow(1 + g, r.t))) <= 1, `t=${r.t}`);
});

console.log(failed ? `\n${failed} 項失敗` : "\n全部通過");
process.exit(failed ? 1 : 0);
