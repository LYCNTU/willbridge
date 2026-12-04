/* health_rules.js — 健康判讀規則（集中管理，瀏覽器與 Node 共用）
 *
 * 原則
 * - 每條規則都附：機構、來源 URL、版本、適用條件、查證狀態。
 * - 查證狀態只有兩種：
 *     "official_page_read"  本專案開發時已讀取該官方頁面並逐項核對門檻（見各來源的 note）
 *     "pending"             尚未取得可靠來源；只能當作「待查證的參考線」，不得宣稱是政府標準
 * - 這裡的判讀都是規劃用的提示，不是疾病診斷；代謝症候群「符合」也不等於已確診任何疾病。
 * - 用藥處理：國健署頁面沒有說明已用藥者如何計入，所以主要結論只看實際量測值；
 *   「把用藥視為符合」的算法另列為對照，並標示「待查證」。
 */
(function (root) {
  "use strict";

  const SOURCES = {
    hpa_metabolic: {
      id: "hpa_metabolic", organization: "衛生福利部國民健康署", title: "代謝症候群簡介（判定標準）",
      url: "https://www.hpa.gov.tw/221/s", version: "資料來源：「代謝症候群學習手冊」（105年版）；頁面發布單位：慢性疾病防治組",
      verification: "official_page_read",
      note: "頁面載明五項組成因子，符合三項（含）以上即判定為代謝症候群；抽血項目寫明「空腹」血糖與「空腹」三酸甘油酯。頁面沒有說明已用藥者如何計入。",
      retrievedAt: null,
    },
    hpa_body: {
      id: "hpa_body", organization: "衛生福利部國民健康署", title: "成人健康體位標準（BMI 與腰圍）",
      url: "https://www.hpa.gov.tw/Pages/Detail.aspx?nodeid=542&pid=9737", version: "頁面附件「成人健康體位標準.pdf」（2018-10-24 發布，頁面標示更新日期 2025-09-10）；18 歲（含）以上成人",
      verification: "official_page_read",
      note: "已核對頁面文字：BMI<18.5 過輕、18.5≤BMI<24 健康體重、24≤BMI<27 過重、BMI≥27 肥胖；理想腰圍男<90 cm、女<80 cm。附件 PDF 本身未逐項核對。頁面註明 BMI 對不同個案可能有差異。",
      retrievedAt: null,
    },
  };

  // 代謝症候群五項（國健署）
  const METABOLIC = [
    { id: "waist", label: "腹部肥胖（腰圍）", fields: ["waistCircumference"], unit: "cm", male: "≥90", female: "≥80", source: "hpa_metabolic", requiresFasting: false },
    { id: "bp", label: "血壓偏高", fields: ["systolicBP", "diastolicBP"], unit: "mmHg", male: "收縮壓≥130 或 舒張壓≥85", female: "收縮壓≥130 或 舒張壓≥85", source: "hpa_metabolic", requiresFasting: false },
    { id: "fpg", label: "空腹血糖偏高", fields: ["fastingGlucose"], unit: "mg/dL", male: "≥100", female: "≥100", source: "hpa_metabolic", requiresFasting: true },
    { id: "tg", label: "空腹三酸甘油酯偏高", fields: ["triglycerides"], unit: "mg/dL", male: "≥150", female: "≥150", source: "hpa_metabolic", requiresFasting: true },
    { id: "hdl", label: "高密度脂蛋白膽固醇偏低", fields: ["hdl"], unit: "mg/dL", male: "<40", female: "<50", source: "hpa_metabolic", requiresFasting: false },
  ];

  // BMI 分級（國健署成人健康體位標準）
  const BMI = [
    { id: "under", label: "體重過輕", test: (v) => v < 18.5, range: "<18.5" },
    { id: "normal", label: "健康體重", test: (v) => v >= 18.5 && v < 24, range: "18.5–<24" },
    { id: "over", label: "體重過重", test: (v) => v >= 24 && v < 27, range: "24–<27" },
    { id: "obese", label: "肥胖", test: (v) => v >= 27, range: "≥27" },
  ];

  // 尚未取得可靠來源的門檻：只能當「待查證的參考線」，不得稱為政府標準，也不納入代謝症候群判定
  const PENDING = [
    { id: "bp_140_90", field: "systolicBP", also: "diastolicBP", label: "血壓 ≥140／90", test: (v) => v.systolicBP >= 140 || v.diastolicBP >= 90, dx: "hypertension", q: "血壓偏高：是否已診斷高血壓、是否規律服藥？（此界線尚待查證來源）" },
    { id: "hba1c_5_7", field: "hba1c", label: "糖化血色素 ≥5.7%", test: (v) => v.hba1c >= 5.7, dx: "diabetes", q: "HbA1c 偏高：是否已有糖尿病或糖尿病前期的診斷與追蹤？（此界線尚待查證來源）" },
    { id: "ldl_130", field: "ldl", label: "LDL ≥130 mg/dL", test: (v) => v.ldl >= 130, dx: "hyperlipidemia", q: "LDL 偏高：是否已診斷高血脂或使用降血脂藥？（此界線尚待查證來源）" },
    { id: "egfr_60", field: "egfr", label: "eGFR <60", test: (v) => v.egfr < 60, dx: "ckd", q: "腎絲球過濾率偏低：是否已有腎臟科追蹤？（此界線尚待查證來源）" },
    { id: "uacr_30", field: "uacr", label: "UACR ≥30 mg/g", test: (v) => v.uacr >= 30, dx: "ckd", q: "尿白蛋白偏高：是否已有腎臟科追蹤？（此界線尚待查證來源）" },
    { id: "uprot_1", field: "urineProtein", label: "尿蛋白 ≥1 級", test: (v) => v.urineProtein >= 1, dx: "ckd", q: "尿蛋白陽性：是否為短期現象或已複查？（此界線尚待查證來源）" },
  ].map((r) => ({ ...r, verification: "pending", source: null, organization: null, url: null, version: null }));

  const has = (x) => x != null && x !== "" && isFinite(+x);
  const num = (x) => (has(x) ? +x : null);

  function bmiCategory(v) {
    if (!has(v)) return null;
    const b = BMI.find((x) => x.test(+v));
    return b ? { id: b.id, label: b.label, range: b.range, source: "hpa_body" } : null;
  }

  /** 代謝症候群五項整合分析。
   * in: { sex:"M"|"F", waist, sbp, dbp, fpg, tg, hdl, fasting:"yes"|"no"|"unknown", meds:{bp,glucose,tgHdl}, age }
   * 回傳每一項 met / not_met / insufficient，以及總結 meets / not_meets / insufficient。 */
  function evalMetabolicSyndrome(inp) {
    const sexKnown = inp.sex === "M" || inp.sex === "F", sex = inp.sex === "F" ? "F" : "M", fasting = inp.fasting === "yes" || inp.fasting === "no" ? inp.fasting : "unknown";
    const meds = inp.meds || {};
    const v = { waist: num(inp.waist), sbp: num(inp.sbp), dbp: num(inp.dbp), fpg: num(inp.fpg), tg: num(inp.tg), hdl: num(inp.hdl) };
    const comp = [];
    const mk = (def, status, value, reason, treated) => comp.push({ id: def.id, label: def.label, unit: def.unit, threshold: sex === "F" ? def.female : def.male, status, value, reason, treated: !!treated, source: def.source, requiresFasting: def.requiresFasting });
    const [dWaist, dBp, dFpg, dTg, dHdl] = METABOLIC;
    // 腰圍（門檻依性別；性別未知不能預設為男性）
    if (!sexKnown) mk(dWaist, "insufficient", v.waist, "缺少性別：腰圍門檻依性別而不同，無法判定")
    else if (v.waist == null) mk(dWaist, "insufficient", null, "沒有腰圍數值");
    else if (v.waist >= (sex === "F" ? 80 : 90)) mk(dWaist, "met", v.waist, `腰圍 ${v.waist} cm`);
    else mk(dWaist, "not_met", v.waist, `腰圍 ${v.waist} cm`);
    // 血壓：任一達標即符合；只有一個數值且未達標時，另一個可能達標，所以資料不足
    const sHit = v.sbp != null && v.sbp >= 130, dHit = v.dbp != null && v.dbp >= 85;
    if (sHit || dHit) mk(dBp, "met", `${v.sbp ?? "—"}/${v.dbp ?? "—"}`, `血壓 ${v.sbp ?? "—"}/${v.dbp ?? "—"} mmHg`, meds.bp);
    else if (v.sbp != null && v.dbp != null) mk(dBp, "not_met", `${v.sbp}/${v.dbp}`, `血壓 ${v.sbp}/${v.dbp} mmHg`, meds.bp);
    else mk(dBp, "insufficient", v.sbp != null || v.dbp != null ? `${v.sbp ?? "—"}/${v.dbp ?? "—"}` : null, v.sbp == null && v.dbp == null ? "沒有血壓數值" : "只有收縮壓或舒張壓其中一項，另一項可能達標", meds.bp);
    // 空腹血糖：欄位本身就是空腹血糖；使用者明確說不是空腹時不能判定
    if (v.fpg == null) mk(dFpg, "insufficient", null, "沒有空腹血糖數值", meds.glucose);
    else if (fasting === "no") mk(dFpg, "insufficient", v.fpg, "抽血時未空腹，血糖不能用空腹標準判定", meds.glucose);
    else if (v.fpg >= 100) mk(dFpg, "met", v.fpg, `空腹血糖 ${v.fpg} mg/dL${fasting === "unknown" ? "（空腹狀態未確認，依欄位名稱視為空腹）" : ""}`, meds.glucose);
    else mk(dFpg, "not_met", v.fpg, `空腹血糖 ${v.fpg} mg/dL${fasting === "unknown" ? "（空腹狀態未確認，依欄位名稱視為空腹）" : ""}`, meds.glucose);
    // 空腹三酸甘油酯：必須確認空腹
    if (v.tg == null) mk(dTg, "insufficient", null, "沒有三酸甘油酯數值", meds.tgHdl);
    else if (fasting !== "yes") mk(dTg, "insufficient", v.tg, fasting === "no" ? "抽血時未空腹，三酸甘油酯不能用空腹標準判定" : "未確認是否空腹；標準是「空腹」三酸甘油酯", meds.tgHdl);
    else if (v.tg >= 150) mk(dTg, "met", v.tg, `空腹三酸甘油酯 ${v.tg} mg/dL`, meds.tgHdl);
    else mk(dTg, "not_met", v.tg, `空腹三酸甘油酯 ${v.tg} mg/dL`, meds.tgHdl);
    // HDL（門檻依性別；性別未知不能預設為男性）
    if (!sexKnown) mk(dHdl, "insufficient", v.hdl, "缺少性別：HDL 門檻依性別而不同，無法判定", meds.tgHdl);
    else if (v.hdl == null) mk(dHdl, "insufficient", null, "沒有 HDL 數值", meds.tgHdl);
    else if (v.hdl < (sex === "F" ? 50 : 40)) mk(dHdl, "met", v.hdl, `HDL ${v.hdl} mg/dL`, meds.tgHdl);
    else mk(dHdl, "not_met", v.hdl, `HDL ${v.hdl} mg/dL`, meds.tgHdl);

    const count = (s) => comp.filter((c) => c.status === s).length;
    const met = count("met"), unk = count("insufficient"), notMet = count("not_met");
    let code, text;
    if (met >= 3) { code = "meets"; text = `符合代謝症候群判定（五項中 ${met} 項符合，標準為 3 項以上）`; }
    else if (met + unk >= 3) { code = "insufficient"; text = `資料不足：目前符合 ${met} 項，另有 ${unk} 項無法判定；補齊後最多可能到 ${met + unk} 項`; }
    else { code = "not_meets"; text = `不符合：目前符合 ${met} 項，即使其餘 ${unk} 項都達標也只有 ${met + unk} 項（未達 3 項）`; }
    // 對照：把「已用藥」的未達標項目視為符合（國際常見做法；國健署頁面未載明，待查證）
    const treatedFlip = comp.filter((c) => c.treated && c.status !== "met" && c.status !== "insufficient").length;
    const metIfTreated = met + treatedFlip;
    const treatment = { metCountIfTreatmentCounts: metIfTreated, wouldChange: met < 3 && metIfTreated >= 3, verification: "pending",
      note: "已用藥者是否視為符合，國健署頁面沒有說明；這裡的主要結論只看量測值。此欄是「把已用藥且量測未達標的項目視為符合」的對照，待查證。" };
    return { components: comp, metCount: met, notMetCount: notMet, insufficientCount: unk, conclusion: { code, text }, treatment, fasting,
      sources: [SOURCES.hpa_metabolic], disclaimer: "代謝症候群是風險判定，不是疾病診斷；符合與否都需要醫師解讀，也不代表已確診糖尿病、高血壓或高血脂。" };
  }

  /** 已查證的單項提示（目前只有國健署：BMI 分級與代謝症候群各組成因子）。 */
  function verifiedHints(values, sex) {
    const out = [], v = values || {}, F = sex === "F";
    const bmi = has(v.bmi) ? +v.bmi : null;
    if (bmi != null) { const c = bmiCategory(bmi); if (c && c.id !== "normal") out.push({ id: "bmi_" + c.id, text: `BMI ${bmi}：${c.label}（${c.range}）`, source: "hpa_body", dx: null, question: c.id === "under" ? "BMI 偏低：近一年體重是否有非預期的下降？" : "BMI 超過健康體重範圍：近一年體重變化與醫師建議為何？" }); }
    return out;
  }

  /** 尚未查證的參考線：只回傳「超過」的項目，一律標示 pending。 */
  function pendingHints(values) {
    const v = values || {};
    return PENDING.filter((r) => { const need = [r.field, r.also].filter(Boolean); return need.some((k) => has(v[k])) && r.test(Object.fromEntries(Object.keys(v).map((k) => [k, num(v[k])]))); })
      .map((r) => ({ id: r.id, text: r.label, dx: r.dx, question: r.q, verification: "pending" }));
  }

  const api = { SOURCES, METABOLIC, BMI_LEVELS: BMI.map(({ id, label, range }) => ({ id, label, range })), PENDING_RULES: PENDING.map(({ id, label, dx, verification }) => ({ id, label, dx, verification })), bmiCategory, evalMetabolicSyndrome, verifiedHints, pendingHints };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBHealthRules = api;
})(typeof window !== "undefined" ? window : globalThis);
