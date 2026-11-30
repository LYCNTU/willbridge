/* WillBridge 計算引擎（瀏覽器版）。與 Python 版 willbridge/ 邏輯相同，scripts/parity_check.py 會比對兩邊結果。
   所有金額單位：新臺幣元。費率等假設值由使用者輸入。 */
(function (root) {
  "use strict";
  const R = {
    EXEMPTION: 13330000, SPOUSE: 5530000, CHILD: 560000, PARENT: 1380000, FUNERAL: 1380000, DISABILITY: 6930000,
    BRACKETS: [[56210000, 0.10], [112420000, 0.15], [null, 0.20]],
    LOOKBACK_YEARS: 2, GUARD_MONTHS: [3, 6],
    PERMITTED: ["government_bond", "treasury_bill", "cbc_savings_bond", "financial_debenture", "ncd", "bankers_acceptance", "guaranteed_cp"],
    REF_1101: "民法第 1101 條（第 1113 條準用於成年監護）",
    REF_15: "遺產及贈與稅法第 15 條（死亡前 2 年內贈與視為遺產）",
    REF_8: "財政部 109 年 7 月 1 日 死亡人壽保險金依實質課稅原則核課遺產稅案例及參考特徵（八大態樣）",
    REF_TRUST: "信託契約約定（委託人清醒時簽訂）",
  };
  const DEFAULT_ASSUMPTIONS = { care_inflation: 0.03, fund_return: 0.05, fund_vol: 0.12, cash_return: 0.015, sims: 1000,
    seed: 20261201, horizon_years: 25, trust_fee_rate: 0.003, fund_fee_rate: 0.005 };
  const DEFAULT_GOALS = { care_monthly: 200000, care_years: 15, success_target: 0.9, cash_buffer_months: 24, keep_home: true };
  const STEP = 5000000;
  const pyRound = (x) => { const f = Math.floor(x), d = x - f; if (d > 0.5) return f + 1; if (d < 0.5) return f; return f % 2 === 0 ? f : f + 1; };
  const r3 = (x) => pyRound(x * 1000) / 1000, r1 = (x) => pyRound(x * 10) / 10;
  const days = (a, b) => (Date.parse(a + "T00:00:00Z") - Date.parse(b + "T00:00:00Z")) / 864e5;
  const fmt = (x) => Math.round(x).toLocaleString("en-US");
  const pct0 = (x) => `${pyRound(x * 100)}%`;

  /* ---------- 遺產稅 ---------- */
  function progressiveTax(net) {
    if (net <= 0) return [0, 0];
    let tax = 0, lower = 0, rate = 0;
    for (const [upper, r] of R.BRACKETS) {
      rate = r;
      const cap = upper === null ? net : Math.min(net, upper);
      if (cap > lower) tax += (cap - lower) * r;
      if (upper === null || net <= upper) break;
      lower = upper;
    }
    return [pyRound(tax), rate];
  }
  function deemedGifts(c, death) {
    return (c.gifts || []).reduce((s, g) => {
      const y = days(death, g.gift_date) / 365.25;
      return s + (y >= 0 && y <= R.LOOKBACK_YEARS && ["spouse", "child", "child_spouse"].includes(g.relation) ? g.amount : 0);
    }, 0);
  }
  function estimateEstateTax(c, death, includePolicies = []) {
    let gross = c.assets.reduce((s, a) => s + a.taxable_value, 0);
    gross += c.policies.filter((p) => includePolicies.includes(p.id)).reduce((s, p) => s + p.sum_assured, 0);
    const added = deemedGifts(c, death), f = c.family;
    const ded = { spouse: f.spouse ? R.SPOUSE : 0, children: R.CHILD * f.children, parents: R.PARENT * (f.parents || 0),
      disability: R.DISABILITY * (f.disabled_dependents || 0), funeral: R.FUNERAL };
    const net = Math.max(gross + added - c.liabilities - R.EXEMPTION - Object.values(ded).reduce((a, b) => a + b, 0), 0);
    const [tax, rate] = progressiveTax(net);
    return { gross_estate: gross, deemed_gifts_added: added, net_taxable: net, tax, marginal_rate: rate, deductions: ded };
  }

  /* ---------- 稅務自檢 ---------- */
  function lintPolicies(c, asOf) {
    const taxable = c.assets.reduce((s, a) => s + a.taxable_value, 0);
    return c.policies.map((p) => {
      const flags = [];
      if (p.single_premium) flags.push("躉繳投保");
      if (p.ill_at_issue) flags.push("重（帶）病投保");
      if (p.financed_by_loan) flags.push("舉債投保");
      if (p.insured_age_at_issue >= 70) flags.push("高齡投保（財政部案例參考）");
      if (p.premium_paid >= p.sum_assured) flags.push("保險給付相當或低於已繳保費");
      if (p.sum_assured >= 0.3 * taxable) flags.push("鉅額投保（占遺產比例高）");
      if (days(asOf, p.issue_date) / 365.25 < 5) flags.push("短期投保（持有未滿 5 年）");
      return { policy: p.name, flags, risk: flags.length >= 3 ? "高" : flags.length ? "中" : "低", ref: R.REF_8 };
    });
  }
  function lintGifts(c, asOf) {
    return (c.gifts || []).filter((g) => days(asOf, g.gift_date) / 365.25 <= R.LOOKBACK_YEARS && ["spouse", "child", "child_spouse"].includes(g.relation))
      .map((g) => ({ gift: `${g.gift_date} 贈與 ${g.to} ${fmt(g.amount)} 元`, warning: "若 2 年內死亡將視為遺產併入課稅", ref: R.REF_15 }));
  }

  /* ---------- 失能壓力測試 ---------- */
  const NO_PLAN = {
    deposit: ["受限", "本人無法下指示；監護人選定並開具財產清冊前，僅能為管理上必要之行為"],
    fund: ["凍結成長", "監護人不得以受監護人財產再投資基金，只能維持或轉為法定允許標的"],
    foreign_bond: ["凍結成長", "到期後不得再投資一般債券，只能轉為公債、可轉讓定存單等"],
    real_estate: ["需法院許可", "代理處分或出租自住不動產須事前經法院許可"],
    private_equity: ["接班停擺", "股東權須由監護人行使，原定接班安排無法由本人推動"],
  };
  function stressTest(c) {
    let affected = 0, total = 0;
    const rows = c.assets.map((a) => {
      total += a.market_value;
      let st;
      if (a.in_trust) st = ["依約運作", "已放入信託，受託人依契約管理與撥付"];
      else if (R.PERMITTED.includes(a.kind)) st = ["可維持", "屬監護人可投資之法定標的"];
      else st = NO_PLAN[a.kind] || ["受限", "需監護人代理"];
      if (!["依約運作", "可維持"].includes(st[0])) affected += a.market_value;
      return { asset: a.name, kind: a.kind, market_value: a.market_value, status: st[0], reason: st[1], ref: a.in_trust ? R.REF_TRUST : R.REF_1101 };
    });
    const monthly = c.wishes.monthly_care_budget;
    const trustVal = c.assets.filter((a) => a.in_trust).reduce((s, a) => s + a.market_value, 0);
    const covered = trustVal >= monthly * 12;
    return { assets: rows, affected_value: affected, total_value: total, affected_share: total ? r3(affected / total) : 0,
      family_advance_needed: covered ? { low: 0, high: 0 } : { low: monthly * R.GUARD_MONTHS[0], high: monthly * R.GUARD_MONTHS[1] },
      care_funded_by_trust: covered };
  }
  function applyPlan(c, moves) {
    const out = JSON.parse(JSON.stringify(c)), assets = [];
    for (const a of out.assets) {
      let amt = moves[a.id] || 0;
      if (amt <= 0 || a.in_trust) { assets.push(a); continue; }
      amt = Math.min(amt, a.market_value);
      const tv = pyRound(a.taxable_value * (amt / a.market_value));
      assets.push({ ...a, id: a.id + "-T", name: a.name + "（信託）", market_value: amt, taxable_value: tv, in_trust: true });
      if (amt < a.market_value) assets.push({ ...a, market_value: a.market_value - amt, taxable_value: a.taxable_value - tv });
    }
    out.assets = assets;
    return out;
  }

  /* ---------- 隨機數（與 Python 一致） ---------- */
  function Mulberry32(seed) {
    let a = seed >>> 0, spare = null;
    const next = () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1) >>> 0;
      t = ((t + (Math.imul(t ^ (t >>> 7), t | 61) >>> 0)) >>> 0 ^ t) >>> 0;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const normal = () => {
      if (spare !== null) { const z = spare; spare = null; return z; }
      const u1 = Math.max(next(), 1e-12), u2 = next(), r = Math.sqrt(-2 * Math.log(u1));
      spare = r * Math.sin(2 * Math.PI * u2);
      return r * Math.cos(2 * Math.PI * u2);
    };
    return { next, normal };
  }

  /* ---------- 規劃工具 ---------- */
  function careFundRequirement(monthly, years, inflation, rate) {
    const g = Math.pow(1 + inflation, 1 / 12) - 1, r = Math.pow(1 + rate, 1 / 12) - 1;
    let pv = 0;
    for (let m = 0; m < Math.trunc(years * 12); m++) pv += monthly * Math.pow(1 + g, m) / Math.pow(1 + r, m);
    return pyRound(pv);
  }
  function pctl(vals, p) {
    const v = [...vals].sort((x, y) => x - y), k = (v.length - 1) * p, lo = Math.floor(k), hi = Math.ceil(k);
    return v[lo] + (v[hi] - v[lo]) * (k - lo);
  }
  function simulateTrust(cash, fund, monthly, a, targetYears) {
    const rng = Mulberry32(a.seed), H = a.horizon_years, mu = a.fund_return, sd = a.fund_vol;
    const mMu = (mu - sd * sd / 2) / 12, mSd = sd / Math.sqrt(12);
    const cR = Math.pow(1 + a.cash_return, 1 / 12) - 1, g = Math.pow(1 + a.care_inflation, 1 / 12) - 1;
    const paths = [], lasted = [];
    for (let s = 0; s < a.sims; s++) {
      let c = cash, f = fund, dep = null, pay = monthly;
      const path = new Array(H + 1).fill(0);
      path[0] = c + f;
      for (let m = 0; m < H * 12; m++) {
        if (m % 12 === 0) {
          const need = pay * 12;
          if (c < need && f > 0) { const mv = Math.min(need - c, f); c += mv; f -= mv; }
        }
        f *= Math.exp(mMu + mSd * rng.normal());
        c *= 1 + cR;
        if (c + f < pay && dep === null) dep = m;
        const take = Math.min(pay, c);
        c -= take;
        if (take < pay) f -= Math.min(pay - take, f);
        pay *= 1 + g;
        if ((m + 1) % 12 === 0) path[(m + 1) / 12] = Math.max(c + f, 0);
      }
      paths.push(path);
      lasted.push(dep === null ? H : dep / 12);
    }
    const bands = [];
    for (let y = 0; y <= H; y++) {
      const col = paths.map((p) => p[y]);
      bands.push({ year: y, p10: pyRound(pctl(col, 0.1)), p50: pyRound(pctl(col, 0.5)), p90: pyRound(pctl(col, 0.9)) });
    }
    return { success_prob: r3(lasted.filter((x) => x >= targetYears).length / a.sims), median_years: r1(pctl(lasted, 0.5)),
      p10_years: r1(pctl(lasted, 0.1)), bands };
  }
  function taxSourcePlan(c, health, asOf) {
    const lint = lintPolicies(c, asOf);
    const risky = c.policies.filter((p, i) => lint[i].risk === "高").map((p) => p.id);
    const base = estimateEstateTax(c, asOf), cons = estimateEstateTax(c, asOf, risky);
    const safe = c.policies.filter((p) => p.beneficiaries.length && !risky.includes(p.id)).reduce((s, p) => s + p.sum_assured, 0);
    const gap = Math.max(cons.tax - safe, 0);
    let how, newPolicy = 0;
    if (gap === 0) how = "現有低風險保單的保險金足以支應遺產稅，建議放入保險金信託，確保專款專用。";
    else if (health === "healthy") { how = "建議清醒且健康時以期繳壽險補足稅源，再搭配保險金信託；避免躉繳、舉債等實質課稅態樣。"; newPolicy = gap; }
    else if (health === "early_cognitive") how = "已確診認知退化，再新投保易落入「帶病投保」態樣、核保也困難；建議改在信託內預留稅源專款。";
    else how = "健康狀態尚未確認，先不建議新投保；建議在信託內預留稅源，確認後再評估保險。";
    return { estate_tax: base.tax, estate_tax_conservative: cons.tax, risky_policies: risky, safe_insurance_cash: safe, gap,
      new_policy: newPolicy, reserve_in_trust: gap && health !== "healthy" ? gap : 0, how, deemed_gifts: base.deemed_gifts_added,
      lint, gifts: lintGifts(c, asOf), estate: base };
  }
  function plan(c, goals = {}, assumptions = {}, health = "early_cognitive", asOf = "2026-12-01", includeTax = true) {
    const g = { ...DEFAULT_GOALS, ...goals }, a = { ...DEFAULT_ASSUMPTIONS, ...assumptions }, trace = [];
    const log = (tool, msg) => trace.push({ tool, msg });
    const byKind = (k) => c.assets.filter((x) => x.kind === k && !x.in_trust).reduce((s, x) => s + x.market_value, 0);
    const deposits = byKind("deposit"), funds = byKind("fund"), bonds = byKind("foreign_bond"), available = deposits + funds + bonds;
    const blended = (a.fund_return + a.cash_return) / 2;
    const need = careFundRequirement(g.care_monthly, g.care_years, a.care_inflation, blended);
    log("care_fund_requirement", `每月 ${fmt(g.care_monthly)} 元、撐 ${g.care_years} 年、照護費年漲 ${pct0(a.care_inflation)}：期初約需 ${fmt(need)} 元`);
    let tax;
    if (includeTax) {
      tax = taxSourcePlan(c, health, asOf);
      log("tax_source_plan", `遺產稅保守估算 ${fmt(tax.estate_tax_conservative)} 元，稅源缺口 ${fmt(tax.gap)} 元。${tax.how}`);
    } else tax = { risky_policies: [], new_policy: 0, reserve_in_trust: 0, skipped: true };
    const reserve = tax.reserve_in_trust;
    let principal = Math.max(Math.ceil(need / STEP) * STEP, STEP), result, cash = 0, fund = 0;
    for (;;) {
      const careP = Math.min(principal, available - reserve);
      cash = Math.min(g.care_monthly * g.cash_buffer_months, careP, deposits);
      fund = careP - cash;
      result = simulateTrust(cash, fund, g.care_monthly, a, g.care_years);
      log("simulate_trust", `放入 ${fmt(careP)} 元（現金 ${fmt(cash)}、基金 ${fmt(fund)}）：撐滿 ${g.care_years} 年的機率 ${pct0(result.success_prob)}`);
      if (result.success_prob >= g.success_target || careP >= available - reserve) break;
      principal += STEP;
      log("plan", `未達 ${pct0(g.success_target)}，加碼 500 萬再試`);
    }
    const met = result.success_prob >= g.success_target;
    if (!met) log("plan", "可用的存款、基金、債券都已放入仍未達標，需降低每月預算或年數，或討論不動產信託");
    const careP = cash + fund;
    const fromDep = Math.min(deposits, cash + reserve);
    let rest = careP + reserve - fromDep;
    const fromFund = Math.min(funds, rest); rest -= fromFund;
    const fromDepExtra = Math.min(deposits - fromDep, rest); rest -= fromDepExtra;
    const fromBond = Math.min(bonds, rest);
    const sources = { deposit: fromDep + fromDepExtra, fund: fromFund, foreign_bond: fromBond };
    log("plan", `資金來源：存款 ${fmt(sources.deposit)}、基金直接轉入 ${fmt(fromFund)}、外國債券 ${fmt(fromBond)}`);
    const moves = {};
    for (const [kind, amt0] of Object.entries(sources)) {
      let amt = amt0;
      for (const x of c.assets) {
        if (x.kind === kind && !x.in_trust && amt > 0) { const t = Math.min(amt, x.market_value); moves[x.id] = (moves[x.id] || 0) + t; amt -= t; }
      }
    }
    const before = stressTest(c), after = stressTest(applyPlan(c, moves));
    log("incapacity_stress_test", `失能時受限資產比例 ${pct0(before.affected_share)} → ${pct0(after.affected_share)}`);
    const trustTotal = careP + reserve;
    const products = [{ product: "好好安養信託（基金可直接轉入，持續投資）", amount: trustTotal,
      detail: `現金 ${fmt(cash)} 元支付前 ${g.cash_buffer_months} 個月照護費；基金 ${fmt(fund)} 元持續投資` + (reserve ? `；另預留稅源 ${fmt(reserve)} 元` : "") }];
    const safePol = c.policies.filter((p) => p.beneficiaries.length && !tax.risky_policies.includes(p.id));
    if (safePol.length) products.push({ product: "保險金信託", amount: safePol.reduce((s, p) => s + p.sum_assured, 0), detail: "現有保單理賠金進入信託，專款用於繳遺產稅與家屬生活" });
    if (tax.new_policy) products.push({ product: "壽險（期繳）＋保險金信託", amount: tax.new_policy, detail: "補足稅源缺口" });
    if (!g.keep_home) products.push({ product: "以租養老信託", amount: 0, detail: "自住以外的不動產出租，租金進信託支付照護費" });
    products.push({ product: "大額交易指定聯絡人", amount: 0, detail: "未放入信託的帳戶設定通知，降低詐騙與剝削風險" });
    products.push({ product: "意定監護契約（轉介律師）", amount: 0, detail: "指定未來監護人，與信託監察人分開" });
    const revenue = { trust_aum: trustTotal, fund_aum_in_trust: fund, trust_fee: pyRound(trustTotal * a.trust_fee_rate),
      fund_fee: pyRound(fund * a.fund_fee_rate), assumptions: { trust_fee_rate: a.trust_fee_rate, fund_fee_rate: a.fund_fee_rate } };
    revenue.total_annual = revenue.trust_fee + revenue.fund_fee;
    log("revenue", `信託資產 ${fmt(trustTotal)} 元，依假設費率每年約帶來 ${fmt(revenue.total_annual)} 元收益`);
    return { goals: g, assumptions: a, need_pv: need, met, trust_total: trustTotal, cash, fund, reserve, sources,
      simulation: result, tax, stress_before: before, stress_after: after, products, revenue, trace };
  }

  /* ---------- 失能後動作檢查 ---------- */
  const BLOCKED = {
    gift: "失能後不得以受監護人財產贈與他人節稅（監護人僅能為本人利益處分）",
    new_fund_purchase: "監護人不得以受監護人財產投資基金；已在信託內者依信託契約辦理",
    buy_insurance: "失能、重病時新投保易落入實質課稅態樣",
    sell_real_estate: "須事前經法院許可，且須為本人利益",
  };
  function checkAction(action, incapacitated, inTrust) {
    if (!incapacitated) return { action, allowed: true, reason: "本人清醒，依一般 KYC／適合度流程辦理" };
    if (action === "monthly_payout") return { action, allowed: true, reason: "依信託契約約定撥付，仍需受託人覆核" };
    if (action === "new_fund_purchase" && inTrust) return { action, allowed: true, reason: "信託財產由受託人依約運用" };
    if (BLOCKED[action]) return { action, allowed: false, reason: BLOCKED[action], ref: R.REF_1101 };
    return { action, allowed: true, reason: "依契約或為本人利益之必要行為，仍需人員覆核" };
  }

  const api = { R, DEFAULT_ASSUMPTIONS, DEFAULT_GOALS, progressiveTax, estimateEstateTax, lintPolicies, lintGifts, stressTest, applyPlan,
    careFundRequirement, simulateTrust, taxSourcePlan, plan, checkAction, Mulberry32 };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WB = api;
})(typeof window !== "undefined" ? window : globalThis);
