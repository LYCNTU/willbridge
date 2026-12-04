"use strict";
/* 端到端的 JS 端（給 tests/test_care_bridge.py 呼叫）：
 *   健康資料 → HealthProfile → 風險 → 人生情境 D → 費用（套用 Python 費率）→ 逐年現金流
 * 用法：node tests/e2e_care_schedule.js <limited|none> < rates.json
 *   rates.json 是 care_bridge.price_rates() 的輸出（stdin）。
 * 輸出（stdout，JSON）：照護時間軸（與 huanan.html 的 careSchedule 相同的整理方式）、今日幣值照護費合計、逐年名目照護費與長照成本成長率。
 * 客戶資料全部是虛構示範資料。 */
const fs = require("fs");
const H = require("../public/health.js");

const capacity = process.argv[2] || "limited";
const rates = JSON.parse(fs.readFileSync(0, "utf8"));
const overrides = Object.fromEntries(Object.entries(rates.rates).map(([k, v]) => [k, v.monthly_twd]));
const client = { id: "E2E", name: "端到端測試客戶（虛構）", age: 65, sex: "M",
  finance: { deposits: 12e6, funds: 15e6, bonds: 3e6, realEstateHome: 25e6, realEstateOther: 0, liabilities: 0, monthlyIncome: 20000, monthlyLiving: 80000, policies: [] },
  family: { spouse: true, children: 2, careCapacity: capacity, carePreference: "home" }, goals: { riskTolerance: 3, legacyTarget: 1e7, successTarget: 0.85 } };

const hp = H.buildHealthProfile({ person: { age: 65, sex: "M" }, parsed: [], manual: [], icope: { mobility: "concern" }, diagnoses: [], lifestyle: {}, familyHistory: [] });
const risks = H.assessHealthRisks(hp);
const set = H.generateLifeScenarios(hp, risks, client);
const sc = set.scenarios.find((x) => x.scenarioId === "D");
if (!sc) { console.error("情境 D 沒有被納入：" + JSON.stringify(set.selected)); process.exit(2); }
const cost = H.estimateHealthcareCosts(sc, client, { costOverrides: overrides });
const cf = H.calculateLifetimeCashflow(client, cost, H.currentAllocation(client), {}, {});

const schedule = [];
for (const y of cost.years) {
  const monthly = Math.round((y.ltc + y.familyCare) / 12);
  if (monthly <= 0) continue;
  const last = schedule[schedule.length - 1];
  if (last && last.grossMonthly === monthly && last.endAge + 1 === y.age) { last.months += 12; last.endAge = y.age; }
  else schedule.push({ months: 12, grossMonthly: monthly, startAge: y.age, endAge: y.age });
}
const codes = (sc.phases || []).map((p) => p.ltc).filter(Boolean);
console.log(JSON.stringify({
  capacity, scenarioId: "D", careMode: sc.longTermCareMode, selected: set.selected,
  phases: sc.phases.map((p) => ({ cost: p.cost, from: p.from, years: p.years })),
  schedule: schedule.map((p) => ({ months: p.months, grossMonthly: p.grossMonthly })),
  cms: codes.length ? Math.max(...codes) : null,
  costTable: { home_care: cost.costTable.home_care, institution: cost.costTable.institution, live_in_caregiver: cost.costTable.live_in_caregiver },
  todayCareTotal: cost.years.reduce((a, y) => a + y.ltc + y.familyCare, 0),
  ltcInflation: cf.econ.ltcInflation,
  rows: cf.rows.filter((r) => r.today.care > 0).map((r) => ({ t: r.t, age: r.age, todayCare: r.today.care, nominalCare: r.care })),
  overridesApplied: overrides,
}));
