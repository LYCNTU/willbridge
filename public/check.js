/* WillBridge 照護準備度檢查（瀏覽器版）
   - 公開入口：本人或家人回答 9 題，不需要任何健康資料
   - 選填：本人授權健保「健康存摺」後，只把就醫與用藥紀錄轉成幾個「是／否」，原始明細不留存
   - 結果是「該不該現在開始安排」，不是失智機率，也不是醫療診斷
   健保部分為模擬：正式版需依「健康存摺 SDK 使用管理要點」申請介接，由本人在健保快易通 App 授權。
   所有範例資料皆為虛構。 */
(function (root) {
  "use strict";

  /* ---------- 題目 ---------- */
  // {p} 會換成「您」或「長輩」
  const AGES = [["u60", "未滿 60 歲"], ["60", "60 到 69 歲"], ["70", "70 到 79 歲"], ["80", "80 歲以上"]];
  const QUESTIONS = [
    { key: "recent", group: "memory", q: "最近一兩年，{p}是不是比以前更常忘記剛發生的事，或重複問同一件事？" },
    { key: "money", group: "memory", q: "算錢、繳帳單、跑銀行這些事，{p}是不是比以前吃力？" },
    { key: "appoint", group: "memory", q: "{p}會不會忘記約好的時間，或忘了吃藥？" },
    { key: "lost", group: "memory", q: "在熟悉的地方，{p}有沒有迷路或一時找不到路過？" },
    { key: "interest", group: "memory", q: "{p}對以前喜歡的事，興趣是不是明顯變少？" },
    { key: "chronic", group: "risk", q: "{p}有沒有高血壓、糖尿病或膽固醇過高？已經在吃藥控制也算。" },
    { key: "hearing", group: "risk", q: "{p}的聽力是不是變差，常要別人大聲說話，但沒有戴助聽器？" },
    { key: "stroke", group: "risk", q: "{p}曾經中風，或走路、動作明顯變慢？" },
  ];
  const ANS = [["yes", "有"], ["no", "沒有"], ["unsure", "不確定"]];

  /* ---------- 健保健康存摺（模擬、虛構） ---------- */
  const NHI_SAMPLES = {
    chronic: { label: "虛構資料一：有慢性病，沒有記憶相關診斷",
      visits: [
        { date: "2026-10-02", dept: "家醫科", icd: "I10", name: "原發性高血壓" },
        { date: "2026-08-14", dept: "新陳代謝科", icd: "E11.9", name: "第二型糖尿病" },
        { date: "2026-03-20", dept: "耳鼻喉科", icd: "H91.10", name: "老年性聽力損失" },
        { date: "2025-12-11", dept: "眼科", icd: "H25.9", name: "老年性白內障" },
        { date: "2025-11-02", dept: "皮膚科", icd: "L30.9", name: "皮膚炎" },
      ],
      meds: [{ date: "2026-10-02", drug: "Amlodipine" }, { date: "2026-08-14", drug: "Metformin" }] },
    cognitive: { label: "虛構資料二：近期有輕度認知障礙診斷",
      visits: [
        { date: "2026-10-15", dept: "神經內科", icd: "G31.84", name: "輕度認知障礙" },
        { date: "2026-09-03", dept: "神經內科", icd: "R41.3", name: "記憶力減退" },
        { date: "2026-07-21", dept: "家醫科", icd: "I10", name: "原發性高血壓" },
        { date: "2026-02-08", dept: "精神科", icd: "F32.9", name: "憂鬱症" },
        { date: "2024-06-30", dept: "牙科", icd: "K02.9", name: "齲齒" },
      ],
      meds: [{ date: "2026-10-15", drug: "Donepezil" }, { date: "2026-07-21", drug: "Losartan" }] },
  };
  const RULES = [
    { key: "cognitive_dx", label: "有記憶或認知相關的診斷", test: (v) => /^(F0[0-3]|G30|G31\.8|G31\.84)/.test(v.icd) },
    { key: "dementia_med", label: "有在用治療失智的藥", med: /donepezil|rivastigmine|galantamine|memantine/i },
    { key: "stroke", label: "有中風紀錄", test: (v) => /^I6[0-4]/.test(v.icd) },
    { key: "parkinson", label: "有巴金森氏症紀錄", test: (v) => /^G20/.test(v.icd) },
    { key: "chronic", label: "有高血壓、糖尿病或高血脂", test: (v) => /^(I1[0-5]|E1[0-4]|E78)/.test(v.icd) },
    { key: "hearing", label: "有聽力損失紀錄", test: (v) => /^H9[01]/.test(v.icd) },
    { key: "depression", label: "有憂鬱相關紀錄", test: (v) => /^F3[23]/.test(v.icd) },
  ];
  // 只回傳是／否與最近日期；原始明細不回傳、不保存
  function readNhi(sampleKey, scope) {
    const s = NHI_SAMPLES[sampleKey];
    const since = scope === "1y" ? "2025-12-01" : "2023-12-01";
    const visits = s.visits.filter((v) => v.date >= since), meds = s.meds.filter((m) => m.date >= since);
    const flags = {};
    for (const r of RULES) {
      const hits = r.med ? meds.filter((m) => r.med.test(m.drug)).map((m) => m.date) : visits.filter(r.test).map((v) => v.date);
      flags[r.key] = { yes: hits.length > 0, last: hits.sort().pop() || null, label: r.label };
    }
    return { flags, read: visits.length + meds.length, scope, kept: RULES.length };
  }

  /* ---------- 判讀 ---------- */
  const LEVEL = {
    now: { title: "建議現在就開始安排", tone: "now" },
    year: { title: "建議今年內開始規劃", tone: "year" },
    learn: { title: "目前不急，可以先了解", tone: "learn" },
  };
  function assess(age, answers, nhi, who = "self") {
    const p = who === "self" ? "您" : "長輩";
    const yes = (k) => answers[k] === "yes";
    const mem = QUESTIONS.filter((q) => q.group === "memory" && yes(q.key));
    const risk = QUESTIONS.filter((q) => q.group === "risk" && yes(q.key));
    const unsure = QUESTIONS.filter((q) => answers[q.key] === "unsure").length;
    const F = nhi ? nhi.flags : {};
    const f = (k) => !!(F[k] && F[k].yes);
    const reasons = [];
    if (mem.length) reasons.push({ src: "回答", t: `記憶與處理事情的題目，有 ${mem.length} 題回答「有」` });
    if (f("cognitive_dx")) reasons.push({ src: "健保紀錄", t: `${F.cognitive_dx.label}（最近一次 ${F.cognitive_dx.last}）` });
    if (f("dementia_med")) reasons.push({ src: "健保紀錄", t: F.dementia_med.label });
    ["stroke", "parkinson"].forEach((k) => f(k) && reasons.push({ src: "健保紀錄", t: F[k].label }));
    const rf = new Set(risk.map((q) => q.key));
    if (f("chronic")) rf.add("chronic"); if (f("hearing")) rf.add("hearing"); if (f("stroke")) rf.add("stroke"); if (f("depression")) rf.add("depression");
    if (rf.size) reasons.push({ src: nhi ? "回答與健保紀錄" : "回答", t: `有 ${rf.size} 項常見、可以改善的風險因子（例如血壓、血糖、聽力、心情）` });
    if (age === "70" || age === "80") reasons.push({ src: "回答", t: age === "80" ? "80 歲以上" : "70 到 79 歲" });

    let level = "learn";
    if (f("cognitive_dx") || f("dementia_med") || mem.length >= 2) level = "now";
    else if (mem.length === 1 || f("stroke") || f("parkinson") || age === "80" || (age === "70" && rf.size >= 2)) level = "year";

    const advice = [];
    if (f("cognitive_dx") || f("dementia_med")) advice.push(`健保紀錄顯示${p}已經在看記憶相關的門診。趁現在還能自己簽名、自己決定，把照顧費放進信託，是最能保護${p}的時間點。`);
    else if (mem.length) advice.push(`建議${p === "您" ? "" : "陪長輩"}找神經內科或家醫科做一次記憶檢查。各縣市也有失智共同照護中心可以諮詢。`);
    if (rf.size) advice.push("控制血壓、血糖，聽力變差就配助聽器，這些都是醫學上建議、可以改善的事。");
    advice.push(level === "learn" ? "現在不急著做決定，可以先試算看看，以後需要時要準備多少錢。" : "下一步：試算以後的照顧費要準備多少，再請華南顧問一起看。");
    advice.push("想先問長照服務，可以撥長照專線 1966。");
    return { level, ...LEVEL[level], reasons, advice, unsure, memCount: mem.length, riskCount: rf.size };
  }

  // 工作台：把健保授權結果轉成「診斷證明」格可用的文件（只有是否確診與日期，沒有醫師對意思能力的說明）
  function nhiToMedicalDoc(nhi) {
    const F = nhi.flags, dx = F.cognitive_dx;
    const out = { name: "健保紀錄確認（本人授權）", type: "medical", items: [], policies: [], taxable_real_estate: 0,
      fields: { diagnosis: dx.yes ? "認知相關診斷（健保紀錄）" : "", diagnosis_date: dx.last || "", cognitive: dx.yes || F.dementia_med.yes, capable: false, source: "nhi" },
      checks: [], warnings: [], info: [] };
    if (dx.yes || F.dementia_med.yes) {
      out.checks.push(`健保紀錄有${dx.yes ? `認知相關診斷（最近一次 ${dx.last}）` : ""}${dx.yes && F.dementia_med.yes ? "，並且" : ""}${F.dementia_med.yes ? "在用治療失智的藥" : ""}`);
      out.checks.push("屬認知退化：健康狀態會設為「已確診認知退化初期」，方案不建議新投保");
      out.warnings.push("健保紀錄只能確認有診斷，不能證明簽約時的意思能力；簽約前仍需醫師評估或見證、公證");
    } else {
      out.warnings.push("健保紀錄沒有認知相關診斷；若客戶已確診，請改上傳診斷證明");
    }
    out.info.push(`由客戶本人授權讀取 ${nhi.read} 筆紀錄，只保留 ${nhi.kept} 個是／否結果，原始明細未保存`);
    return out;
  }

  const api = { AGES, QUESTIONS, ANS, NHI_SAMPLES, readNhi, assess, nhiToMedicalDoc, LEVEL };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBCheck = api;
})(typeof window !== "undefined" ? window : globalThis);
