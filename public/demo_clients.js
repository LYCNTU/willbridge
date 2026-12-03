/* 三組虛構示範客戶：財務、家庭、目標完全相同，只有健康資料不同（用來驗證健康是否真的影響金融規劃）。
   健康文件放在 samples/，由頁面或測試用 fetch 讀取。 */
(function (root) {
  "use strict";
  const finance = () => ({
    deposits: 12000000, funds: 15000000, bonds: 3000000, realEstateHome: 25000000, realEstateOther: 0, liabilities: 0,
    monthlyIncome: 20000, monthlyLiving: 80000,
    policies: [
      { name: "定期壽險", type: "life", sum_assured: 5000000, confirmed: true },
      { name: "實支實付醫療險", type: "medical", lump_sum: 300000, confirmed: true },
    ],
  });
  const base = (id, name, careCapacity) => ({ id, name, age: 65, sex: "M", finance: finance(),
    family: { spouse: true, children: 2, careCapacity, carePreference: "home" },
    goals: { riskTolerance: 3, legacyTarget: 10000000, successTarget: 0.85 } });
  const DEMOS = {
    A: { label: "A｜健康退休型", desc: "健檢無明顯異常、日常功能良好", client: base("DEMO-A", "示範客戶 A（虛構）", "enough"),
      docs: [{ file: "samples/health_report_A.txt", kind: "text" }, { file: "samples/mhb_A.json", kind: "json" }], icope: { cognition: "normal", mobility: "normal" } },
    B: { label: "B｜慢性疾病風險型", desc: "血壓、血糖、LDL、BMI 偏高", client: base("DEMO-B", "示範客戶 B（虛構）", "enough"),
      docs: [{ file: "samples/health_report_B.txt", kind: "text" }, { file: "samples/mhb_B.json", kind: "json" }], icope: { cognition: "normal", mobility: "normal" } },
    C: { label: "C｜失能照護需求型", desc: "認知與行動退化訊號、家庭照顧人力有限", client: base("DEMO-C", "示範客戶 C（虛構）", "limited"),
      docs: [{ file: "samples/health_report_C.txt", kind: "text" }, { file: "samples/mhb_C.xml", kind: "xml" }], icope: {} },
  };
  async function loadDocs(demo, fetcher) {
    const f = fetcher || ((u) => fetch(u).then((r) => { if (!r.ok) throw new Error(`${u} ${r.status}`); return r.text(); }));
    return Promise.all(demo.docs.map(async (d) => ({ name: d.file.split("/").pop(), kind: d.kind, content: await f(d.file) })));
  }
  const api = { DEMOS, loadDocs };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBDemos = api;
})(typeof window !== "undefined" ? window : globalThis);
