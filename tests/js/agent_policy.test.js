// 文件建檔的未知欄位：投保時健康狀況等未知資料不得當成「否」，未確認的保單不進入正式計算。
// 用法：node --test tests/js/agent_policy.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const PUB = path.join(__dirname, "..", "..", "public");
global.WB = require(path.join(PUB, "engine.js"));
const A = require(path.join(PUB, "agent.js"));
const M = require(path.join(PUB, "products.js"));

const policyDocs = () => [A.parseDoc(A.SAMPLES[3].name, A.SAMPLES[3].text)];
const withoutPolicyAnswers = () => Object.fromEntries(Object.entries(A.DEMO_ANSWERS).filter(([k]) => !k.startsWith("pf_")));

test("範例保單：投保時是否帶病、是否舉債投保為未知（null），不是否", () => {
  const [d] = policyDocs();
  assert.equal(d.policies.length, 2);
  for (const p of d.policies) {
    assert.equal(p.ill_at_issue, null);
    assert.equal(p.financed_by_loan, null);
    assert.deepEqual(p.unknown_fields, ["ill_at_issue", "financed_by_loan"]);
  }
  assert.deepEqual(d.warnings, []);  // 與 scripts/agent_check.js 一致：未知以 info 提示，不讓文件判定為有誤
  assert.ok(d.info.some((x) => /未知/.test(x)));
  assert.ok(!d.checks.some((x) => /先視為「否」/.test(x)));
});

test("建檔問題逐項詢問每張保單的未知欄位", () => {
  const prof = A.buildProfile(policyDocs());
  const keys = A.questions(prof, null).filter((q) => q.type === "policy_flag").map((q) => q.key);
  assert.deepEqual(keys, ["pf_P1_ill_at_issue", "pf_P1_financed_by_loan", "pf_P2_ill_at_issue", "pf_P2_financed_by_loan"]);
});

test("未確認的保單不進入正式計算；顧問確認後才納入", () => {
  const prof = A.buildProfile(policyDocs());
  const c0 = A.buildClient(prof, withoutPolicyAnswers(), 200000);
  assert.equal(c0.policies.length, 0);
  assert.deepEqual(c0.pending_policies.map((p) => p.id), ["P1", "P2"]);
  const r0 = WB.plan(c0, { care_monthly: 200000 }, {}, "early_cognitive", "2026-12-01", true);
  assert.equal(r0.tax.lint.length, 0);  // 未確認保單沒有被當成「無疑慮」放進稅務檢查
  const ck = A.checklist(c0, r0, "early_cognitive", policyDocs());
  assert.ok(ck.some((x) => x.item === "保單待確認" && x.status === "需注意"));
  const c1 = A.buildClient(prof, A.DEMO_ANSWERS, 200000);
  assert.equal(c1.policies.length, 2);
  assert.deepEqual(c1.pending_policies, []);
  for (const p of c1.policies) { assert.equal(p.ill_at_issue, false); assert.equal(p.unknown_fields, undefined); }
});

test("AI 擷取的保單（缺漏欄位為 null）需全部確認；答案依型別轉換", () => {
  const p = { id: "P1", name: "測試保單（虛構）", sum_assured: 1000000, premium_paid: null, single_premium: null, issue_date: null,
    insured_age_at_issue: null, beneficiaries: null, ill_at_issue: null, financed_by_loan: null,
    unknown_fields: ["premium_paid", "single_premium", "issue_date", "insured_age_at_issue", "beneficiaries", "ill_at_issue", "financed_by_loan"] };
  const k = (f) => A.policyKey("P1", f);
  const partial = A.resolvePolicies([p], { [k("ill_at_issue")]: "0" });
  assert.equal(partial.ok.length, 0);
  assert.equal(partial.pending[0].unknown_fields.length, 6);
  const all = A.resolvePolicies([p], { [k("premium_paid")]: "200000", [k("single_premium")]: "1", [k("issue_date")]: "2015-01-01",
    [k("insured_age_at_issue")]: "50", [k("beneficiaries")]: "配偶、長女", [k("ill_at_issue")]: "0", [k("financed_by_loan")]: "0" });
  assert.equal(all.pending.length, 0);
  assert.deepEqual([all.ok[0].premium_paid, all.ok[0].single_premium, all.ok[0].beneficiaries, all.ok[0].ill_at_issue], [200000, true, ["配偶", "長女"], false]);
  const bad = A.resolvePolicies([p], { [k("issue_date")]: "去年" });
  assert.ok(bad.pending[0].unknown_fields.includes("issue_date"));
});

test("陳董資料檔沒有信託監察人欄位：顯示待確認，不是「沒有」", () => {
  const chen = require(path.join(__dirname, "..", "..", "data", "demo_client_chen.json"));
  const r = WB.plan(chen, { care_monthly: 250000, care_years: 20 }, {}, "healthy", "2026-12-01", true);
  const n = M.match(chen, r, "healthy").needs.find((x) => x.key === "supervisor");
  assert.equal(n.need, "信託監察人人選待確認");
  assert.match(n.evidence, /未知/);
  const lin = require(path.join(__dirname, "..", "..", "data", "demo_client.json"));
  const rl = WB.plan(lin, {}, {}, "early_cognitive", "2026-12-01", true);
  assert.equal(M.match(lin, rl, "early_cognitive").needs.some((x) => x.key === "supervisor"), false);
});

test("快速模式收益：既有資產保全不計入新增收益", () => {
  const chen = require(path.join(__dirname, "..", "..", "data", "demo_client_chen.json"));
  const r = WB.plan(chen, { care_monthly: 250000, care_years: 20 }, {}, "healthy", "2026-12-01", true);
  const cc = M.clientContribution(chen, r, "healthy", { trust_fee_rate: r.assumptions.trust_fee_rate, fund_fee_rate: r.assumptions.fund_fee_rate });
  const newSum = cc.rows.filter((x) => x.kind.startsWith("新增")).reduce((s, x) => s + x.fee, 0);
  const kept = cc.rows.filter((x) => x.kind.startsWith("保全")).reduce((s, x) => s + x.fee, 0);
  assert.equal(cc.new_first, newSum);
  assert.equal(cc.kept, kept);
  const trust = cc.rows.find((x) => x.product === "安養信託管理費");
  assert.equal(trust.fee, Math.round(r.trust_total * r.assumptions.trust_fee_rate));
});
