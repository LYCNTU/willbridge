/* care.js — 醫療與長照費用推估（瀏覽器端）
 * 資料來自同組夥伴建立、附官方來源的模組與資料檔：
 *   - data/care_scenarios.json（照護情境、需求、可探詢服務、提醒問題）
 *   - data/ltc_benefits_tw.json（長照 2.0 照顧給付額度、部分負擔，附法規來源）
 *   - data/care_costs_tw.json（照護成本資料庫）
 *   以及 willbridge/care_costs.py、care_scenarios.py、ltc_benefits.py（後端／Agent 使用）
 * 下面的表格數字即摘自上述資料檔；毛照護費用為示範假設，CMS 等級與給付須經照管專員評估核定。
 */
(function (root) {
  // 長照 2.0「照顧及專業服務」每月給付額度（來源：ltc_benefits_tw.json / 衛福部給付及支付基準）
  const CARE_MONTHLY = { 2: 10020, 3: 15460, 4: 18580, 5: 24100, 6: 28070, 7: 32090, 8: 36180 };
  // 部分負擔率（身分別；1 低收、2 中低收、3 一般戶）
  const COPAY = { 1: 0, 2: 5, 3: 16 };
  const IDENTITY_LABEL = { 3: "一般戶（部分負擔 16%）", 2: "中低收入戶（5%）", 1: "低收入戶（0%）" };

  // 夥伴 care_scenarios.json 的五種情境 ＋ 示範用的每月毛照護費／生活費／對應 CMS
  const SCENARIOS = {
    healthy: { label: "健康時的預先規劃", cms: 0, gross: 0, living: 30000,
      needs: ["維持自主生活", "預先討論照護偏好與財產管理安排"],
      services: [] },
    mild_dementia: { label: "早期失智照護情境", cms: 3, gross: 30000, living: 30000,
      needs: ["可能需要提醒及部分日常協助", "認知促進及照顧者支持"],
      services: ["失智據點", "失智共照中心", "依需求評估居家服務"] },
    moderate_dementia: { label: "中度失智、需要生活協助", cms: 5, gross: 50000, living: 30000,
      needs: ["日常生活支持", "照顧者喘息", "交通及安全安排"],
      services: ["日間照顧", "居家服務", "小規模多機能", "交通接送", "喘息服務"] },
    severe_dementia: { label: "重度失智、高度依賴照護", cms: 8, gross: 85000, living: 35000,
      needs: ["密集生活協助", "持續照護支付", "家庭支持"],
      services: ["居家照護", "住宿式長照機構（含失智照護）", "輔具及無障礙改善"] },
    physical_disability: { label: "身體功能受限（例如中風後）", cms: 6, gross: 60000, living: 30000,
      needs: ["依功能需求安排日常協助", "專業服務及輔具評估"],
      services: ["居家服務", "長照專業服務", "輔具及無障礙改善", "交通接送"] },
  };

  // 單月長照給付：offset ＝ 給付額度 ×（1 － 部分負擔率）
  function benefit(cms, identity) {
    const tariff = CARE_MONTHLY[cms] || 0;
    const copay = COPAY[identity] != null ? COPAY[identity] : 16;
    const offset = Math.round(tariff * (1 - copay / 100));
    return { tariff, copay, offset };
  }

  function estimate(scenarioKey, identity, confirmed) {
    const s = SCENARIOS[scenarioKey] || SCENARIOS.healthy;
    const b = s.cms ? benefit(s.cms, identity || 3) : { tariff: 0, copay: 0, offset: 0 };
    // 未核定時保守起見不扣給付，以自付毛額試算
    const applied = confirmed && s.cms ? Math.min(b.offset, s.gross) : 0;
    const net = Math.max(0, s.gross - applied);
    return {
      key: scenarioKey, scenario: s.label, cms: s.cms, gross: s.gross, living: s.living,
      needs: s.needs, services: s.services,
      tariff: b.tariff, copay: b.copay, offset: b.offset, applied, net, confirmed: !!confirmed,
      note: s.cms
        ? `CMS ${s.cms} 照顧及專業服務每月額度 ${b.tariff.toLocaleString()} 元，${IDENTITY_LABEL[identity || 3]}；` +
          (confirmed ? "已假設核定，給付已抵扣。" : "尚未核定，先不扣給付、以自付毛額保守試算。")
        : "目前健康、尚無長照資格；先用生活費與未來情境準備。",
    };
  }

  const SOURCES = [
    "衛福部《長期照顧給付及支付基準》——照顧給付額度與部分負擔（ltc_benefits_tw.json）",
    "衛福部失智照護與長照服務資源、1966 專線（care_scenarios.json）",
    "照護成本資料庫（care_costs_tw.json，含官方支付價與機構報價）",
  ];

  const api = { CARE_MONTHLY, COPAY, IDENTITY_LABEL, SCENARIOS, benefit, estimate, SOURCES };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBCare = api;
})(typeof window !== "undefined" ? window : globalThis);
