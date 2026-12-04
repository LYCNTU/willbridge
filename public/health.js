/* WillBridge V2 — Health-to-Wealth Engine（瀏覽器與 Node 共用）
 *
 * 資料流：健康文件 → HealthProfile → 健康風險 → 人生情境 → 醫療/長照費用 → 逐年現金流
 *        → 蒙地卡羅 → 資產配置／保險缺口／信託／遺產 → 方案驗證（未達標就重新規劃）→ 報告
 *
 * 原則
 * - 所有金額由這裡的確定性程式計算；Agent（規劃器）只決定「下一步呼叫哪個工具」。
 * - 健康風險是「規劃優先度」，不是疾病機率，也不是醫療診斷。
 * - 費用分成「官方資料」與「示範假設」，每筆都有來源欄位；長照給付與未確認的保險理賠只列為條件情境，不當成保證收入。
 * - 健康狀況不會改變客戶的風險承受度（KYC）；它只改變支出、流動性與照護安排。
 * - 健康存摺匯入格式是本專案自訂的模擬格式（WB-MHB-DEMO），未介接健保署。
 */
(function (root) {
  "use strict";
  const req = (n) => (typeof require !== "undefined" ? require(n) : null);
  const WB = root.WB || req("./engine.js");
  const MP = root.WBProducts || req("./products.js");
  const CA = root.WBCare || req("./care.js");
  const HR = root.WBHealthRules || req("./health_rules.js"); // 集中管理的健康判讀規則（機構、來源 URL、版本、查證狀態）；沒載入時代謝症候群分析停用，不假裝有結果

  /* =====================================================================
   * 1. HealthProfile 欄位定義（含中英文別名、單位換算、合理範圍）
   * ===================================================================== */
  const MG = "mg/dL";
  const FIELDS = {
    height: { label: "身高", unit: "cm", aliases: ["身高", "Height"], range: [120, 210] },
    weight: { label: "體重", unit: "kg", aliases: ["體重", "Weight"], range: [30, 200] },
    bmi: { label: "BMI", unit: "kg/m²", implicit: true, aliases: ["身體質量指數", "BMI"], range: [12, 60] },
    waistCircumference: { label: "腰圍", unit: "cm", aliases: ["腰圍", "Waist"], range: [50, 160] },
    systolicBP: { label: "收縮壓", unit: "mmHg", aliases: ["收縮壓", "SBP"], range: [70, 260] },
    diastolicBP: { label: "舒張壓", unit: "mmHg", aliases: ["舒張壓", "DBP"], range: [40, 160] },
    fastingGlucose: { label: "空腹血糖", unit: MG, aliases: ["空腹血糖", "飯前血糖", "Glucose AC", "AC Sugar", "FPG", "FBS", "血糖", "Glucose"], range: [40, 600], conv: { "mmol/L": 18 } },
    hba1c: { label: "糖化血色素", unit: "%", implicit: true, aliases: ["糖化血色素", "HbA1c", "A1c"], range: [3, 20] },
    totalCholesterol: { label: "總膽固醇", unit: MG, aliases: ["總膽固醇", "Total Cholesterol", "T-Cho", "T-CHO", "TC"], range: [50, 500], conv: { "mmol/L": 38.67 } },
    ldl: { label: "低密度脂蛋白膽固醇", unit: MG, aliases: ["低密度脂蛋白膽固醇", "低密度脂蛋白", "LDL-C", "LDL"], range: [20, 400], conv: { "mmol/L": 38.67 } },
    hdl: { label: "高密度脂蛋白膽固醇", unit: MG, aliases: ["高密度脂蛋白膽固醇", "高密度脂蛋白", "HDL-C", "HDL"], range: [10, 150], conv: { "mmol/L": 38.67 } },
    triglycerides: { label: "三酸甘油酯", unit: MG, aliases: ["三酸甘油酯", "Triglyceride", "TG"], range: [20, 3000], conv: { "mmol/L": 88.57 } },
    creatinine: { label: "肌酸酐", unit: MG, aliases: ["肌酸酐", "Creatinine", "CRE", "Cr"], range: [0.2, 15], conv: { "µmol/L": 1 / 88.4, "umol/L": 1 / 88.4 } },
    egfr: { label: "腎絲球過濾率", unit: "mL/min/1.73m²", implicit: true, aliases: ["腎絲球過濾率", "eGFR"], range: [3, 150] },
    urineProtein: { label: "尿蛋白", unit: "級", aliases: ["尿蛋白", "Urine Protein"], range: [0, 4], qualitative: true },
    ast: { label: "AST（GOT）", unit: "U/L", implicit: true, aliases: ["天門冬胺酸轉胺酶", "SGOT", "GOT", "AST"], range: [3, 3000] },
    alt: { label: "ALT（GPT）", unit: "U/L", implicit: true, aliases: ["丙胺酸轉胺酶", "SGPT", "GPT", "ALT"], range: [3, 3000] },
    uricAcid: { label: "尿酸", unit: MG, aliases: ["尿酸", "Uric Acid", "UA"], range: [1, 20], conv: { "µmol/L": 1 / 59.48, "umol/L": 1 / 59.48 } },
    uacr: { label: "尿白蛋白/肌酸酐比（UACR）", unit: "mg/g", aliases: ["尿白蛋白/肌酸酐比", "尿液白蛋白肌酸酐比值", "尿白蛋白肌酸酐比", "尿微量白蛋白", "UACR", "ACR"], range: [0, 5000], conv: { "mg/mmol": 8.84 } },
  };
  const ICOPE = { cognition: "認知", mobility: "行動", nutrition: "營養", vision: "視力", hearing: "聽力", mood: "情緒" };
  // ICD-10 → 規劃用病史分類
  const ICD = [
    [/^I1[0-5]/, "hypertension", "高血壓"], [/^E1[0-4]/, "diabetes", "糖尿病"], [/^E78/, "hyperlipidemia", "高血脂"],
    [/^N18/, "ckd", "慢性腎臟病"], [/^I2[0-5]/, "chd", "冠狀動脈心臟病"], [/^I6[0-9]/, "stroke", "腦血管疾病／中風"],
    [/^(F0[0-3]|G30)/, "dementia", "失智症"], [/^G31/, "mci", "輕度認知障礙／退化"], [/^G20/, "parkinson", "帕金森氏症"],
    [/^C/, "cancer", "癌症"], [/^M1[5-7]/, "osteoarthritis", "退化性關節炎"], [/^F3[23]/, "depression", "憂鬱症"],
  ];
  const DX_LABEL = Object.fromEntries(ICD.map((x) => [x[1], x[2]]));
  const DX_WORDS = [["高血壓", "hypertension"], ["糖尿病", "diabetes"], ["高血脂", "hyperlipidemia"], ["慢性腎臟病", "ckd"], ["冠心病", "chd"],
    ["中風", "stroke"], ["失智", "dementia"], ["輕度認知障礙", "mci"], ["帕金森", "parkinson"], ["癌", "cancer"], ["關節炎", "osteoarthritis"], ["憂鬱", "depression"],
    ["血脂異常", "hyperlipidemia"], ["高膽固醇", "hyperlipidemia"], ["慢性腎病", "ckd"], ["心肌梗塞", "chd"], ["冠狀動脈", "chd"], ["腦梗塞", "stroke"], ["腦出血", "stroke"], ["阿茲海默", "dementia"]];

  const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const isAscii = (s) => /^[\x00-\x7f]+$/.test(s);
  function aliasRe(a) { return isAscii(a) ? `(?<![A-Za-z])${esc(a)}(?![A-Za-z])` : esc(a); }
  function fieldForName(name) {
    if (!name) return null;
    const n = String(name).trim();
    for (const [k, f] of Object.entries(FIELDS)) for (const a of f.aliases) if (new RegExp(`^${aliasRe(a)}`, "i").test(n) || new RegExp(aliasRe(a), "i").test(n)) return k;
    if (/血壓|Blood Pressure/i.test(n)) return "bp";
    return null;
  }
  function normDate(s) {
    if (!s) return null;
    const m = String(s).match(/(\d{2,4})\s*[\/\-.年]\s*(\d{1,2})\s*[\/\-.月]\s*(\d{1,2})/);
    if (!m) return null;
    let y = +m[1]; if (y < 1911) y += 1911; // 民國年
    return `${y}-${String(m[2]).padStart(2, "0")}-${String(m[3]).padStart(2, "0")}`;
  }
  // 單位換算：回傳 {value, unit, status}
  function normalize(key, value, unit) {
    const f = FIELDS[key]; if (!f) return { value, unit, status: "unknown_field" };
    let v = +value, u = (unit || "").trim().replace(/\u03bc/g, "\u00b5"), status = "parsed"; // PDF 常用希臘字母 μ，換算表用微符號 µ
    if (key === "hba1c" && /^mmol\/mol$/i.test(u)) { v = +(0.0915 * v + 2.15).toFixed(1); u = "%"; status = "converted"; } // IFCC → NGSP
    if (u && f.conv && status !== "converted") { const hit = Object.keys(f.conv).find((x) => x.toLowerCase() === u.toLowerCase()); if (hit) { v = +(v * f.conv[hit]).toFixed(key === "creatinine" ? 2 : key === "uricAcid" ? 1 : 0); u = f.unit; status = "converted"; } }
    if (u && status !== "converted" && u.toLowerCase() !== f.unit.toLowerCase() && !/^(kg\/m|ml\/min)/i.test(u)) status = "unit_unconfirmed"; // 不認得的單位：保留原值、不換算
    if (!u) { u = f.unit; status = f.implicit ? "parsed" : "unit_unconfirmed"; }
    if (status !== "unit_unconfirmed" && (v < f.range[0] || v > f.range[1])) status = "out_of_range";
    return { value: v, unit: u, status };
  }
  const PROTEIN = [[/^(-|－|陰性|negative|neg)/i, 0], [/^(±|trace|微量)/i, 0.5], [/^\+{4}|^4\+/, 4], [/^\+{3}|^3\+/, 3], [/^\+{2}|^2\+/, 2], [/^\+|^1\+|^陽性|^positive/i, 1]];

  /* =====================================================================
   * 2. Health Document Parser（文字／PDF 文字層／健康存摺 JSON／XML）
   * ===================================================================== */
  // PDF 文字層常見問題：字型把「身、高、血、白、行、力」等字對應到康熙部首（U+2F00–U+2FDF）或部首補充（U+2E80–U+2EFF）碼位，
  // 且在中文字之間插入空白。逐字 NFKC 還原部首、移除中文字之間的空白（不動全形標點與數字）。
  function normalizeExtractedText(text) {
    const CJK = "\u3400-\u9FFF\u3000-\u303F\uFF01-\uFF1F（）【】";
    return String(text).replace(/[\u2E80-\u2EFF\u2F00-\u2FDF]/g, (ch) => ch.normalize("NFKC"))
      .replace(new RegExp(`([${CJK}])[ \t]+(?=[${CJK}])`, "g"), "$1")
      .replace(/^[ \t]+|[ \t]+$/gm, "");
  }
  // 參考範圍不是檢驗結果：先移除「參考值 70-99」「(70–99)」「<200」等，再找結果數值；範圍另存 referenceRange
  function stripRanges(line) {
    const ranges = [];
    let t = line.replace(/(參考值|參考範圍|參考區間|正常值|正常範圍|Ref(?:erence)?(?:\s*Range)?)\s*[:：]?\s*([<>≦≧≤≥]?\s*\d+(?:\.\d+)?(?:\s*[-~–～]\s*\d+(?:\.\d+)?)?)/gi, (m, a, r) => { ranges.push(r.replace(/\s+/g, "")); return " "; });
    t = t.replace(/[（(\[]\s*([<>≦≧≤≥]?\s*\d+(?:\.\d+)?\s*(?:[-~–～]\s*\d+(?:\.\d+)?)?)\s*[)）\]]/g, (m, r) => { ranges.push(r.replace(/\s+/g, "")); return " "; });
    t = t.replace(/(?<![\d\/\-.])(\d+(?:\.\d+)?)\s*[~–～]\s*(\d+(?:\.\d+)?)(?![\d\/\-.])/g, (m) => { ranges.push(m.replace(/\s+/g, "")); return " "; });
    t = t.replace(/(?<![\d\/\-.])(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)(?![\d\/\-.])(?=\s|$|[^\d])/g, (m, a, b) => { if (+a < +b) { ranges.push(m.replace(/\s+/g, "")); return " "; } return m; });
    t = t.replace(/(?:^|\s)[<>≦≧≤≥]\s*\d+(?:\.\d+)?/g, (m) => { ranges.push(m.trim()); return " "; });
    return { text: t, ranges };
  }
  const STATUS_V6 = { parsed: "unconfirmed", converted: "unconfirmed", manual: "confirmed", derived: "derived", out_of_range: "unconfirmed", unit_unconfirmed: "unconfirmed", needs_confirm: "unconfirmed", conflict: "conflicting", illegible: "missing" };
  // V6 HealthProfile 欄位（保留 V3 欄位 key/value/unit/raw/date/source/excerpt/status 相容）
  function v6rec(r, x = {}) {
    const f = FIELDS[r.key] || {};
    return { ...r, fieldId: r.key, displayName: f.label || r.key, originalValue: x.originalValue != null ? x.originalValue : String(r.raw || r.value),
      originalUnit: x.originalUnit !== undefined ? x.originalUnit : r.unit, referenceRange: x.referenceRange || null, examinationDate: r.date || null,
      sourceDocument: x.sourceDocument || r.source, sourcePage: x.sourcePage || null, originalText: x.originalText || r.excerpt || "", abnormalFlag: x.abnormalFlag || null,
      extractionMethod: x.extractionMethod || null, confirmationStatus: x.confirmationStatus || STATUS_V6[r.status] || "unconfirmed",
      requiresReview: x.requiresReview != null ? x.requiresReview : !["manual", "derived"].includes(r.status) };
  }
  // 文字層頁碼標記：前端把 PDF 各頁以「[[第 N 頁]]」分隔，解析時可回報來源頁碼
  const PAGE_MARK = /^\[\[第\s*(\d+)\s*頁\]\]$/;
  // 尿蛋白定性結果：陰性／Trace／微量／±／+/-／1+～4+／+～++++／陽性（不接受「尿白蛋白」「UACR」）
  const UP_VAL = "(陰性|negative|neg\\b|trace|微量|±|\\+\\/-|[1-4]\\s*\\+|\\+{1,4}|陽性|positive|－|-(?![\\d]))";
  const UP_RE = new RegExp(`(?<!白)(?:尿蛋白|Urine\\s*protein|U-?PRO(?:TEIN)?)(?:\\s*(?:Urine\\s*protein|\\(?定性\\)?|Protein))?\\s*[:：]?\\s*${UP_VAL}`, "i");
  function proteinGrade(s) { const t = String(s).replace(/\s+/g, "").replace(/^\+\/-$/, "±"); const hit = PROTEIN.find(([re]) => re.test(t)); return hit ? hit[1] : null; }
  // 病史／家族史：否定、懷疑、家人用語不能當成本人的確定病史
  const DX_NEG = /(無|否認|未曾|未有|沒有|尚未|排除|疑似|不排除|待確認|待排除|r\/o|rule\s*out|\?)/i;
  const KIN = /(母親|父親|母|父|兄|姊|姐|弟|妹|祖|外公|外婆|爺爺|奶奶|子女|兒子|女兒|家人|家族|配偶|太太|先生|丈夫|妻)/;
  const DX_EN = [[/\b(HTN|hypertension)\b/i, "hypertension"], [/\b(T2DM|T1DM|DM|diabetes(?: mellitus)?)\b/i, "diabetes"], [/\b(dyslipid(?:a)?emia|hyperlipid(?:a)?emia|hypercholesterol(?:a)?emia)\b/i, "hyperlipidemia"],
    [/\bCKD\b/i, "ckd"], [/\b(CAD|coronary artery disease)\b/i, "chd"], [/\b(stroke|CVA)\b/i, "stroke"], [/\b(dementia|alzheimer)/i, "dementia"], [/\bMCI\b/, "mci"], [/\bparkinson/i, "parkinson"]];
  function dxFromText(seg) { const c = DX_WORDS.filter(([w]) => seg.includes(w)).map(([, x]) => x); for (const [re, x] of DX_EN) if (re.test(seg) && !c.includes(x)) c.push(x); return c; }
  const ICOPE_LAB = { cognition: "認知", mobility: "行動", nutrition: "營養", vision: "視力", hearing: "聽力", mood: "(?:憂鬱|情緒)" };
  const ICOPE_TERM = /(無明顯警訊|未見異常|無異常|正常|通過|需複評|需追蹤|需評估|需轉介|有疑慮|異常|下降|疑似|未通過|警訊)/g;
  const IMAGING = /^(靜態心電圖|心電圖|ECG|EKG|胸部\s*X\s*光|X\s*光|CXR|腹部超音波|超音波|甲狀腺超音波|頸動脈超音波|眼底檢查|眼底|Fundus|電腦斷層|低劑量電腦斷層|LDCT|CT|MRI|核磁共振|骨密度|DXA|乳房攝影|大腸鏡|胃鏡)/i;
  const FINDING_BAD = /(脂肪肝|結節|鈣化|擴大|狹窄|異常|病變|腫|囊腫|骨質疏鬆|骨質減少|缺血|心律不整|斑塊|息肉|陰影|浸潤|水腎|結石)/;
  const FINDING_NEG = /(未見|無明顯|無|正常|沒有)/;
  function parseHealthText(text, source = "上傳文件") {
    const out = { source, records: [], diagnoses: [], icope: {}, icopeDetail: {}, person: {}, lifestyle: {}, warnings: [], familyHistory: [], familyHistoryDetail: [], meds: [], findings: [], functionalNotes: [], doctorAdvice: [], falls: null };
    if (!text || !text.trim()) { out.error = "文件沒有可讀取的文字（若是掃描檔，需 OCR 或具視覺能力的模型，目前雲端未啟用）"; return out; }
    const t = normalizeExtractedText(text.replace(/\r/g, ""));
    const date = normDate((t.match(/(檢查日期|檢驗日期|報告日期|採檢日期|受檢日期|健檢日期|體檢日期|檢查日|Exam(?:ination)?\s*Date|Date\s*of\s*(?:Exam(?:ination)?|Service|Visit)|Report\s*Date|Date)[^\d\n]{0,15}([\d\/\-.年月]{6,12})/i) || [])[2]);
    out.date = date;
    const lines = t.split("\n");
    const seen = new Set();
    let page = null;
    const push = (key, raw, unit, excerpt, refRange, recDate = date, method = "pdf_text") => {
      if (seen.has(key)) return; seen.add(key);
      const n = normalize(key, raw, unit);
      out.records.push(v6rec({ key, value: n.value, unit: n.unit, raw: `${raw}${unit ? " " + unit : ""}`, date: recDate, source, excerpt: excerpt.trim().slice(0, 80), status: n.status },
        { originalValue: String(raw), originalUnit: unit || null, referenceRange: refRange || null, sourceDocument: source, sourcePage: page, extractionMethod: method }));
      if (n.status === "out_of_range") out.warnings.push(`${FIELDS[key].label} ${raw} 超出合理範圍，請確認`);
      if (n.status === "unit_unconfirmed") out.warnings.push(`${FIELDS[key].label} 單位不明或無法辨識（${raw}${unit ? " " + unit : ""}），保留原值、未納入分析，請確認`);
    };
    // 歷年比較表的較舊年度：另存為歷史紀錄（不當成本次結果、不占用本次欄位）
    const pushHist = (key, raw, unit, d, excerpt, isCur) => {
      if (isCur || d === date) {
        if (!seen.has(key)) return push(key, raw, unit, excerpt, null, date || d, "pdf_text_table");
        const cur = out.records.find((r) => r.key === key && r.date === d), n = normalize(key, raw, unit);
        if (cur && cur.value != null && n.value !== cur.value) out.warnings.push(`${FIELDS[key].label}：歷年比較表的本次數值 ${raw} 與檢驗表 ${cur.originalValue} 不同，請確認`);
        return;
      }
      if (out.records.some((r) => r.key === key && r.date === d)) return;
      const n = normalize(key, raw, unit);
      out.records.push(v6rec({ key, value: n.value, unit: n.unit, raw: `${raw}${unit ? " " + unit : ""}`, date: d, source, excerpt: excerpt.trim().slice(0, 80), status: n.status },
        { originalValue: String(raw), originalUnit: unit || null, sourceDocument: source, sourcePage: page, extractionMethod: "pdf_text_table" }));
      out.records[out.records.length - 1].historical = true;
    };
    const dxSeen = new Set();
    const addDx = (code, excerpt, extra = {}) => { if (dxSeen.has(code)) return; dxSeen.add(code); out.diagnoses.push({ code, label: DX_LABEL[code], source, date, excerpt: excerpt.trim().slice(0, 60), sourcePage: page, extractionMethod: "pdf_text", confirmationStatus: "unconfirmed", ...extra }); };
    let table = null; // {dates:[...]}：歷年比較表標題列的日期欄
    let carry = null; // 跨行延續（用藥、病史被換行切斷）
    for (let li = 0; li < lines.length; li++) {
      const line = lines[li];
      const pm = line.trim().match(PAGE_MARK); if (pm) { page = +pm[1]; table = null; carry = null; continue; }
      if (!line.trim()) continue;
      // 1) 歷年比較表：同一列出現 ≥2 個完整日期 → 表頭
      const ds = [...line.matchAll(/(\d{2,4})\s*[\/\-.年]\s*(\d{1,2})\s*[\/\-.月]\s*(\d{1,2})日?/g)].map((m) => normDate(m[0]));
      if (ds.length >= 2) { const ci = ds.indexOf(date); table = { dates: ds, cur: ci >= 0 ? ci : ds.length - 1 }; continue; }
      const ys = ds.length ? [] : [...line.matchAll(/(?<![\d\/.\-])((?:19|20)\d{2})(?:\s*年)?(?![\d\/.\-])/g)].map((m) => m[1]);
      if (ys.length >= 2 && !/[:：]/.test(line) && line.replace(/(?:19|20)\d{2}/g, "").replace(/[^\d]/g, "").length === 0) {
        const dy = date ? date.slice(0, 4) : null, ci = dy ? ys.indexOf(dy) : ys.length - 1;
        table = { dates: ys.map((y, i) => (i === ci && date ? date : `${y}-01-01`)), cur: ci >= 0 ? ci : ys.length - 1, yearOnly: true }; continue;
      }
      if (table) {
        const label = line.replace(/[（(][^)）]*[)）]/g, " ");
        const unitM = line.match(/[（(]\s*([^)）]+?)\s*[)）]/);
        let rowKey = null;
        if (/(血壓|Blood Pressure|\bBP\b)/i.test(label) && /\d{2,3}\s*\/\s*\d{2,3}/.test(label)) rowKey = "bp";
        else for (const [k, f] of Object.entries(FIELDS)) { if (f.qualitative) continue; if (f.aliases.some((a) => new RegExp(`^\\s*${aliasRe(a)}`, "i").test(label))) { rowKey = k; break; } }
        if (rowKey === "bp") {
          const pairs = [...label.matchAll(/(\d{2,3})\s*\/\s*(\d{2,3})/g)];
          if (pairs.length >= 2) { pairs.slice(0, table.dates.length).forEach((p, i) => { pushHist("systolicBP", p[1], "mmHg", table.dates[i], line, i === table.cur); pushHist("diastolicBP", p[2], "mmHg", table.dates[i], line, i === table.cur); }); continue; }
        } else if (rowKey) {
          const rest = label.replace(new RegExp(`^\\s*(${FIELDS[rowKey].aliases.map(aliasRe).join("|")})`, "i"), " ");
          const nums = [...rest.matchAll(/(?<![\d.\/])(\d+(?:\.\d+)?)(?![\d.\/])/g)].map((m) => m[1]);
          if (nums.length >= 2) {
            const uTxt = unitM ? unitM[1].trim() : ((rest.match(/(mg\/dL|mg\/g|mg\/mmol|mmol\/mol|mmol\/L|[µμu]mol\/L|U\/L|mmHg|%|mL\/min\S*|kg\/m²|cm|kg)/i) || [])[1] || "");
            const unit = uTxt && /^(mg\/dL|mg\/g|mg\/mmol|mmol\/mol|mmol\/L|[µμu]mol\/L|U\/L|%|mmHg|cm|kg|kg\/m²|kg\/m2|mL\/min.*)$/i.test(uTxt) ? uTxt : "";
            const u2 = unit && !/^(kg\/m|mL\/min)/i.test(unit) ? unit : (unit ? FIELDS[rowKey].unit : "");
            nums.slice(-table.dates.length).forEach((v, i) => pushHist(rowKey, v, u2, table.dates[i], line, i === table.cur));
            continue;
          }
        }
        // 不是表格列（沒有多個數值）→ 表格結束
        if (!/\d/.test(line) || /[：:]/.test(line)) table = null;
      }
      // 2) 尿蛋白定性
      const up = line.match(UP_RE);
      if (up) { const g = proteinGrade(up[1]); if (g != null) { push("urineProtein", g, "級", line); const rec = out.records.find((r) => r.key === "urineProtein"); if (rec) rec.originalValue = up[1]; continue; } }
      // 3) 血壓
      const bp = line.match(/(血壓|Blood Pressure|\bBP\b)[^\d\n]{0,15}(\d{2,3})\s*\/\s*(\d{2,3})/i);
      if (bp) { push("systolicBP", bp[2], "mmHg", line); push("diastolicBP", bp[3], "mmHg", line); continue; }
      // 4) 病史（不需冒號；排除家族、否定、懷疑）
      const dxm = line.match(/^\s*(?:[-•・*]\s*)?(既往病史|過去病史|個人病史|慢性病史|慢性疾病|慢性病|既有疾病|疾病史|病史|臨床診斷|診斷|Past\s*(?:medical\s*)?history|Medical\s*history|PMH|Chronic\s*(?:conditions?|diseases?)|Diagnos[ie]s)\s*[:：]?\s*(.+)$/i);
      if (dxm && !/家族/.test(line.slice(0, dxm.index + dxm[1].length))) {
        let body = dxm[2]; if (li + 1 < lines.length && /[、，,；;]$/.test(body.trim())) body += lines[li + 1];
        for (const seg of body.split(/[、，,；;]|(?:及|和|與|合併)/)) {
          if (!seg.trim() || KIN.test(seg)) continue;
          if (DX_NEG.test(seg)) { const cs = dxFromText(seg); if (cs.length) out.warnings.push(`病史「${seg.trim()}」含否定或懷疑用語，未列為確定病史`); continue; }
          for (const code of dxFromText(seg)) { const yrs = seg.match(/(\d+)\s*年/); addDx(code, seg, yrs ? { durationYears: +yrs[1] } : {}); }
        }
        continue;
      }
      // 5) 家族史（不需冒號）
      const fm = line.match(/^\s*(?:[-•・*]\s*)?家族(?:病)?史\s*[:：]?\s*(.+)$/);
      if (fm) {
        for (const seg of fm[1].split(/[、，,；;]/)) {
          if (/^(無|否認|不詳|不清楚)/.test(seg.trim())) continue;
          const rel = (seg.match(KIN) || [])[1] || null;
          for (const code of dxFromText(seg)) { if (!out.familyHistory.includes(code)) out.familyHistory.push(code); out.familyHistoryDetail.push({ code, label: DX_LABEL[code], relation: rel, originalText: seg.trim().slice(0, 60), sourcePage: page }); }
        }
        continue;
      }
      // 6) 用藥（不需冒號；只收有藥名或劑量的項目）
      const mm = line.match(/^\s*(?:[-•・*]\s*)?(目前用藥|服用藥物|長期用藥|用藥紀錄|用藥|Medications?)\s*[:：]?\s*(.+)$/i);
      if (mm || carry === "meds") {
        let body = mm ? mm[2] : line;
        if (!mm && !/^[^\s]{1,3}[)）]|[A-Za-z]{4,}|\d+\s*(mg|mcg|µg|IU)/i.test(body)) { carry = null; }
        else {
          if (li + 1 < lines.length && /^[^\s：:]{1,4}[)）]\s*$/.test(lines[li + 1].trim())) { body += lines[li + 1].trim(); li++; }
          for (const seg of body.split(/[；;]/)) {
            const s = seg.trim(); if (!s) continue;
            if (/[A-Za-z]{4,}|\d+\s*(mg|mcg|µg|IU|單位|顆|錠)/i.test(s) && !/^(無|否)/.test(s)) out.meds.push({ name: (s.match(/[A-Za-z][A-Za-z\-]{3,}/) || [s.split(/\s/)[0]])[0], detail: s.replace(/[（(][^)）]*(虛構|示範)[^)）]*[)）]?/g, "").trim().slice(0, 60), originalText: s.slice(0, 80), sourcePage: page, extractionMethod: "pdf_text" });
          }
          carry = /[；;]\s*$|[（(][^)）]*$/.test(body) ? "meds" : null;
          continue;
        }
      }
      // 7) 影像與生理檢查
      const im = line.trim().match(IMAGING);
      if (im) {
        const body = line.trim().slice(im[0].length).replace(/^[\sA-Za-z]{0,14}(?=[\u4e00-\u9fff])/, "").trim();
        const segs = body.split(/[；;，,]/).map((s) => s.trim()).filter(Boolean);
        const bad = segs.filter((s) => FINDING_BAD.test(s) && !FINDING_NEG.test(s.slice(0, Math.max(0, s.search(FINDING_BAD)))));
        out.findings.push({ exam: im[0].replace(/\s+/g, ""), text: body.slice(0, 80), abnormal: bad.length > 0, abnormalText: bad.join("；").slice(0, 40), sourcePage: page, extractionMethod: "pdf_text" });
        continue;
      }
      // 8) ICOPE 長者功能評估（表格列：領域在行首、結果在行末；或「認知功能：需追蹤」）
      let icopeHit = false;
      for (const [k, lab] of Object.entries(ICOPE_LAB)) {
        if (!new RegExp(`^\\s*${lab}`).test(line)) continue;
        const colon = line.match(new RegExp(`^\\s*${lab}(?:功能|能力)?[^\\n]{0,6}[:：]\\s*(${ICOPE_TERM.source})`));
        const terms = [...line.matchAll(ICOPE_TERM)], last = terms[terms.length - 1];
        const res = colon ? colon[1] : last && line.slice(last.index + last[0].length).trim() === "" ? last[0] : null;
        if (!res) continue;
        out.icope[k] = /(無明顯警訊|未見異常|無異常|正常|通過)/.test(res) && !/未通過/.test(res) ? "normal" : "concern";
        out.icopeDetail[k] = { result: out.icope[k], resultText: res, originalText: line.trim().slice(0, 80), sourcePage: page, extractionMethod: "pdf_text" };
        icopeHit = true; break;
      }
      if (icopeHit) continue;
      // 9) ADL／IADL、跌倒史
      const fn = line.match(/^\s*(基本日常生活[^：:]*|ADL|工具性日常生活[^：:]*|IADL)\s*[:：]\s*(.+)$/i);
      if (fn) { const dom = /工具|IADL/i.test(fn[1]) ? "IADL" : "ADL"; out.functionalNotes.push({ domain: dom, text: fn[2].trim().slice(0, 80), concern: /(遺漏|協助|無法|困難|依賴)/.test(fn[2]) && !/(不需|無需|不用)(他人|家人)?協助/.test(fn[2]), sourcePage: page }); continue; }
      const fall = line.match(/^\s*跌倒(?:史|紀錄)?\s*[:：]?\s*(.+)$/);
      if (fall) { const s = fall[1]; out.falls = { hasFall: /(曾跌倒|跌倒\s*[一二兩三四五\d]+\s*次|跌倒過)/.test(s) && !/(無跌倒|未曾跌倒|沒有跌倒|未跌倒)/.test(s), text: s.trim().slice(0, 60), sourcePage: page }; continue; }
      // 10) 追蹤建議（「2–4 週內 …」「約 3 個月 …」「建議：…」）
      const adv = line.match(/^\s*((?:約\s*)?\d+\s*(?:[–\-~～]\s*\d+\s*)?(?:週|周|個月|月|年)內?|醫師建議|建議事項|追蹤建議|建議)\s*[:：]?\s*(.{6,})$/);
      if (adv && !/參考值|參考範圍|^\s*建議(時程|內容|項目)/.test(line)) { out.doctorAdvice.push({ timeframe: /建議/.test(adv[1]) ? null : adv[1].replace(/\s+/g, ""), text: adv[2].trim().slice(0, 100), sourcePage: page }); continue; }
      // 11) 數值欄位：一行可能有多個項目，逐一欄位找
      const { text: clean, ranges } = stripRanges(line);
      const uacrLine = /(尿白蛋白|白蛋白\s*\/\s*肌酸酐|UACR|(?<![A-Za-z])ACR(?![A-Za-z]))/i.test(line);
      for (const [k, f] of Object.entries(FIELDS)) {
        if (seen.has(k) || f.qualitative) continue;
        if (uacrLine && k !== "uacr") continue; // 「尿白蛋白/肌酸酐比」不是肌酸酐
        for (const a of f.aliases) {
          const m = clean.match(new RegExp(`${aliasRe(a)}[^\\d\\n]{0,20}?(?<![A-Za-z\\/])(\\d+(?:\\.\\d+)?)(?![\\d.]*\\s*m[²2])\\s*(mg\\/dL|mg\\/g(?![A-Za-z])|mg\\/mmol|mmol\\/mol|mmol\\/L|[µμu]mol\\/L|U\\/L|%|mmHg|mL\\/min[^\\s]*|cm|kg\\/m²|kg\\/m2|kg)?`, "i"));
          if (m) {
            // 避免把 HbA1c 的 "1" 或日期當數值：數值前一段不能緊接英數字
            push(k, m[1], m[2] && !/^(kg\/m|mL\/min)/i.test(m[2]) ? m[2] : (m[2] ? f.unit : ""), line, ranges[0] || null);
            break;
          }
        }
      }
    }
    const age = t.match(/年齡[:：\s]*(\d{2,3})/) || t.match(/(?:男|女)(?:性)?\s*(\d{2,3})\s*歲/); if (age) out.person.age = +age[1];
    const sex = t.match(/性別[:：\s]*(男|女|M|F)/) || t.match(/[｜|]\s*(男|女)性?\s/); if (sex) out.person.sex = /男|M/.test(sex[1]) ? "M" : "F";
    const smk = t.match(/(吸菸|抽菸)[:：\s]*(有|是|無|否|已戒)/); if (smk) out.lifestyle.smokingStatus = /已戒/.test(smk[2]) ? "former" : /有|是/.test(smk[2]) ? "current" : "never";
    else if (/已戒(菸|煙)|戒菸\s*\d+\s*年/.test(t)) out.lifestyle.smokingStatus = "former";
    else if (/(不吸菸|無吸菸|從不吸菸|未吸菸|不抽菸)/.test(t)) out.lifestyle.smokingStatus = "never";
    const ex = t.match(/(運動)[:：\s]*(規律|偶爾|很少|無)/); if (ex) out.lifestyle.exerciseStatus = /規律/.test(ex[2]) ? "regular" : /偶爾/.test(ex[2]) ? "occasional" : "rare";
    else { const wk = t.match(/每週(?:運動|散步|健走|快走|游泳|騎車|慢跑)?\D{0,4}(\d+)\s*次/); if (wk) out.lifestyle.exerciseStatus = +wk[1] >= 3 ? "regular" : "occasional"; }
    for (const [k, lab] of Object.entries(ICOPE)) {
      if (out.icope[k]) continue;
      const m = t.match(new RegExp(`${lab}(功能)?[^\\n]{0,6}[:：]\\s*(正常|異常|下降|疑似|需追蹤|需評估|需複評)`));
      if (m) out.icope[k] = /正常/.test(m[2]) ? "normal" : "concern";
    }
    // 舊格式相容：「病史：…」「家族史：…」在同一行的其他位置
    if (!out.diagnoses.length) {
      const dxLine = (t.match(/(病史|既往病史|診斷|Diagnosis)[:：]([^\n]+)/) || [])[2] || "";
      for (const seg of dxLine.split(/[、，,；;]/)) if (!KIN.test(seg) && !DX_NEG.test(seg)) for (const code of dxFromText(seg)) addDx(code, dxLine);
    }
    if (!out.familyHistory.length) { const fam = (t.match(/家族(病)?史[:：]([^\n]+)/) || [])[2]; if (fam) out.familyHistory = dxFromText(fam); }
    if (!date) out.warnings.push("找不到檢查日期，請補上（趨勢判讀需要日期）");
    if (!out.records.length && !out.diagnoses.length) out.error = "沒有辨識到任何健檢項目，請確認文件內容或改用手動輸入";
    return out;
  }

  // 模擬健康存摺 JSON（WB-MHB-DEMO-1）。另支援一般陣列 [{item/name/檢驗項目, value/結果, unit, date}] 的寬鬆匯入。
  function parseNhiJson(obj, source = "健康存摺（模擬匯入）") {
    const out = { source, records: [], diagnoses: [], icope: {}, person: {}, lifestyle: {}, warnings: [], meds: [], admissions: [], screenings: [] };
    if (!obj || typeof obj !== "object") { out.error = "不是有效的 JSON"; return out; }
    if (obj.format && !/^WB-MHB-DEMO/.test(obj.format)) out.warnings.push(`格式 ${obj.format} 未驗證，以寬鬆模式匯入`);
    if (obj.person) { if (obj.person.age) out.person.age = +obj.person.age; if (obj.person.sex) out.person.sex = obj.person.sex; }
    const labs = obj.labs || obj.檢驗 || (Array.isArray(obj) ? obj : []);
    for (const x of labs) {
      const name = x.item || x.name || x.檢驗項目, raw = x.value != null ? x.value : x.結果, date = normDate(x.date || x.日期);
      const key = fieldForName(name);
      if (key === "bp") { const m = String(raw).match(/(\d{2,3})\s*\/\s*(\d{2,3})/); if (m) { for (const [k, v] of [["systolicBP", m[1]], ["diastolicBP", m[2]]]) out.records.push({ key: k, value: +v, unit: "mmHg", raw: String(raw), date, source, excerpt: `${name} ${raw}`, status: "parsed" }); } continue; }
      if (!key) { out.warnings.push(`未對應的檢驗項目：${name}`); continue; }
      if (key === "urineProtein") { const hit = PROTEIN.find(([re]) => re.test(String(raw))); out.records.push({ key, value: hit ? hit[1] : null, unit: "級", raw: String(raw), date, source, excerpt: `${name} ${raw}`, status: hit ? "parsed" : "needs_confirm" }); continue; }
      const n = normalize(key, raw, x.unit || x.單位);
      out.records.push(v6rec({ key, value: n.value, unit: n.unit, raw: `${raw} ${x.unit || ""}`.trim(), date, source: x.hospital ? `${source}・${x.hospital}` : source, excerpt: `${name} ${raw} ${x.unit || ""}`, status: n.status }, { originalValue: String(raw), originalUnit: x.unit || x.單位 || null, extractionMethod: "health_bank" }));
    }
    for (const v of obj.visits || []) {
      const hit = ICD.find(([re]) => re.test(v.icd10 || ""));
      if (hit) out.diagnoses.push({ code: hit[1], label: hit[2], icd10: v.icd10, source, date: normDate(v.date), excerpt: `${v.date} ${v.icd10} ${v.name || ""}` });
    }
    out.meds = (obj.medications || []).map((m) => ({ ...m, date: normDate(m.date) }));
    out.admissions = (obj.admissions || []).map((a) => ({ ...a, date: normDate(a.date) }));
    out.screenings = obj.cancerScreening || [];
    if (obj.icope) for (const k of Object.keys(ICOPE)) if (obj.icope[k]) out.icope[k] = obj.icope[k];
    if (!out.records.length && !out.diagnoses.length) out.error = "健康存摺資料中沒有可用的檢驗或就醫紀錄";
    return out;
  }
  // 模擬 XML：<MHB format="WB-MHB-DEMO-1"><person age="65" sex="M"/><lab item="" value="" unit="" date=""/><visit .../></MHB>
  function parseNhiXml(xml, source = "健康存摺 XML（模擬匯入）") {
    if (!/<\w+/.test(xml || "")) return { source, records: [], diagnoses: [], icope: {}, person: {}, lifestyle: {}, warnings: [], error: "不是有效的 XML" };
    const attrs = (s) => Object.fromEntries([...s.matchAll(/([\w一-鿿]+)\s*=\s*"([^"]*)"/g)].map((m) => [m[1], m[2]]));
    const obj = { format: (xml.match(/format="([^"]+)"/) || [])[1] || "XML", labs: [], visits: [], medications: [], admissions: [], icope: {} };
    for (const m of xml.matchAll(/<(person|lab|visit|medication|admission|icope)\b([^>]*?)\/?>/g)) {
      const a = attrs(m[2]);
      if (m[1] === "person") obj.person = a; else if (m[1] === "lab") obj.labs.push(a); else if (m[1] === "visit") obj.visits.push(a);
      else if (m[1] === "medication") obj.medications.push(a); else if (m[1] === "admission") obj.admissions.push(a); else if (m[1] === "icope") Object.assign(obj.icope, a);
    }
    return parseNhiJson(obj, source);
  }
  function parseHealthDocuments(docs) {
    // docs: [{name, kind:'text'|'json'|'xml', content}]
    const results = docs.map((d) => {
      try {
        if (d.kind === "json") return { name: d.name, ...parseNhiJson(typeof d.content === "string" ? JSON.parse(d.content) : d.content, `健康存摺 JSON（模擬）：${d.name}`) };
        if (d.kind === "xml") return { name: d.name, ...parseNhiXml(d.content, `健康存摺 XML（模擬）：${d.name}`) };
        const r = { name: d.name, ...parseHealthText(d.content, `健檢報告：${d.name}`) };
        return d.semantic ? applySemantic(r, d.semantic, d.content) : r;
      } catch (e) { return { name: d.name, records: [], diagnoses: [], icope: {}, person: {}, lifestyle: {}, warnings: [], error: `解析失敗：${e.message}` }; }
    });
    return { documents: results, parsedCount: results.filter((r) => !r.error).length, failed: results.filter((r) => r.error).map((r) => ({ name: r.name, error: r.error })) };
  }

  /* =====================================================================
   * 3. buildHealthProfile：合併多份來源、保留歷史、找出矛盾與待確認
   * ===================================================================== */
  function ckdEpi2021(cr, age, sex) {
    const k = sex === "F" ? 0.7 : 0.9, a = sex === "F" ? -0.241 : -0.302;
    return Math.round(142 * Math.pow(Math.min(cr / k, 1), a) * Math.pow(Math.max(cr / k, 1), -1.2) * Math.pow(0.9938, age) * (sex === "F" ? 1.012 : 1));
  }
  function buildHealthProfile(input) {
    // input: {person:{age,sex}, parsed:[parseHealthDocuments().documents], manual:[{key,value,unit,date}], icope:{}, diagnoses:[code], lifestyle:{}, familyHistory:[]}
    const docs = input.parsed || [];
    const records = [];
    // 自動填表：表單欄位若來自某份文件（fromDoc），以表單上的值（可能已被使用者修正／確認）取代該文件的同一欄位，避免重複
    const owned = new Set((input.manual || []).filter((m) => m.fromDoc).map((m) => m.fromDoc + "|" + m.key));
    const pending = [];
    for (const d of docs) for (const r of d.records || []) {
      if (owned.has(d.name + "|" + r.key)) continue;
      if (r.status === "unit_unconfirmed" || r.status === "illegible" || r.value == null) { pending.push(r); continue; } // 單位不明／看不清楚：不進入分析
      records.push(r);
    }
    for (const m of input.manual || []) if (m.value !== "" && m.value != null && !isNaN(+m.value)) {
      const st = m.status || "confirmed", src = m.source || "手動輸入";
      records.push(v6rec({ key: m.key, value: +m.value, unit: FIELDS[m.key] ? FIELDS[m.key].unit : "", raw: String(m.originalValue != null ? m.originalValue : m.value), date: m.date || null, source: src, excerpt: m.originalText || (m.fromDoc ? "自動填入表單" : "理專／客戶手動輸入"), status: "manual" },
        { confirmationStatus: st, requiresReview: !["confirmed", "corrected"].includes(st), sourcePage: m.page || null, referenceRange: m.referenceRange || null, originalText: m.originalText || "", extractionMethod: m.method || (m.fromDoc ? "autofill" : "manual") }));
    }
    const person = { age: input.person && input.person.age, sex: input.person && input.person.sex };
    for (const d of docs) { if (!person.age && d.person && d.person.age) person.age = d.person.age; if (!person.sex && d.person && d.person.sex) person.sex = d.person.sex; }
    const fields = {}, confirmations = [];
    for (const key of Object.keys(FIELDS)) {
      const rs = records.filter((r) => r.key === key && r.value != null);
      if (!rs.length) { fields[key] = null; continue; }
      // 手動輸入優先（代表已確認）；其餘依日期取最新
      const sorted = [...rs].sort((a, b) => (a.date || "").localeCompare(b.date || ""));
      const manual = rs.filter((r) => r.status === "manual").pop();
      const cur = manual || sorted[sorted.length - 1];
      const sameDate = rs.filter((r) => r !== cur && r.date && r.date === cur.date && Math.abs(r.value - cur.value) / Math.max(1, cur.value) > 0.05);
      const hist = []; for (const r of sorted) if (!hist.some((h) => h.value === r.value && h.date === r.date)) hist.push({ value: r.value, date: r.date, source: r.source });
      const f = { ...cur, label: FIELDS[key].label, history: hist };
      if (sameDate.length) { f.status = "conflict"; confirmations.push(`${FIELDS[key].label}：同日 (${cur.date}) 有不同數值 ${[cur.value, ...sameDate.map((x) => x.value)].join(" / ")}，請確認`); }
      if (["out_of_range", "needs_confirm"].includes(cur.status)) confirmations.push(`${FIELDS[key].label}：${cur.status === "out_of_range" ? "數值超出合理範圍" : "需人工確認"}（${cur.raw}）`);
      if (cur.status === "manual" && cur.requiresReview) confirmations.push(`${FIELDS[key].label}：由文件自動擷取（${cur.source}），尚未經使用者確認`);
      const byDate = new Map(); for (const r of sorted.filter((x) => x.date)) if (!byDate.has(r.date) || r.status === "manual") byDate.set(r.date, r);
      const dated = [...byDate.values()];
      if (dated.length >= 2) { const a = dated[dated.length - 2], b = dated[dated.length - 1]; f.trend = { from: a.value, to: b.value, fromDate: a.date, toDate: b.date, delta: +(b.value - a.value).toFixed(2) }; }
      fields[key] = f;
    }
    if (!fields.bmi && fields.height && fields.weight) {
      const h = fields.height.value / 100;
      fields.bmi = { key: "bmi", label: "BMI", value: +(fields.weight.value / h / h).toFixed(1), unit: "kg/m²", source: "由身高體重計算", date: fields.weight.date, status: "derived", history: [] };
    }
    if (!fields.egfr && fields.creatinine && person.age && person.sex) {
      fields.egfr = { key: "egfr", label: "腎絲球過濾率", value: ckdEpi2021(fields.creatinine.value, person.age, person.sex), unit: "mL/min/1.73m²", source: "由肌酸酐以 CKD-EPI 2021 推算", date: fields.creatinine.date, status: "derived", history: [] };
    }
    const dx = new Map();
    for (const d of docs) for (const x of d.diagnoses || []) if (!dx.has(x.code)) dx.set(x.code, x);
    for (const code of input.diagnoses || []) if (!dx.has(code)) dx.set(code, { code, label: DX_LABEL[code] || code, source: "手動輸入" });
    const icope = {};
    for (const k of Object.keys(ICOPE)) {
      const fromDoc = docs.map((d) => d.icope && d.icope[k]).filter(Boolean).pop();
      icope[k] = (input.icope && input.icope[k] && input.icope[k] !== "unknown") ? input.icope[k] : (fromDoc || "unknown");
    }
    const lifestyle = { smokingStatus: "unknown", exerciseStatus: "unknown" };
    for (const d of docs) Object.assign(lifestyle, d.lifestyle || {});
    for (const [k, v] of Object.entries(input.lifestyle || {})) if (v && v !== "unknown") lifestyle[k] = v;
    const familyHistory = [...new Set([...(input.familyHistory || []), ...docs.flatMap((d) => d.familyHistory || [])])];
    const findings = docs.flatMap((d) => (d.findings || []).map((f) => ({ ...f, source: d.source || d.name })));
    const functionalNotes = docs.flatMap((d) => (d.functionalNotes || []).map((f) => ({ ...f, source: d.source || d.name })));
    const falls = docs.map((d) => d.falls).filter(Boolean).pop() || (input.falls || null);
    const doctorAdvice = docs.flatMap((d) => (d.doctorAdvice || []).map((a) => (typeof a === "string" ? { text: a } : a)));
    const familyHistoryDetail = docs.flatMap((d) => d.familyHistoryDetail || []);
    const icopeDetail = Object.assign({}, ...docs.map((d) => d.icopeDetail || {}));
    const meds = docs.flatMap((d) => d.meds || []), admissions = docs.flatMap((d) => d.admissions || []), screenings = docs.flatMap((d) => d.screenings || []);
    const known = Object.values(fields).filter(Boolean).length;
    if (!person.age) confirmations.push("缺少年齡：無法推估情境時間與規劃年限");
    if (!person.sex) confirmations.push("缺少性別：HDL、腰圍門檻與 eGFR 推算需要");
    const mctx = input.metabolic || {}, mv = (k) => (fields[k] && fields[k].value != null ? fields[k].value : null);
    // 國健署代謝症候群五項：缺值＝資料不足（不是正常）；空腹與用藥來自表單（unknown 時三酸甘油酯不判定）
    const metabolic = HR ? HR.evalMetabolicSyndrome({ sex: person.sex, waist: mv("waistCircumference"), sbp: mv("systolicBP"), dbp: mv("diastolicBP"), fpg: mv("fastingGlucose"), tg: mv("triglycerides"), hdl: mv("hdl"), fasting: mctx.fasting || "unknown", meds: mctx.meds || {} }) : null;
    return { person, fields, metabolic, metabolicContext: mctx, medicalHistory: [...dx.values()], icope, icopeDetail, lifestyle, familyHistory, familyHistoryDetail, medications: meds, findings, functionalNotes, falls, doctorAdvice, hospitalizationHistory: admissions, cancerScreening: screenings,
      sources: docs.map((d) => ({ name: d.name, source: d.source, records: (d.records || []).length, diagnoses: (d.diagnoses || []).length, warnings: d.warnings || [], error: d.error || null })),
      confirmations: [...confirmations, ...pending.map((r) => `${(FIELDS[r.key] || {}).label || r.key}：${r.status === "unit_unconfirmed" ? "單位不明" : "無法辨識"}（${r.raw || "—"}，${r.source}），未納入分析`)],
      pendingRecords: pending, knownFieldCount: known, warnings: docs.flatMap((d) => d.warnings || []) };
  }

  /* =====================================================================
   * 4. Health Risk Engine — 8 個規劃風險領域（planningPriority：none/low/medium/high）
   *    門檻中只有 BMI 24／27、腰圍男 90／女 80 與代謝症候群五項（見 health_rules.js）已核對國健署官方頁面；其餘（血壓 140／90、LDL、eGFR、肝指數等）是待查證的規劃參考線，
   *    只用來排規劃優先度，不是政府標準或診斷標準，也不是國健署官方風險模型的實作。
   * ===================================================================== */
  const PRI = { none: 0, low: 1, medium: 2, high: 3 };
  const PRI_LABEL = { none: "無", low: "低", medium: "中", high: "高" };
  const maxP = (...ps) => ps.reduce((a, b) => (PRI[b] > PRI[a] ? b : a), "none");
  function assessHealthRisks(hp) {
    const v = (k) => (hp.fields[k] ? hp.fields[k].value : null);
    const ev = (k) => (hp.fields[k] ? { item: FIELDS[k].label, value: hp.fields[k].value, unit: hp.fields[k].unit, date: hp.fields[k].date, source: hp.fields[k].source } : null);
    const has = (c) => hp.medicalHistory.some((d) => d.code === c);
    const dxEv = (c) => { const d = hp.medicalHistory.find((x) => x.code === c); return d ? { item: "病史", value: d.label, source: d.source, date: d.date } : null; };
    const age = hp.person.age, sex = hp.person.sex;
    const risks = [];
    const add = (riskId, riskCategory, planningPriority, evidence, riskFactors, explanation, missingInformation = [], limitations = "規劃優先度依健檢數值門檻判斷，不是疾病發生機率，也不是醫療診斷；請由醫師解讀。門檻中只有 BMI、腰圍與代謝症候群五項已核對國健署官方頁面，其餘是待查證的規劃參考線，不是政府標準或診斷標準。") =>
      risks.push({ riskId, riskCategory, planningPriority, evidence: evidence.filter(Boolean), riskFactors, explanation, missingInformation, source: [...new Set(evidence.filter(Boolean).map((e) => e.source))], limitations });

    // 血壓
    { const s = v("systolicBP"), d = v("diastolicBP"); let p = "none"; const f = [];
      if (has("hypertension")) { p = "high"; f.push("已有高血壓病史"); }
      if (s != null || d != null) {
        if (s >= 160 || d >= 100) { p = maxP(p, "high"); f.push(`血壓 ${s}/${d} 明顯偏高`); }
        else if (s >= 140 || d >= 90) { p = maxP(p, "medium"); f.push(`血壓 ${s}/${d} 偏高`); }
        else if (s >= 130 || d >= 80) { p = maxP(p, "low"); f.push(`血壓 ${s}/${d} 略高`); }
      }
      add("R-BP", "血壓相關風險因子", p, [ev("systolicBP"), ev("diastolicBP"), dxEv("hypertension")], f,
        p === "none" ? "血壓在一般範圍" : "血壓偏高會增加長期門診、用藥與心血管事件的財務準備需求", s == null && !has("hypertension") ? ["血壓"] : []); }
    // 糖尿病與代謝
    { const g = v("fastingGlucose"), a = v("hba1c"), bmi = v("bmi"), w = v("waistCircumference"); let p = "none"; const f = []; const miss = [];
      if (has("diabetes")) { p = "high"; f.push("已有糖尿病病史"); }
      if (g >= 126 || a >= 6.5) { p = maxP(p, "high"); f.push(`血糖數值偏高（${g != null ? "空腹 " + g : ""}${a != null ? " HbA1c " + a + "%" : ""}；超過待查證的規劃參考線，需醫師判讀，不是糖尿病診斷）`); }
      else if (g >= 100 || a >= 5.7) { p = maxP(p, "medium"); f.push(`血糖偏高（${g != null ? "空腹 " + g : ""}${a != null ? " HbA1c " + a + "%" : ""}）`); }
      if (bmi >= 35) { p = maxP(p, "high"); f.push(`BMI ${bmi} 重度肥胖`); } else if (bmi >= 27) { p = maxP(p, "medium"); f.push(`BMI ${bmi} 肥胖`); } else if (bmi >= 24) { p = maxP(p, "low"); f.push(`BMI ${bmi} 過重`); }
      if (w != null && sex && w >= (sex === "F" ? 80 : 90)) { p = maxP(p, "low"); f.push(`腰圍 ${w} cm 超過門檻`); }
      if (g == null && a == null) miss.push("空腹血糖或 HbA1c"); if (g >= 100 && a == null) miss.push("HbA1c（確認血糖控制）");
      // 國健署代謝症候群判定（已核對官方頁面）：符合時規劃優先度至少「中」；資料不足時列出缺哪一項，缺值不當成正常
      const ms = hp.metabolic;
      if (ms && ms.conclusion.code === "meets") { p = maxP(p, "medium"); f.push(`符合國健署代謝症候群判定（五項中 ${ms.metCount} 項，標準為 3 項以上；這是風險判定，不是疾病診斷）`); }
      else if (ms && ms.conclusion.code === "insufficient") for (const c of ms.components) if (c.status === "insufficient") miss.push(`代謝症候群「${c.label}」：${c.reason}`);
      add("R-META", "糖尿病及代謝風險因子", p, [ev("fastingGlucose"), ev("hba1c"), ev("bmi"), ev("waistCircumference"), dxEv("diabetes"), ms ? { item: "代謝症候群五項（國健署）", value: ms.conclusion.text, source: "國健署代謝症候群判定標準" } : null], f,
        p === "none" ? "血糖與體位在一般範圍" : "代謝異常可能帶來長期門診、藥物與併發症的支出", miss); }
    // 心血管（綜合因子計數）
    { const ldl = v("ldl"), hdl = v("hdl"), tg = v("triglycerides"); const f = [];
      const bp = risks.find((r) => r.riskId === "R-BP"), meta = risks.find((r) => r.riskId === "R-META");
      if (PRI[bp.planningPriority] >= 2) f.push("血壓偏高");
      if ((v("fastingGlucose") >= 100) || (v("hba1c") >= 5.7) || has("diabetes")) f.push("血糖偏高");
      if (ldl >= 160 || has("hyperlipidemia")) f.push(`LDL ${ldl ?? ""} 偏高`.trim()); else if (ldl >= 130) f.push(`LDL ${ldl} 略高`);
      if (hdl != null && sex && hdl < (sex === "F" ? 50 : 40)) f.push(`HDL ${hdl} 偏低`);
      if (tg >= 200) f.push(`三酸甘油酯 ${tg} 偏高`);
      if (hp.lifestyle.smokingStatus === "current") f.push("目前吸菸");
      if (v("bmi") >= 27) f.push("肥胖");
      if (age >= 65) f.push("年齡 65 歲以上");
      if (hp.familyHistory.some((x) => ["chd", "stroke"].includes(x))) f.push("心血管家族史");
      let p = f.length >= 4 ? "high" : f.length >= 2 ? "medium" : f.length === 1 ? "low" : "none";
      if (has("chd") || has("stroke")) { p = "high"; f.unshift(has("stroke") ? "已有腦血管疾病病史" : "已有冠心病病史"); }
      void meta;
      add("R-CV", "心血管健康", p, [ev("ldl"), ev("hdl"), ev("triglycerides"), ev("totalCholesterol"), dxEv("chd"), dxEv("stroke")], f,
        "心血管風險因子愈多，突發重大疾病（如心肌梗塞、中風）與後續復健的財務壓力情境愈需要納入",
        ldl == null ? ["LDL 膽固醇"] : [], "依風險因子數量決定規劃優先度；國健署已有國人慢性病風險評估模型，本系統未取得其公式，未實作該模型，也不輸出發生機率。"); }
    // 腎功能
    { const e = v("egfr"), up = v("urineProtein"); let p = "none"; const f = [];
      if (has("ckd")) { p = "high"; f.push("已有慢性腎臟病病史"); }
      if (e != null) { if (e < 45) { p = maxP(p, "high"); f.push(`eGFR ${e} 明顯下降`); } else if (e < 60) { p = maxP(p, "medium"); f.push(`eGFR ${e} 低於 60`); } else if (e < 90 && up >= 1) { p = maxP(p, "medium"); f.push(`eGFR ${e} 合併尿蛋白`); } else if (e < 90) { p = maxP(p, "low"); f.push(`eGFR ${e}，需結合其他資料追蹤`); } }
      if (up >= 1 && e == null) { p = maxP(p, "low"); f.push("尿蛋白陽性"); }
      const ua = v("uacr");
      if (ua != null && ua >= 30) { p = maxP(p, ua >= 300 || (e != null && e < 60) ? "high" : "medium"); f.push(`UACR ${ua} mg/g（≥30，白蛋白尿）${e != null && e < 60 ? "合併 eGFR 低於 60" : ""}`); }
      add("R-KID", "腎功能相關風險因子", p, [ev("egfr"), ev("creatinine"), ev("urineProtein"), ev("uacr"), dxEv("ckd")], f,
        p === "none" ? "腎功能在一般範圍" : "腎功能下降會增加長期追蹤與治療支出", e == null ? ["肌酸酐或 eGFR"] : []); }
    // 肝功能
    { const a1 = v("ast"), a2 = v("alt"); const m = Math.max(a1 || 0, a2 || 0); let p = "none"; const f = [];
      if (m > 120) { p = "high"; f.push(`肝指數 ${m} U/L 明顯偏高`); } else if (m > 40) { p = "medium"; f.push(`肝指數 ${m} U/L 偏高`); }
      for (const x of (hp.findings || []).filter((x) => x.abnormal && /肝/.test(x.abnormalText || ""))) { p = maxP(p, "low"); f.push(`${x.exam}：${x.abnormalText}`); }
      add("R-LIV", "肝功能相關異常訊號", p, [ev("ast"), ev("alt")], f, p === "none" ? "肝指數在一般範圍" : "肝指數異常需後續檢查，列入醫療準備金考量", a1 == null && a2 == null ? ["AST/ALT"] : []); }
    // 長壽與高齡照護
    { const p = age >= 75 ? "high" : age >= 60 ? "medium" : age ? "low" : "none";
      add("R-LONG", "長壽及高齡照護需求", p, [{ item: "年齡", value: age, unit: "歲", source: "客戶資料" }], age ? [`目前 ${age} 歲，規劃到 95 歲以上`] : [],
        "活得愈久，生活費與高齡照護的累積需求愈高，需要檢查資產能否撐到高齡", age ? [] : ["年齡"], "以年齡作為長壽規劃的起點，不代表個人壽命預測。"); }
    // 認知
    { let p = "none"; const f = []; const miss = [];
      if (has("dementia")) { p = "high"; f.push("已有失智症診斷"); }
      if (has("mci")) { p = maxP(p, "high"); f.push("已有輕度認知障礙紀錄"); }
      if (hp.icope.cognition === "concern") { p = maxP(p, "medium"); f.push("ICOPE 認知功能評估有疑慮"); }
      if (hp.icope.cognition === "unknown" && age >= 65) { p = maxP(p, "low"); miss.push("ICOPE 認知功能評估（65 歲以上建議）"); }
      if (has("depression") || hp.icope.mood === "concern") { if (PRI[p] >= 1) f.push("情緒狀態需關注"); }
      if ((hp.familyHistory || []).includes("dementia")) f.push("家族有失智症病史（不代表本人罹病）");
      for (const x of (hp.functionalNotes || []).filter((x) => x.domain === "IADL" && x.concern)) f.push(`IADL：${x.text.slice(0, 30)}`);
      add("R-COG", "認知功能退化訊號", p, [dxEv("dementia"), dxEv("mci"), hp.icope.cognition !== "unknown" ? { item: "ICOPE 認知", value: hp.icope.cognition === "concern" ? "有疑慮" : "正常", source: "長者功能評估" } : null], f,
        p === "none" || p === "low" ? "未見認知退化訊號" : "認知退化會影響未來自行管理財產與簽約的能力，需要失能前安排（信託、意定監護）", miss,
        "不從血糖、血脂等數值推測失智；僅依診斷紀錄與 ICOPE 評估判斷，需專業評估確認。"); }
    // 行動
    { let n = 0; const f = [];
      if (hp.icope.mobility === "concern") { n++; f.push("ICOPE 行動能力有疑慮"); }
      if (has("stroke")) { n++; f.push("中風病史可能影響行動"); }
      if (has("parkinson")) { n++; f.push("帕金森氏症"); }
      if (has("osteoarthritis")) { n++; f.push("退化性關節炎"); }
      if (hp.icope.vision === "concern") { f.push("視力有疑慮（跌倒風險）"); }
      if (hp.icope.nutrition === "concern") { n++; f.push("營養狀態有疑慮"); }
      if (hp.falls && hp.falls.hasFall) { n++; f.push(`跌倒史：${hp.falls.text}`); }
      const p = n >= 2 ? "high" : n === 1 ? "medium" : "none";
      add("R-MOB", "行動能力及日常生活功能退化訊號", p, [hp.icope.mobility !== "unknown" ? { item: "ICOPE 行動", value: hp.icope.mobility === "concern" ? "有疑慮" : "正常", source: "長者功能評估" } : null, dxEv("stroke"), dxEv("parkinson"), dxEv("osteoarthritis")], f,
        p === "none" ? "未見行動功能退化訊號" : "行動功能退化可能需要居家照護、輔具與照顧人力", hp.icope.mobility === "unknown" && age >= 65 ? ["ICOPE 行動能力評估"] : []); }
    if (has("cancer")) add("R-CA", "癌症病史追蹤", "medium", [dxEv("cancer")], ["癌症病史"], "需要追蹤治療與復發相關支出");
    return risks;
  }

  /* =====================================================================
   * 5. HealthcareCostAssumptions（可編輯）— 官方資料與示範假設分開標示
   * ===================================================================== */
  const LTC_URL = "https://1966.gov.tw/LTC/np-6450-207.html";
  const COSTS = [
    { costId: "baseline_medical", name: "一般自付醫療（掛號、部分負擔、自費檢查）", unit: "元/月", lowEstimate: 1500, baseEstimate: 3000, highEstimate: 6000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "chronic_condition", name: "每一項慢性病管理（門診、藥物自付、自費檢驗）", unit: "元/月/項", lowEstimate: 1500, baseEstimate: 2500, highEstimate: 5000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "acute_event", name: "突發重大疾病一次性自付（自費醫材、病房差額、看護）", unit: "元/次", lowEstimate: 200000, baseEstimate: 500000, highEstimate: 1200000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "rehab", name: "復健期自付（復健、交通、短期看護）", unit: "元/月", lowEstimate: 25000, baseEstimate: 40000, highEstimate: 60000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "mild_support", name: "輕度照護支持（據點、居家服務）", unit: "元/月", lowEstimate: 20000, baseEstimate: 30000, highEstimate: 40000, sourceType: "示範假設（care_scenarios：早期失智）", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "home_care", name: "居家照護（中度，日照＋居服）", unit: "元/月", lowEstimate: 40000, baseEstimate: 50000, highEstimate: 65000, sourceType: "示範假設（care_scenarios：中度失智）", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "severe_care", name: "高度依賴照護", unit: "元/月", lowEstimate: 70000, baseEstimate: 85000, highEstimate: 110000, sourceType: "示範假設（care_scenarios：重度失智）", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "live_in_caregiver", name: "家庭照顧人力不足時：聘僱住家看護", unit: "元/月", lowEstimate: 28000, baseEstimate: 32000, highEstimate: 38000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "institution", name: "住宿式長照機構", unit: "元/月", lowEstimate: 45000, baseEstimate: 65000, highEstimate: 90000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "assistive", name: "輔具及居家無障礙改善", unit: "元/次", lowEstimate: 80000, baseEstimate: 200000, highEstimate: 400000, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "ltc_benefit_cms5", name: "長照 2.0 照顧及專業服務額度（CMS 5，一般戶自付 16%）", unit: "元/月（可抵扣）", lowEstimate: 0, baseEstimate: CA ? CA.benefit(5, 3).offset : 20244, highEstimate: CA ? CA.benefit(5, 3).offset : 20244, sourceType: "官方給付標準（需經照管專員評估核定）", sourceURL: LTC_URL, effectiveDate: "2026-01-01", isAssumption: false },
    { costId: "ltc_benefit_cms8", name: "長照 2.0 照顧及專業服務額度（CMS 8，一般戶自付 16%）", unit: "元/月（可抵扣）", lowEstimate: 0, baseEstimate: CA ? CA.benefit(8, 3).offset : 30391, highEstimate: CA ? CA.benefit(8, 3).offset : 30391, sourceType: "官方給付標準（需經照管專員評估核定）", sourceURL: LTC_URL, effectiveDate: "2026-01-01", isAssumption: false },
    { costId: "medical_inflation", name: "醫療費用年增率", unit: "%/年", lowEstimate: 1.5, baseEstimate: 3, highEstimate: 5, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "living_inflation", name: "一般生活費年增率", unit: "%/年", lowEstimate: 1, baseEstimate: 2, highEstimate: 4, sourceType: "示範假設", sourceURL: "", effectiveDate: "2026-12-01", isAssumption: true },
    { costId: "ltc_inflation", name: "長期照護費用年增率（含照護人力成本）", unit: "%/年", lowEstimate: 2, baseEstimate: 4, highEstimate: 6, sourceType: "示範假設（V6：與醫療分開計算）", sourceURL: "", effectiveDate: "2026-12-04", isAssumption: true },
  ];
  function costTable(overrides = {}, level = "baseEstimate") {
    const t = {};
    for (const c of COSTS) t[c.costId] = overrides[c.costId] != null ? +overrides[c.costId] : c[level];
    return t;
  }

  /* =====================================================================
   * 6. Life Scenario Engine — Agent 依風險自主挑選情境
   * ===================================================================== */
  const SC_NAME = { A: "健康退休", B: "慢性疾病管理", C: "突發重大疾病與復健", D: "行動功能退化及長期照護", E: "認知退化與失能後財產管理", F: "長壽及高齡資產耗盡", G: "家庭照護人力不足", H: "多重風險同時發生" };
  function generateLifeScenarios(hp, risks, client) {
    const r = Object.fromEntries(risks.map((x) => [x.riskId, x]));
    const P = (id) => (r[id] ? PRI[r[id].planningPriority] : 0);
    const age = hp.person.age || client.age;
    const chronic = ["R-BP", "R-META", "R-KID", "R-LIV"].filter((id) => P(id) >= 2);
    if (P("R-CV") >= 2 && r["R-CV"].riskFactors.some((f) => /LDL|高血脂/.test(f))) chronic.push("R-LIPID");
    const selected = [], why = [];
    const pick = (id, reason, triggers) => { selected.push(id); why.push({ scenarioId: id, reason, triggeringRiskFactors: triggers }); };
    pick("A", "基準情境：每位客戶都需要，用來比較健康事件的額外財務影響", []);
    if (age >= 60) pick("F", `${age} 歲，長壽風險需檢查資產能否撐到 100 歲`, ["R-LONG"]);
    if (chronic.length) pick("B", `有 ${chronic.length} 項慢性病風險因子達「中」以上：${chronic.map((id) => id === "R-LIPID" ? "血脂" : r[id].riskCategory).join("、")}`, chronic);
    if (P("R-CV") >= 2 || P("R-KID") >= 3 || r["R-CA"]) pick("C", `心血管／腎臟／癌症規劃優先度達「${PRI_LABEL[r["R-CV"].planningPriority]}」，需要壓力測試突發重大疾病`, ["R-CV", "R-KID", "R-CA"].filter((id) => r[id] && P(id) >= 2));
    if (P("R-MOB") >= 2 || age >= 75) pick("D", P("R-MOB") >= 2 ? "行動功能有退化訊號" : "75 歲以上，納入高齡照護情境", ["R-MOB"]);
    if (P("R-COG") >= 2) pick("E", "有認知退化訊號：需要照護資金與失能後的財產管理安排", ["R-COG"]);
    const fam = client.family || {}, capacity = fam.careCapacity || "enough";
    const careSc = selected.filter((id) => ["C", "D", "E"].includes(id));
    if (capacity !== "enough" && (careSc.length || age >= 70)) pick("G", `家庭照顧人力「${capacity === "none" ? "沒有" : "有限"}」${careSc.length ? `，且有 ${careSc.join("、")} 照護情境` : "，且已 70 歲以上"}：壓力測試主要照顧者無法負擔時改用聘僱看護／機構`, careSc.length ? careSc.map((id) => (why.find((w) => w.scenarioId === id) || {}).triggeringRiskFactors || []).flat() : ["R-LONG"]);
    const multi = selected.filter((id) => ["B", "C", "D", "E", "G"].includes(id));
    if (multi.length >= 2) pick("H", `同時有 ${multi.join("、")} 等情境：疊加成多重風險情境（逐年取各項照護費用較高者、一次性費用與慢性病費用合併）`, [...new Set(multi.flatMap((id) => (why.find((w) => w.scenarioId === id) || {}).triggeringRiskFactors || []))]);
    const SKIP = { B: "沒有達「中」以上的慢性病風險因子", C: "心血管／腎臟規劃優先度未達「中」", D: "未見行動功能退化訊號且未滿 75 歲", E: "未見認知退化訊號", F: "未滿 60 歲", G: capacity === "enough" ? "家庭照顧人力足夠" : "沒有照護情境且未滿 70 歲", H: "未同時出現兩項以上健康情境" };
    const skipped = Object.keys(SC_NAME).filter((k) => !selected.includes(k)).map((k) => ({ scenarioId: k, reason: SKIP[k] }));
    const chronicLoad = +chronic.reduce((s, id) => s + (id !== "R-LIPID" && P(id) >= 3 ? 1.6 : 1), 0).toFixed(1);
    const ctx = { chronicCount: chronic.length, chronicLoad, cv: P("R-CV"), mob: P("R-MOB"), cog: P("R-COG"), age };
    const set = { selected, why, skipped, ctx };
    set.scenarios = selected.map((id) => makeScenario(id, set, client));
    return set;
  }
  // 依 id 建立情境（AI 可用 include 加入系統未自動挑選的情境）
  function makeScenario(id, set, client) {
    const w = set.why.find((x) => x.scenarioId === id);
    if (id !== "H") return scenarioDef(id, set.ctx, client, w);
    const comps = set.selected.filter((k) => ["B", "C", "D", "E", "G"].includes(k));
    const base = scenarioDef("H", set.ctx, client, w);
    base.components = (comps.length ? comps : ["B", "C"]).map((k) => scenarioDef(k, set.ctx, client, set.why.find((x) => x.scenarioId === k)));
    base.chronicLoad = set.ctx.chronicLoad; base.chronicCount = set.ctx.chronicCount;
    base.financialManagementRequirement = base.components.some((c) => c.financialManagementRequirement);
    base.planningAssumptions = [`疊加 ${base.components.map((c) => c.scenarioId).join("、")}：照護與看護費用逐年取較高者（避免同一位照顧者重複計算），一次性醫療與復健費用相加`, `規劃到 ${base.horizonAge} 歲`];
    return base;
  }
  function scenarioDef(id, ctx, client, w) {
    const fam = client.family || {}, capacity = fam.careCapacity || "enough", pref = fam.carePreference || "home";
    const longTermCareMode = pref === "institution" || capacity === "none" ? "institution" : capacity === "limited" ? "home+caregiver" : "home";
    const base = { scenarioId: id, scenarioName: SC_NAME[id], triggeringRiskFactors: w ? w.triggeringRiskFactors : [], reason: w ? w.reason : "",
      horizonAge: id === "F" ? 100 : 95, chronicCount: ["A", "F"].includes(id) ? 0 : ctx.chronicCount, chronicLoad: ["A", "F"].includes(id) ? 0 : ctx.chronicLoad, phases: [], oneTime: [], longTermCareMode, financialManagementRequirement: false };
    const startOf = (pri, hi, mid, fallbackAge) => (pri >= 3 ? hi : pri >= 2 ? mid : Math.max(0, fallbackAge - ctx.age));
    if (id === "F") base.phases.push({ from: Math.max(0, 88 - ctx.age), years: 12, cost: "mild_support", label: "88 歲後高齡生活支持" });
    if (id === "C") {
      const s = startOf(ctx.cv, 4, 8, 80);
      base.assumedStartYear = s; base.assumedDuration = 2;
      base.oneTime.push({ year: s, cost: "acute_event", label: "重大疾病住院與手術" });
      base.phases.push({ from: s, years: 2, cost: "rehab", label: "復健期" });
      if (capacity !== "enough") base.phases.push({ from: s, years: 1, cost: "live_in_caregiver", label: "復健期看護（家庭照顧人力不足）", family: true });
    }
    if (id === "D") {
      const s = startOf(ctx.mob, 2, 6, 82);
      base.assumedStartYear = s; base.assumedDuration = 7;
      base.oneTime.push({ year: s, cost: "assistive", label: "輔具與居家無障礙改善" });
      if (longTermCareMode === "institution") base.phases.push({ from: s, years: 7, cost: "institution", label: "住宿式機構", ltc: 5 });
      else { base.phases.push({ from: s, years: 7, cost: "home_care", label: "居家照護", ltc: 5 }); if (longTermCareMode === "home+caregiver") base.phases.push({ from: s, years: 7, cost: "live_in_caregiver", label: "住家看護（家庭照顧人力不足）", family: true }); }
    }
    if (id === "E") {
      const s = startOf(ctx.cog, 1, 4, 85);
      base.assumedStartYear = s; base.assumedDuration = 10; base.financialManagementRequirement = true;
      base.phases.push({ from: s, years: 3, cost: "mild_support", label: "早期：提醒與部分協助" });
      if (longTermCareMode !== "home") base.phases.push({ from: s, years: 3, cost: "live_in_caregiver", label: "早期看護（家庭照顧人力不足）", family: true });
      if (longTermCareMode === "institution") base.phases.push({ from: s + 3, years: 7, cost: "institution", label: "中重度：住宿式機構", ltc: 8 });
      else { base.phases.push({ from: s + 3, years: 7, cost: "severe_care", label: "中重度：高度依賴照護", ltc: 8 }); if (longTermCareMode === "home+caregiver") base.phases.push({ from: s + 3, years: 7, cost: "live_in_caregiver", label: "住家看護（家庭照顧人力不足）", family: true }); }
    }
    if (id === "G") {
      const s = startOf(Math.max(ctx.cog, ctx.mob), 1, 4, 85), mode = capacity === "none" || pref === "institution" ? "institution" : "home+caregiver";
      base.longTermCareMode = mode; base.assumedStartYear = s; base.assumedDuration = 8; base.financialManagementRequirement = ctx.cog >= 2;
      if (mode === "institution") base.phases.push({ from: s, years: 8, cost: "institution", label: "主要照顧者無法負擔：住宿式機構", ltc: 5 });
      else { base.phases.push({ from: s, years: 8, cost: "home_care", label: "居家照護", ltc: 5 }); base.phases.push({ from: s, years: 8, cost: "live_in_caregiver", label: "主要照顧者無法負擔：聘僱住家看護", family: true }); }
    }
    base.planningAssumptions = [
      base.chronicCount ? `目前已有 ${base.chronicCount} 項慢性病風險因子（規劃優先度「高」者以 1.6 倍計），每項每月自付管理費用（示範假設）` : null,
      base.assumedStartYear != null ? `假設第 ${base.assumedStartYear} 年（${ctx.age + base.assumedStartYear} 歲）發生，持續約 ${base.assumedDuration} 年——時間點是規劃假設，不是預測` : null,
      ["D", "E", "G"].includes(id) ? `照護方式：${longTermCareMode === "institution" ? "住宿式機構" : longTermCareMode === "home+caregiver" ? "居家＋聘僱看護（家庭照顧人力不足）" : "居家照護（家人可協助）"}` : null,
      `規劃到 ${base.horizonAge} 歲`,
    ].filter(Boolean);
    return base;
  }

  /* =====================================================================
   * 7. estimateHealthcareCosts — 情境 → 逐年費用（今日幣值）
   * ===================================================================== */
  function estimateHealthcareCosts(sc, client, opts = {}) {
    const C = costTable(opts.costOverrides, opts.level);
    if (opts.horizonAge) sc = { ...sc, horizonAge: opts.horizonAge };
    const H = Math.max(1, sc.horizonAge - client.age);
    const years = [];
    for (let t = 0; t < H; t++) years.push({ t, age: client.age + t, medical: 0, chronic: 0, rehab: 0, ltc: 0, familyCare: 0, oneTime: 0, oneTimeItems: [], ltcBenefitIfApproved: 0, labels: [] });
    for (const y of years) { y.medical = C.baseline_medical * 12; y.chronic = C.chronic_condition * 12 * (sc.chronicLoad || 0); }
    if (sc.components) {
      // 多重風險：逐年合併（照護取較高者、一次性與復健相加），避免同一照顧需求重複計算
      const parts = sc.components.map((c) => estimateHealthcareCosts({ ...c, horizonAge: sc.horizonAge }, client, { ...opts, horizonAge: sc.horizonAge }));
      for (const y of years) {
        const ys = parts.map((p) => p.years[y.t]).filter(Boolean);
        y.rehab = Math.max(0, ...ys.map((x) => x.rehab)); y.oneTime = ys.reduce((a, x) => a + x.oneTime, 0); y.oneTimeItems = ys.flatMap((x) => x.oneTimeItems || []);
        const care = ys.reduce((b, x) => (x.ltc + x.familyCare > b.ltc + b.familyCare ? x : b), { ltc: 0, familyCare: 0 });
        y.ltc = care.ltc; y.familyCare = care.familyCare; y.ltcBenefitIfApproved = Math.max(0, ...ys.map((x) => x.ltcBenefitIfApproved));
        y.labels = [...new Set(ys.flatMap((x) => x.labels))];
      }
      sc = { ...sc, phases: [], oneTime: [] };
    }
    for (const ph of sc.phases) for (let t = ph.from; t < Math.min(H, ph.from + ph.years); t++) {
      const amt = C[ph.cost] * 12, y = years[t];
      if (ph.cost === "rehab") y.rehab += amt; else if (ph.family) y.familyCare += amt; else y.ltc += amt;
      if (ph.ltc) y.ltcBenefitIfApproved = Math.max(y.ltcBenefitIfApproved, (ph.ltc >= 8 ? C.ltc_benefit_cms8 : C.ltc_benefit_cms5) * 12);
      if (!y.labels.includes(ph.label)) y.labels.push(ph.label);
    }
    for (const o of sc.oneTime) if (o.year < H) { years[o.year].oneTime += C[o.cost]; years[o.year].oneTimeItems.push({ cost: o.cost, amount: C[o.cost], label: o.label }); years[o.year].labels.push(o.label); }
    const sum = (k) => years.reduce((s, y) => s + y[k], 0);
    const careYears = years.filter((y) => y.ltc + y.familyCare > 0);
    return {
      scenarioId: sc.scenarioId, years, costTable: C,
      recurringMedicalCost: Math.round((C.baseline_medical + C.chronic_condition * (sc.chronicLoad || 0))),
      oneTimeMedicalCost: sum("oneTime"), rehabilitationCost: sum("rehab"),
      longTermCareCost: careYears.length ? Math.round(sum("ltc") / careYears.length / 12) : 0,
      familyCareCost: careYears.length ? Math.round(sum("familyCare") / careYears.length / 12) : 0,
      careYears: careYears.length, careStartAge: careYears.length ? careYears[0].age : null,
      totalHealthCostToday: sum("medical") + sum("chronic") + sum("rehab") + sum("ltc") + sum("familyCare") + sum("oneTime"),
      ltcBenefitIfApprovedTotal: sum("ltcBenefitIfApproved"),
      // 這個數字是「假設性給付估算」，不是已核定給付：今日幣值、未通膨、未折現、只含有照護標記的年度、依一般戶部分負擔假設，
      // 也不以實際照護費為上限。不可與名目費用或其他幣值基準的金額相減，主試算與現金流都不使用它。
      ltcBenefitBasis: "假設性給付估算：未核定、今日幣值、未通膨、未折現、僅含照護年、依一般戶部分負擔假設；不是已核定給付，不可與名目費用相減",
      incomeReduction: 0,
      notes: ["金額為今日幣值，現金流試算時再分別套用醫療／長照成本成長率", "長照 2.0 給付需經照管專員評估核定，主試算不扣除，另列「若核定」條件情境", "健保已給付部分不計入，僅估個人自付"],
    };
  }

  /* =====================================================================
   * 8. 資產配置與報酬假設
   * ===================================================================== */
  const BUCKET = { cash: { label: "現金準備", mu: 0.015, sd: 0.01 }, income: { label: "收益／債券型", mu: 0.04, sd: 0.07 }, growth: { label: "成長型", mu: 0.065, sd: 0.16 } };
  const GROWTH_CAP = { 1: 0.1, 2: 0.25, 3: 0.45, 4: 0.6, 5: 0.75 };
  const RISK_LABEL = { 1: "保守型", 2: "安穩型", 3: "穩健型", 4: "成長型", 5: "積極型" };
  function portfolioStats(w) {
    const mu = w.cash * BUCKET.cash.mu + w.income * BUCKET.income.mu + w.growth * BUCKET.growth.mu;
    const v = Math.pow(w.cash * BUCKET.cash.sd, 2) + Math.pow(w.income * BUCKET.income.sd, 2) + Math.pow(w.growth * BUCKET.growth.sd, 2) + 2 * 0.3 * w.income * w.growth * BUCKET.income.sd * BUCKET.growth.sd;
    return { mu: +mu.toFixed(4), sd: +Math.sqrt(v).toFixed(4) };
  }
  function liquidOf(client) { const f = client.finance; return (f.deposits || 0) + (f.funds || 0) + (f.bonds || 0); }
  function currentAllocation(client) {
    const f = client.finance, L = liquidOf(client) || 1;
    const w = { cash: (f.deposits || 0) / L, income: (f.bonds || 0) / L, growth: (f.funds || 0) / L };
    return { weights: w, amounts: { cash: f.deposits || 0, income: f.bonds || 0, growth: f.funds || 0 }, ...portfolioStats(w), label: "目前持有（存款／債券／基金）" };
  }

  /* =====================================================================
   * 9. calculateLifetimeCashflow — 逐年淨現金流與資產
   * ===================================================================== */
  // 經濟假設：成本表（%）為預設，opts.econ（小數）覆寫；生活費／醫療／長照分開計算
  function econOf(C, e) {
    e = e || {};
    const pick = (k, ck, d) => (e[k] != null ? +e[k] : C && C[ck] != null ? C[ck] / 100 : d);
    return { livingInflation: pick("livingInflation", "living_inflation", 0.02), medicalInflation: pick("medicalInflation", "medical_inflation", 0.03),
      ltcInflation: pick("ltcInflation", "ltc_inflation", 0.04), pensionAdjustment: e.pensionAdjustment != null ? +e.pensionAdjustment : 0,
      returnShift: +e.returnShift || 0, crash: e.crash || null, fxDrift: +e.fxDrift || 0, id: e.id || "base", name: e.name || "基準情境" };
  }
  // 市場下跌情境：前幾年各資金桶報酬改用指定值（依配置權重加權）
  function crashReturn(crash, alloc, t) {
    if (!crash || !alloc || !alloc.weights) return null;
    const ks = ["cash", "income", "growth"]; if (!ks.some((k) => crash[k] && crash[k][t] != null)) return null;
    return ks.reduce((s, k) => s + (alloc.weights[k] || 0) * (crash[k] && crash[k][t] != null ? crash[k][t] : BUCKET[k].mu), 0);
  }
  /* 保險給付狀態（只有 confirmed／approved 會抵扣基準現金流）
   *   held      已持有保單，給付條件尚未確認（預設）
   *   possible  理賠條件可能符合，尚未由條款或理賠單位確認
   *   confirmed 已確認適用：條款確認涵蓋這類事件
   *   approved  已核准理賠
   * 舊資料只有 confirmed:true 而沒有 claimStatus 時，視為 confirmed（相容既有示範客戶與已存的執行結果）。 */
  const CLAIM_STATES = ["held", "possible", "confirmed", "approved"];
  const CLAIM_LABEL = { held: "已持有・給付條件未確認", possible: "理賠條件可能符合・未確認", confirmed: "已確認適用", approved: "已核准理賠" };
  const claimState = (p) => (p && CLAIM_STATES.includes(p.claimStatus) ? p.claimStatus : p && p.confirmed === true ? "confirmed" : "held");
  const claimCounts = (p) => ["confirmed", "approved"].includes(claimState(p));
  // 醫療險一次給付只抵扣「保單已確認涵蓋」的一次性支出類別；沒指定時只含重大疾病住院／手術，不含輔具
  const medCovers = (p) => (Array.isArray(p.covers) ? p.covers : ["acute_event"]);

  function calculateLifetimeCashflow(client, cost, alloc, extras = {}, opts = {}) {
    const f = client.finance, C = cost.costTable, E = econOf(C, opts.econ);
    const gMed = E.medicalInflation, gLive = E.livingInflation, gLtc = E.ltcInflation, gPen = E.pensionAdjustment, mu = alloc.mu;
    let assets = liquidOf(client), depletedAge = null, minAssets = assets, debt = 0;
    const he = extras.homeEquity, rent = extras.rentTrust;
    const pols = f.policies || [];
    const confirmedLtc = pols.filter((p) => p.type === "ltc" && claimCounts(p)).reduce((s, p) => s + (p.monthly_benefit || 0), 0);
    const medPols = pols.filter((p) => p.type === "medical" && claimCounts(p)).map((p) => ({ p, paid: false }));
    const insuranceCounting = pols.filter((p) => p.type === "ltc" || p.type === "medical").map((p) => ({ name: p.name, type: p.type, state: claimState(p), counted: claimCounts(p), covers: p.type === "medical" ? medCovers(p) : undefined }));
    const rows = [];
    for (const y of cost.years) {
      const t = y.t;
      const livingToday = (f.monthlyLiving || 0) * 12 * (extras.livingFactor || 1), healthToday = y.medical + y.chronic + y.rehab, careToday = y.ltc + y.familyCare;
      const living = livingToday * Math.pow(1 + gLive, t);
      const health = healthToday * Math.pow(1 + gMed, t);
      const care = careToday * Math.pow(1 + gLtc, t);
      const oneTime = y.oneTime * Math.pow(1 + gMed, t);
      let insurance = 0;
      if (y.ltc > 0 && confirmedLtc) insurance += confirmedLtc * 12; // 長照險：只計已確認適用／已核准者；固定名目、不通膨（既有假設，尚無等待期與給付年限）
      // 醫療險：只有「已確認適用／已核准」的保單，且當年有它確認涵蓋的一次性支出類別，才抵扣一次；不因為「有 oneTime 支出」就假設理賠
      for (const mp of medPols) if (!mp.paid && (y.oneTimeItems || []).some((it) => medCovers(mp.p).includes(it.cost))) { insurance += mp.p.lump_sum || 0; mp.paid = true; }
      const ltcCond = opts.includeLtcBenefit ? y.ltcBenefitIfApproved * Math.pow(1 + gMed, t) : 0;
      const pension = (f.monthlyIncome || 0) * 12 * Math.pow(1 + gPen, t);
      let income = pension;
      if (he && t < he.years) { income += he.monthly * 12; debt = (debt + he.monthly * 12) * (1 + he.rate); }
      else if (he && debt) debt *= 1 + he.rate;
      if (rent) income += rent.annual;
      const expense = living + health + care + oneTime;
      const net = income + insurance + ltcCond - expense;
      const start = assets;
      const rt = crashReturn(E.crash, alloc, t);
      assets = assets * (1 + (rt != null ? rt : mu + E.returnShift)) + net;
      if (assets < 0 && depletedAge == null) depletedAge = y.age;
      minAssets = Math.min(minAssets, assets);
      const priceIndex = Math.pow(1 + gLive, t + 1);
      rows.push({ t, age: y.age, income: Math.round(income), insurance: Math.round(insurance + ltcCond), living: Math.round(living), health: Math.round(health), care: Math.round(care), oneTime: Math.round(oneTime),
        expense: Math.round(expense), net: Math.round(net), start: Math.round(start), end: Math.round(assets), endReal: Math.round(assets / priceIndex), priceIndex: +priceIndex.toFixed(4), labels: y.labels,
        today: { living: livingToday, health: healthToday, care: careToday, oneTime: y.oneTime, pension: (f.monthlyIncome || 0) * 12, fixedIncome: income - pension + insurance + ltcCond } });
    }
    const pv = rows.reduce((s, r) => s + r.expense / Math.pow(1 + mu, r.t), 0);
    const pvIncome = rows.reduce((s, r) => s + (r.income + r.insurance) / Math.pow(1 + mu, r.t), 0);
    const homeEnd = (f.realEstateHome || 0) * Math.pow(1.01, rows.length);
    const last = rows[rows.length - 1] || { priceIndex: 1 };
    return { scenarioId: cost.scenarioId, rows, mu, econ: E, insuranceCounting, endLiquidReal: Math.round(assets / last.priceIndex), endEstateReal: Math.round((assets + homeEnd - debt) / last.priceIndex),
      totalNeedToday: Math.round(rows.reduce((s, r) => s + r.today.living + r.today.health + r.today.care + r.today.oneTime, 0)), horizonAge: cost.years.length ? cost.years[cost.years.length - 1].age + 1 : client.age,
      totalNeed: rows.reduce((s, r) => s + r.expense, 0), totalNeedPV: Math.round(pv), fundingGapPV: Math.max(0, Math.round(pv - pvIncome - liquidOf(client))),
      depletedAge, minAssets: Math.round(minAssets), endLiquid: Math.round(assets), homeDebt: Math.round(debt), endEstate: Math.round(assets + homeEnd - debt),
      liquidityRequirement: Math.round(rows.slice(0, 2).reduce((s, r) => s + Math.max(0, -r.net), 0) + (f.monthlyLiving || 0) * 12 + Math.max(0, ...rows.slice(0, 3).map((r) => r.oneTime))),
      peakYear: rows.reduce((a, b) => (b.expense > a.expense ? b : a), rows[0] || {}) };
  }

  /* =====================================================================
   * 10. runMonteCarloSimulation — 年度報酬隨機，支出沿用現金流
   * ===================================================================== */
  function runMonteCarloSimulation(client, cashflow, alloc, opts = {}) {
    // V6：每條路徑同時模擬「資產報酬」與「生活費／醫療／長照通膨」；支出以今日幣值 × 路徑物價指數重算。
    // macro 未提供時通膨波動為 0（與 V3 相同：只模擬報酬）。退休初期下跌（crash）、匯率（外幣比重）與商品費用也在這裡納入。
    const sims = opts.sims || 1000, seed = opts.seed || 20261204, rng = WB.Mulberry32(seed);
    const M = opts.macro || {}, E = cashflow.econ || econOf(null, {});
    const iv = M.inflationVolatility || { living: 0, medical: 0, ltc: 0, commonFactorShare: 0 };
    const rho = iv.commonFactorShare || 0, fee = +opts.feeDrag || 0, fxShare = +opts.fxShare || 0, fxSd = (M.fx && M.fx.annualVolatility) || 0;
    const mu = alloc.mu + E.returnShift - fee, lm = Math.log(1 + mu) - alloc.sd * alloc.sd / 2;
    const H = cashflow.rows.length, legacy = (client.goals && client.goals.legacyTarget) || 0;
    const paths = [], ends = [], endsReal = [], unfunded = [];
    let ok = 0, okLegacy = 0;
    const depl = [];
    const sh = (sd, zc, zi) => sd * (Math.sqrt(rho) * zc + Math.sqrt(1 - rho) * zi);
    for (let s = 0; s < sims; s++) {
      let a = liquidOf(client), dead = null, Il = 1, Im = 1, Ic = 1, Ip = 1, gap = 0; const p = [a];
      for (let t = 0; t < H; t++) {
        const row = cashflow.rows[t], td = row.today;
        const z = rng.normal();
        let r = Math.exp(lm + alloc.sd * z) - 1;
        const cr = crashReturn(E.crash, alloc, t); if (cr != null) r = cr - fee;
        if (fxShare) r += fxShare * (E.fxDrift + fxSd * rng.normal());
        let net;
        if (td && (iv.living || iv.medical || iv.ltc)) {
          const zc = rng.normal();
          const expense = td.living * Il + td.health * Im + td.care * Ic + td.oneTime * Im;
          net = td.pension * Ip + td.fixedIncome - expense;
          Il *= 1 + E.livingInflation + sh(iv.living, zc, rng.normal());
          Im *= 1 + E.medicalInflation + sh(iv.medical, zc, rng.normal());
          Ic *= 1 + E.ltcInflation + sh(iv.ltc, zc, rng.normal());
          Ip *= 1 + E.pensionAdjustment;
        } else { net = row.net; Il *= 1 + E.livingInflation; }
        a = a * (1 + r) + net;
        if (a < 0 && dead == null) dead = row.age;
        if (dead != null) gap += Math.max(0, -net) / Il; // 資產耗盡後無資金支應的支出（今日幣值）
        p.push(a);
      }
      if (dead == null) ok++; else depl.push(dead);
      if (a >= legacy && dead == null) okLegacy++;
      paths.push(p); ends.push(a); endsReal.push(a / Il); unfunded.push(gap);
    }
    const pct = (arr, q) => { const v = [...arr].sort((x, y) => x - y), k = (v.length - 1) * q, lo = Math.floor(k), hi = Math.ceil(k); return v[lo] + (v[hi] - v[lo]) * (k - lo); };
    const bands = [];
    for (let t = 0; t <= H; t++) { const col = paths.map((p) => p[t]); bands.push({ age: client.age + t, p10: Math.round(pct(col, 0.1)), p50: Math.round(pct(col, 0.5)), p90: Math.round(pct(col, 0.9)) }); }
    const at = (age) => { const b = bands.find((x) => x.age === age); return b ? b.p50 : null; };
    return { sims, successProb: +(ok / sims).toFixed(3), legacyProb: +(okLegacy / sims).toFixed(3), p50End: Math.round(pct(ends, 0.5)), p10End: Math.round(pct(ends, 0.1)), p90End: Math.round(pct(ends, 0.9)),
      p50EndReal: Math.round(pct(endsReal, 0.5)), depletionProb: +(1 - ok / sims).toFixed(3), unfundedCareGapP50Today: Math.round(pct(unfunded, 0.5)), unfundedCareGapP90Today: Math.round(pct(unfunded, 0.9)),
      medianDepletionAge: depl.length ? Math.round(pct(depl, 0.5)) : null, bands, p50ByAge: { 75: at(75), 85: at(85), 95: at(95) },
      assumptions: { mu: alloc.mu, sd: alloc.sd, seed, returnShift: E.returnShift, feeDrag: fee, fxShare, fxVolatility: fxShare ? fxSd : 0, fxDrift: E.fxDrift, crash: !!E.crash,
        inflation: { living: E.livingInflation, medical: E.medicalInflation, ltc: E.ltcInflation, volatility: { living: iv.living, medical: iv.medical, ltc: iv.ltc } }, economicScenario: E.id } };
  }

  /* =====================================================================
   * 11. 金融工具：配置、流動性、保險缺口、商品搜尋、信託、遺產
   * ===================================================================== */
  function optimizeAssetAllocation(client, cashflow) {
    const L = liquidOf(client), tol = (client.goals && client.goals.riskTolerance) || 3;
    const short = cashflow.rows.map((r) => Math.max(0, -r.net));
    let cash = Math.min(L, short.slice(0, 2).reduce((a, b) => a + b, 0) + (client.finance.monthlyLiving || 0) * 12 + Math.max(0, ...cashflow.rows.slice(0, 3).map((r) => r.oneTime)));
    let income = Math.min(L - cash, short.slice(2, 10).reduce((a, b) => a + b, 0));
    let growth = L - cash - income;
    const cap = GROWTH_CAP[tol] * L;
    if (growth > cap) { income += growth - cap; growth = cap; }
    const w = { cash: cash / L, income: income / L, growth: growth / L };
    return { weights: w, amounts: { cash: Math.round(cash), income: Math.round(income), growth: Math.round(growth) }, ...portfolioStats(w), riskTolerance: tol, riskLabel: RISK_LABEL[tol], growthCap: GROWTH_CAP[tol],
      label: `依現金流分三桶：前 2 年支出＋12 個月緊急金放現金；第 3–10 年缺口放收益型；其餘放成長型（上限 ${Math.round(GROWTH_CAP[tol] * 100)}%，依 KYC ${RISK_LABEL[tol]}）`,
      rule: "健康狀況只改變現金流與流動性需求，不改變風險承受度" };
  }
  function evaluateLiquidity(client, cashflow, alloc) {
    const need = cashflow.liquidityRequirement, have = alloc.amounts.cash;
    return { requirement: need, cashReserve: have, gap: Math.max(0, need - have), ok: have >= need,
      firstShortfallAge: (cashflow.rows.find((r) => r.net < 0) || {}).age || null, maxAnnualShortfall: Math.max(0, ...cashflow.rows.map((r) => -r.net)) };
  }
  const SIM_PRODUCTS = [
    { id: "sim_ltc", name: "長期照顧保險（模擬商品）", cat: "保險", simulated: true, covers: ["ltc"], maxAge: 70, waitingDays: 90, exclude: ["dementia", "mci", "stroke", "parkinson"], benefitMonthly: 30000, premiumPer10k: 0.055, note: "失能符合條件後每月給付；認知障礙或中風病史通常無法承保" },
    { id: "sim_ci", name: "重大傷病／重大疾病保險（模擬商品）", cat: "保險", simulated: true, covers: ["acute"], maxAge: 70, waitingDays: 90, exclude: ["cancer", "stroke", "chd", "ckd"], lumpSum: 1000000, premiumRate: 0.045, note: "罹患約定重大疾病一次給付；既往症除外" },
  ];
  function analyzeInsuranceGap(client, hp, scenarioCosts, cashflows) {
    const policies = (client.finance.policies || []);
    const confirmedLtc = policies.filter((p) => p.type === "ltc" && claimCounts(p)).reduce((s, p) => s + (p.monthly_benefit || 0), 0);
    // 重大疾病一次性缺口只扣「已確認適用／已核准、且涵蓋重大疾病住院／手術」的醫療險
    const confirmedMed = policies.filter((p) => p.type === "medical" && claimCounts(p) && medCovers(p).includes("acute_event")).reduce((s, p) => s + (p.lump_sum || 0), 0);
    const unconfirmed = policies.filter((p) => !claimCounts(p) && p.type !== "life");
    const care = scenarioCosts.filter((c) => c.longTermCareCost > 0).sort((a, b) => b.longTermCareCost - a.longTermCareCost)[0];
    const acute = scenarioCosts.find((c) => c.scenarioId === "C");
    const gaps = [];
    if (care) gaps.push({ need: "長期照護", scenarioId: care.scenarioId, monthlyNeed: care.longTermCareCost + care.familyCareCost, covered: confirmedLtc, gapMonthly: Math.max(0, care.longTermCareCost + care.familyCareCost - confirmedLtc), years: care.careYears });
    if (acute) gaps.push({ need: "突發重大疾病", scenarioId: "C", lumpNeed: acute.oneTimeMedicalCost + acute.rehabilitationCost, covered: confirmedMed, gapLump: Math.max(0, acute.oneTimeMedicalCost + acute.rehabilitationCost - confirmedMed) });
    return { gaps, confirmedLtc, confirmedMed, unconfirmed: unconfirmed.map((p) => p.name), unconfirmedDetail: unconfirmed.map((p) => ({ name: p.name, type: p.type, state: claimState(p), stateLabel: CLAIM_LABEL[claimState(p)] })),
      note: "只有「已確認適用」或「已核准理賠」的保單給付會進入現金流與缺口計算；已持有但未確認、或理賠條件可能符合的保單列為待確認，不視為收入" };
  }
  function searchInsuranceProducts(client, hp, gapResult) {
    const age = client.age, dx = hp.medicalHistory.map((d) => d.code), out = [];
    for (const g of gapResult.gaps) {
      const want = g.need === "長期照護" ? "ltc" : "acute";
      for (const p of SIM_PRODUCTS.filter((x) => x.covers.includes(want))) {
        const blockedBy = p.exclude.filter((c) => dx.includes(c));
        const reasons = [];
        if (age > p.maxAge) reasons.push(`投保年齡上限 ${p.maxAge} 歲`);
        if (blockedBy.length) reasons.push(`既往症：${blockedBy.map((c) => DX_LABEL[c]).join("、")}（核保通常拒保或除外）`);
        const premium = want === "ltc" ? Math.round(p.benefitMonthly / 10000 * p.premiumPer10k * 10000 * 12 * (1 + Math.max(0, age - 55) * 0.04)) : Math.round(p.lumpSum * p.premiumRate * (1 + Math.max(0, age - 55) * 0.04));
        out.push({ product: p, forGap: g.need, scenarioId: g.scenarioId, eligible: !reasons.length, reasons, annualPremiumEstimate: premium, waitingDays: p.waitingDays,
          benefit: want === "ltc" ? `每月 ${p.benefitMonthly.toLocaleString()} 元` : `一次 ${p.lumpSum.toLocaleString()} 元` });
      }
    }
    // 華南實際通路商品（來自 products.js，健康時才建議新投保）
    const healthyEnough = !dx.some((c) => ["dementia", "mci", "stroke", "cancer"].includes(c));
    const real = MP ? [MP.byId.hn_fire_health].filter(Boolean).map((p) => ({ product: { ...p, simulated: false }, forGap: "醫療與意外", eligible: healthyEnough && age <= 75, reasons: healthyEnough ? (age > 75 ? ["年齡需確認承保條件"] : []) : ["已有重大病史，不建議新投保"], annualPremiumEstimate: null })) : [];
    return { candidates: [...out, ...real], principle: "不為了展示產品而強迫投保；認知或重大病史者不建議新投保（核保困難、帶病投保態樣）" };
  }
  function searchFundProducts(client, alloc) {
    if (!MP) return { picks: [] };
    const pick = (buckets, amount) => {
      const pool = MP.HN_FUNDS.filter((f) => buckets.includes(f.bucket)).slice(0, 2);
      if (!pool.length || amount <= 0) return [];
      return pool.map((f, i) => ({ code: f.code, name: f.name, ccy: f.ccy, fee: f.fee, amount: i === pool.length - 1 ? amount - Math.round(amount / pool.length) * (pool.length - 1) : Math.round(amount / pool.length) }));
    };
    return { income: pick(["income", "bond"], alloc.amounts.income), growth: pick(["growth", "etf"], alloc.amounts.growth), cash: alloc.amounts.cash,
      note: "基金為華南代銷之真實商品名稱（淨值日 2026-11-30）；實際申購需完成 KYC 與適合度評估，配息可能來自本金" };
  }
  function toLegacyClient(client) {
    const f = client.finance; let i = 0; const id = () => `A${++i}`;
    const assets = [];
    if (f.deposits) assets.push({ id: id(), name: "臺幣存款", kind: "deposit", market_value: f.deposits, taxable_value: f.deposits, liquid: true });
    if (f.funds) assets.push({ id: id(), name: "基金", kind: "fund", market_value: f.funds, taxable_value: f.funds, liquid: true });
    if (f.bonds) assets.push({ id: id(), name: "債券", kind: "foreign_bond", market_value: f.bonds, taxable_value: f.bonds, liquid: true });
    if (f.realEstateHome) assets.push({ id: id(), name: "自住不動產", kind: "real_estate", market_value: f.realEstateHome, taxable_value: Math.round(f.realEstateHome * 0.5) });
    if (f.realEstateOther) assets.push({ id: id(), name: "其他不動產", kind: "real_estate", market_value: f.realEstateOther, taxable_value: Math.round(f.realEstateOther * 0.5) });
    const fam = client.family || {};
    return { id: client.id, name: client.name, assets, liabilities: f.liabilities || 0,
      family: { spouse: !!fam.spouse, children: fam.children || 0, parents: 0, disabled_dependents: 0 },
      policies: (f.policies || []).filter((p) => p.type === "life").map((p, k) => ({ id: `P${k + 1}`, name: p.name, sum_assured: p.sum_assured || 0, premium_paid: Math.round((p.sum_assured || 0) * 0.3), single_premium: false, issue_date: "2012-01-01", insured_age_at_issue: Math.max(20, client.age - 14), ill_at_issue: false, financed_by_loan: false, beneficiaries: [fam.spouse ? "配偶" : "子女"] })),
      gifts: [], wishes: { monthly_care_budget: f.monthlyLiving || 0, voluntary_guardian: fam.spouse ? "配偶" : "待指定", designated_contacts: [], business_succession: "無" } };
  }
  function planTrust(client, hp, cost, risks) {
    // 重用既有 engine.js 的安養信託試算（含蒙地卡羅、失能壓力測試、遺產稅稅源）
    const careYears = cost.years.filter((y) => y.ltc + y.familyCare > 0);
    const monthly = careYears.length ? Math.round(careYears.reduce((s, y) => s + y.ltc + y.familyCare, 0) / careYears.length / 12 + (client.finance.monthlyLiving || 0) * 0.5) : Math.round((client.finance.monthlyLiving || 0));
    const cog = risks.find((r) => r.riskId === "R-COG");
    const diagnosed = hp.medicalHistory.some((d) => ["dementia", "mci"].includes(d.code));
    const health = diagnosed ? "early_cognitive" : (cog && PRI[cog.planningPriority] >= 2 ? "unknown" : "healthy");
    const legacy = toLegacyClient(client);
    const r = WB.plan(legacy, { care_monthly: monthly, care_years: Math.max(3, careYears.length || 10) }, { sims: 500 }, health, "2026-12-01", true);
    return { careMonthly: monthly, careYears: Math.max(3, careYears.length || 10), healthStage: health, trustTotal: r.trust_total, cash: r.cash, fund: r.fund, successProb: r.simulation.success_prob, met: r.met,
      tax: { estateTax: r.tax.estate_tax_conservative, gap: r.tax.gap, how: r.tax.how }, stressBefore: r.stress_before.affected_share, stressAfter: r.stress_after.affected_share,
      products: r.products, trace: r.trace,
      urgency: diagnosed ? "已有認知相關診斷：簽約前需確認意思能力（醫師評估），並儘速完成" : (cog && PRI[cog.planningPriority] >= 2 ? "有認知退化訊號：建議趁清醒時先簽預開型安養信託" : "健康時預先規劃，可先簽預開型安養信託"),
      contractTrigger: "以醫師診斷證明＋信託監察人確認啟動撥付，不以年齡判斷" };
  }
  function estimateEstate(client, cashflow) {
    const legacy = toLegacyClient(client);
    const now = WB.estimateEstateTax(legacy, "2026-12-01");
    const policiesLife = (client.finance.policies || []).filter((p) => p.type === "life").reduce((s, p) => s + (p.sum_assured || 0), 0);
    return { grossEstateNow: now.gross_estate, estateTaxNow: now.tax, marginalRate: now.marginal_rate, projectedEndEstate: cashflow.endEstate, projectedEndLiquid: cashflow.endLiquid,
      lifeInsuranceCash: policiesLife, liquidityForTax: cashflow.endLiquid + policiesLife >= now.tax, pending: ["遺囑與特留分需律師確認", "稅額以現行稅制估算，實際依死亡時規定"] };
  }
  function evaluateHomeEquity(client, hp) {
    const f = client.finance;
    if (!f.realEstateHome || client.age < 63) return { available: false, reason: !f.realEstateHome ? "沒有自住不動產" : "未滿 63 歲（華南安養房貸年齡條件）" };
    const years = Math.min(30, 95 - client.age), line = f.realEstateHome * 0.6;
    const cog = hp.medicalHistory.some((d) => ["dementia", "mci"].includes(d.code));
    return { available: true, monthly: Math.round(line / (years * 12)), years, rate: 0.025, line: Math.round(line),
      caution: cog ? "需具行為能力才能簽約：已有認知相關紀錄，須先經醫師評估，並應儘早辦理" : "需具行為能力；撥款與利息會降低留給家人的房產價值", product: MP && MP.byId.reverse_mortgage };
  }

  /* =====================================================================
   * 12. validateFinancialPlan
   * ===================================================================== */
  function validateFinancialPlan(client, s) {
    const target = (client.goals && client.goals.successTarget) || 0.85, legacy = (client.goals && client.goals.legacyTarget) || 0;
    const checks = [
      { id: "sustain", label: `規劃情境下資產撐到 ${s.cashflow.horizonAge} 歲的機率 ≥ ${Math.round(target * 100)}%`, value: s.mc.successProb, ok: s.mc.successProb >= target },
      { id: "legacy", label: `期望保留金融資產 ${Math.round(legacy / 1e4).toLocaleString()} 萬（模擬中位數）`, value: s.mc.p50End, ok: s.mc.p50End >= legacy },
      { id: "liquidity", label: "現金準備足以支應前 2 年缺口與緊急金", value: s.liquidity.cashReserve, ok: s.liquidity.ok },
      { id: "suitability", label: "成長型比重未超過 KYC 風險承受度上限", value: s.alloc.weights.growth, ok: s.alloc.weights.growth <= (GROWTH_CAP[(client.goals || {}).riskTolerance || 3] + 1e-9) },
    ];
    if (s.needsTrust) checks.push({ id: "trust", label: "有失能後財產管理需求，已規劃安養信託", value: !!s.trust, ok: !!s.trust });
    return { checks, passed: checks.every((c) => c.ok), failed: checks.filter((c) => !c.ok).map((c) => c.id) };
  }

  /* =====================================================================
   * 13. Agent Tools 登錄表 + Orchestrator（Observe → Plan → Tool → Validate → Replan → Report）
   * ===================================================================== */
  const TOOLS = {
    parseHealthDocuments: { desc: "解析健檢報告文字／PDF 文字層、健康存摺 JSON/XML", run: (a) => parseHealthDocuments(a.docs) },
    buildHealthProfile: { desc: "合併來源建立 HealthProfile、保留歷史與待確認事項", run: (a) => buildHealthProfile(a) },
    checkDataCompleteness: { desc: "檢查規劃所需資料是否齊全，列出需要補充的項目", run: (a) => checkDataCompleteness(a.client, a.profile, a.risks) },
    assessHealthRisks: { desc: "依健康數值辨識 8 個規劃風險領域", run: (a) => assessHealthRisks(a.profile) },
    generateLifeScenarios: { desc: "依風險自主挑選人生情境", run: (a) => generateLifeScenarios(a.profile, a.risks, a.client) },
    estimateHealthcareCosts: { desc: "把情境換算成逐年醫療／長照費用", run: (a) => estimateHealthcareCosts(a.scenario, a.client, a.opts) },
    calculateLifetimeCashflow: { desc: "逐年現金流、資產耗盡年齡、資金缺口", run: (a) => calculateLifetimeCashflow(a.client, a.cost, a.alloc, a.extras, a.opts) },
    runMonteCarloSimulation: { desc: "1,000 次報酬隨機模擬，估資產撐到規劃年限的機率", run: (a) => runMonteCarloSimulation(a.client, a.cashflow, a.alloc, a.opts) },
    optimizeAssetAllocation: { desc: "依現金流與 KYC 風險承受度分三桶配置", run: (a) => optimizeAssetAllocation(a.client, a.cashflow) },
    evaluateLiquidity: { desc: "檢查現金準備是否足以支應近期缺口", run: (a) => evaluateLiquidity(a.client, a.cashflow, a.alloc) },
    analyzeInsuranceGap: { desc: "比對照護／重大疾病需求與已確認保單給付", run: (a) => analyzeInsuranceGap(a.client, a.profile, a.costs, a.cashflows) },
    searchInsuranceProducts: { desc: "依年齡、核保限制、等待期篩選保險候選", run: (a) => searchInsuranceProducts(a.client, a.profile, a.gap) },
    searchFundProducts: { desc: "把配置金額對應到華南代銷基金", run: (a) => searchFundProducts(a.client, a.alloc) },
    planTrust: { desc: "（重用 engine.js）安養信託金額、失能壓力測試、稅源", run: (a) => planTrust(a.client, a.profile, a.cost, a.risks) },
    estimateEstate: { desc: "（重用 engine.js）遺產稅與傳承流動性", run: (a) => estimateEstate(a.client, a.cashflow) },
    evaluateHomeEquity: { desc: "評估安養房貸（以房養老）補充現金流", run: (a) => evaluateHomeEquity(a.client, a.profile) },
    validateFinancialPlan: { desc: "驗證方案是否達成客戶目標", run: (a) => validateFinancialPlan(a.client, a.state) },
    solveSpendingAdjustment: { desc: "找出達標所需的生活費調整幅度（供客戶決定）", run: (a) => solveSpendingAdjustment(a.client, a.cost, a.alloc, a.extras) },
  };
  function checkDataCompleteness(client, hp, risks) {
    const blocking = [], requests = [];
    if (!client.age) blocking.push("年齡");
    if (!liquidOf(client)) blocking.push("金融資產（存款／基金／債券至少一項）");
    if (!client.finance.monthlyLiving) blocking.push("每月基本生活費");
    if (hp) {
      if (!hp.knownFieldCount && !hp.medicalHistory.length) requests.push("沒有任何健康數據：將只做財務與長壽情境，健康情境無法推估（請上傳健檢報告或匯入健康存摺）");
      for (const r of risks || []) for (const m of r.missingInformation) requests.push(`${r.riskCategory}：建議補充 ${m}`);
      for (const c of hp.confirmations) requests.push(`待確認：${c}`);
    }
    if (!client.family || !client.family.careCapacity) requests.push("家庭照顧人力（影響照護方式與費用）");
    return { blocking, requests: [...new Set(requests)], canProceed: !blocking.length };
  }
  function solveSpendingAdjustment(client, cost, alloc, extras, opts = {}) {
    const target = (client.goals && client.goals.successTarget) || 0.85, legacy = (client.goals && client.goals.legacyTarget) || 0;
    const ok = (k) => { const cf = calculateLifetimeCashflow(client, cost, alloc, { ...extras, livingFactor: k }, { econ: opts.econ }); const mc = runMonteCarloSimulation(client, cf, alloc, { ...(opts.mc || {}), sims: 300 }); return mc.successProb >= target && mc.p50End >= legacy; };
    if (ok(1)) return { factor: 1, monthlyLiving: client.finance.monthlyLiving };
    let lo = 0.5, hi = 1; if (!ok(lo)) return { factor: null, note: "生活費降到一半仍無法達標，需要調整保留財富目標" };
    for (let i = 0; i < 12; i++) { const m = (lo + hi) / 2; if (ok(m)) lo = m; else hi = m; }
    return { factor: +lo.toFixed(3), monthlyLiving: Math.floor(client.finance.monthlyLiving * lo / 1000) * 1000 };
  }

  function runAgent(input, opts = {}) {
    const maxIter = opts.maxIterations || 4;
    const log = [];
    const T0 = Date.now();
    const call = (tool, args, why, summarize) => {
      const t = Date.now();
      let out, err = null;
      try { out = TOOLS[tool].run(args); } catch (e) { err = e.message; }
      log.push({ step: log.length + 1, tool, why, ms: Date.now() - t, ok: !err, error: err, summary: err ? `錯誤：${err}` : (summarize ? summarize(out) : "完成") });
      if (err) throw new Error(`${tool} 失敗：${err}`);
      return out;
    };
    const note = (phase, text) => log.push({ step: log.length + 1, tool: null, phase, why: text, ok: true, summary: "" });
    const client = input.client;
    const S = { client, iterations: [], actions: [], status: "running" };

    note("Observe", `收到客戶資料：${client.age || "?"} 歲、金融資產 ${Math.round(liquidOf(client) / 1e4).toLocaleString()} 萬、健康文件 ${(input.docs || []).length} 份、手動健康數值 ${(input.manual || []).filter((m) => m.value !== "" && m.value != null).length} 項`);
    // ---- 健康資料（強制流程）
    const parsed = (input.docs || []).length ? call("parseHealthDocuments", { docs: input.docs }, "有上傳文件，先解析成結構化數值",
      (o) => `解析 ${o.parsedCount}/${o.documents.length} 份；辨識 ${o.documents.reduce((s, d) => s + (d.records || []).length, 0)} 筆數值、${o.documents.reduce((s, d) => s + (d.diagnoses || []).length, 0)} 筆病史` + (o.failed.length ? `；失敗：${o.failed.map((f) => f.name + "（" + f.error + "）").join("、")}` : "")) : { documents: [], failed: [] };
    S.parsed = parsed;
    S.profile = call("buildHealthProfile", { person: { age: client.age, sex: client.sex }, parsed: parsed.documents.filter((d) => !d.error), manual: input.manual, icope: input.icope, diagnoses: input.diagnoses, lifestyle: input.lifestyle, familyHistory: input.familyHistory },
      "合併所有來源建立健康輪廓", (o) => `已知 ${o.knownFieldCount} 項數值、${o.medicalHistory.length} 項病史；待確認 ${o.confirmations.length} 項`);
    S.risks = call("assessHealthRisks", { profile: S.profile }, "辨識健康風險因子", (o) => o.filter((r) => PRI[r.planningPriority] >= 2).map((r) => `${r.riskCategory}：${PRI_LABEL[r.planningPriority]}`).join("、") || "沒有達「中」以上的規劃風險");
    S.completeness = call("checkDataCompleteness", { client, profile: S.profile, risks: S.risks }, "確認資料是否足夠進行規劃", (o) => o.canProceed ? `可以進行；建議補充 ${o.requests.length} 項` : `缺少必要資料：${o.blocking.join("、")}`);
    if (!S.completeness.canProceed) { S.status = "blocked"; note("Stop", "必要的財務或年齡資料不足，無法試算——請補齊後重新執行"); S.log = log; return S; }

    // ---- 情境與費用
    S.scenarioSet = call("generateLifeScenarios", { profile: S.profile, risks: S.risks, client }, "依風險挑選要分析的人生情境",
      (o) => `選擇 ${o.selected.map((id) => id + " " + SC_NAME[id]).join("、")}；略過 ${o.skipped.map((x) => x.scenarioId).join("、") || "無"}`);
    S.costs = S.scenarioSet.scenarios.map((sc) => call("estimateHealthcareCosts", { scenario: sc, client, opts: input.costOpts }, `${sc.scenarioId} ${sc.scenarioName}：換算費用`,
      (o) => `健康相關支出（今日幣值）共 ${Math.round(o.totalHealthCostToday / 1e4).toLocaleString()} 萬` + (o.careYears ? `；照護 ${o.careYears} 年、每月約 ${Math.round((o.longTermCareCost + o.familyCareCost) / 1e4 * 10) / 10} 萬` : "")));
    let alloc = currentAllocation(client);
    const flows = (al, extras) => S.costs.map((c) => call("calculateLifetimeCashflow", { client, cost: c, alloc: al, extras }, `${c.scenarioId}：逐年現金流（報酬 ${(al.mu * 100).toFixed(1)}%）`,
      (o) => `資產${o.depletedAge ? `在 ${o.depletedAge} 歲耗盡` : `撐到 ${o.horizonAge} 歲，期末 ${Math.round(o.endLiquid / 1e4).toLocaleString()} 萬`}`));
    S.cashflows = flows(alloc, {});
    const planIdx = () => { let k = 0; S.cashflows.forEach((f, i) => { if (f.endLiquid < S.cashflows[k].endLiquid) k = i; }); return k; };
    let pi = planIdx();
    note("Plan", `以最吃緊的情境「${S.costs[pi].scenarioId} ${SC_NAME[S.costs[pi].scenarioId]}」作為規劃情境（期末資產最低）`);
    S.needsTrust = S.scenarioSet.scenarios.some((s) => s.financialManagementRequirement || ["D", "G"].includes(s.scenarioId));
    let extras = {};
    for (let it = 1; it <= maxIter; it++) {
      const cf = S.cashflows[pi], cost = S.costs[pi];
      const mc = call("runMonteCarloSimulation", { client, cashflow: cf, alloc, opts: { sims: 1000 } }, "用報酬隨機性檢查方案穩健度",
        (o) => `撐到 ${cf.horizonAge} 歲機率 ${Math.round(o.successProb * 100)}%；期末中位數 ${Math.round(o.p50End / 1e4).toLocaleString()} 萬`);
      const liq = call("evaluateLiquidity", { client, cashflow: cf, alloc }, "檢查近期現金準備", (o) => o.ok ? `現金 ${Math.round(o.cashReserve / 1e4)} 萬 ≥ 需求 ${Math.round(o.requirement / 1e4)} 萬` : `現金準備缺 ${Math.round(o.gap / 1e4)} 萬`);
      if (S.needsTrust && !S.trust) S.trust = call("planTrust", { client, profile: S.profile, cost, risks: S.risks }, "情境含失能後財產管理需求 → 試算安養信託（重用既有引擎）",
        (o) => `信託本金 ${Math.round(o.trustTotal / 1e4).toLocaleString()} 萬、每月撥付 ${Math.round(o.careMonthly / 1e4 * 10) / 10} 萬 × ${o.careYears} 年；撐滿機率 ${Math.round(o.successProb * 100)}%`);
      const v = call("validateFinancialPlan", { client, state: { cashflow: cf, mc, liquidity: liq, alloc, needsTrust: S.needsTrust, trust: S.trust } }, "驗證是否達成客戶目標",
        (o) => o.passed ? "全部通過" : `未通過：${o.checks.filter((c) => !c.ok).map((c) => c.label).join("；")}`);
      S.iterations.push({ iteration: it, alloc, extras: { ...extras }, cashflow: cf, mc, liquidity: liq, validation: v, scenarioId: cost.scenarioId });
      if (v.passed) { note("Done", `第 ${it} 輪方案通過驗證`); break; }
      // ---- Replan
      let acted = false;
      if (!S.actions.includes("allocation") && (v.failed.includes("liquidity") || v.failed.includes("suitability") || v.failed.includes("sustain") || v.failed.includes("legacy"))) {
        note("Replan", `未通過 ${v.failed.join("、")} → 依現金流重新配置資產（不超過 KYC 上限）`);
        alloc = call("optimizeAssetAllocation", { client, cashflow: cf }, "重新配置三桶", (o) => `現金 ${Math.round(o.weights.cash * 100)}%／收益 ${Math.round(o.weights.income * 100)}%／成長 ${Math.round(o.weights.growth * 100)}%，預期報酬 ${(o.mu * 100).toFixed(1)}%`);
        S.actions.push("allocation"); acted = true;
      } else if (!S.actions.includes("homeEquity") && (v.failed.includes("sustain") || v.failed.includes("legacy"))) {
        const he = call("evaluateHomeEquity", { client, profile: S.profile }, "金融資產不足，評估以自住房產補充現金流", (o) => o.available ? `安養房貸每月約 ${Math.round(o.monthly / 1e4 * 10) / 10} 萬、${o.years} 年` : `不可行：${o.reason}`);
        S.homeEquity = he; S.actions.push("homeEquity");
        if (he.available) { note("Replan", "把安養房貸撥款加入現金流後重算"); extras = { ...extras, homeEquity: he }; acted = true; }
      }
      if (!acted) {
        S.spending = call("solveSpendingAdjustment", { client, cost, alloc, extras }, "可用工具都已用上仍未達標 → 計算需要的生活費調整，交由客戶決定",
          (o) => o.factor ? `每月生活費需降到約 ${Math.round(o.monthlyLiving / 1e4 * 10) / 10} 萬（${Math.round(o.factor * 100)}%）` : o.note);
        note("Stop", "未達標：列出原因與待客戶確認事項，不強行產生合格結論");
        break;
      }
      S.cashflows = flows(alloc, extras);
      pi = planIdx();
    }
    const last = S.iterations[S.iterations.length - 1];
    S.final = last; S.alloc = alloc; S.extras = extras; S.planIndex = pi;
    S.status = last.validation.passed ? "passed" : "unmet";
    // ---- 產品與傳承（依需求觸發）
    const hasHealthCost = S.costs.some((c) => c.longTermCareCost > 0 || c.oneTimeMedicalCost > 0);
    if (hasHealthCost) {
      S.insGap = call("analyzeInsuranceGap", { client, profile: S.profile, costs: S.costs, cashflows: S.cashflows }, "情境有照護或重大疾病支出 → 檢查保障缺口",
        (o) => o.gaps.map((g) => g.need + (g.gapMonthly != null ? `每月缺 ${Math.round(g.gapMonthly / 1e4 * 10) / 10} 萬` : `一次缺 ${Math.round(g.gapLump / 1e4)} 萬`)).join("；"));
      S.insurance = call("searchInsuranceProducts", { client, profile: S.profile, gap: S.insGap }, "依年齡與核保限制找候選商品",
        (o) => `可考慮 ${o.candidates.filter((c) => c.eligible).length} 項、不適合 ${o.candidates.filter((c) => !c.eligible).length} 項`);
    } else note("Skip", "情境沒有照護或重大疾病支出 → 不做保險缺口分析（不強迫投保）");
    S.funds = call("searchFundProducts", { client, alloc }, "把配置金額對應到華南代銷基金", (o) => `收益型 ${o.income.length} 檔、成長型 ${o.growth.length} 檔`);
    S.estate = call("estimateEstate", { client, cashflow: S.cashflows[pi] }, "檢查傳承與遺產稅流動性（重用既有引擎）", (o) => `目前遺產稅約 ${Math.round(o.estateTaxNow / 1e4).toLocaleString()} 萬；規劃情境期末淨資產 ${Math.round(o.projectedEndEstate / 1e4).toLocaleString()} 萬`);
    S.recommendations = buildRecommendations(S);
    note("Report", "所有數字取自上方工具輸出，產生報告");
    S.log = log; S.elapsedMs = Date.now() - T0;
    return S;
  }

  // 每一項產品方案都標出它對應的風險／情境／缺口
  function buildRecommendations(S) {
    const out = [], c = S.client, cf = S.cashflows[S.planIndex];
    const add = (cat, name, why, trace, amount, extra = {}) => out.push({ cat, name, why, trace, amount, ...extra });
    add("流動性", "緊急與近期照護準備金（活存／定存）", `前 2 年預估缺口＋12 個月生活費`, ["evaluateLiquidity", cf.scenarioId], S.alloc.amounts.cash);
    if (S.funds.income.length) add("基金", "收益型基金：" + S.funds.income.map((f) => f.name).join("、"), "支應第 3–10 年的支出缺口", ["optimizeAssetAllocation", cf.scenarioId], S.alloc.amounts.income);
    if (S.funds.growth.length) add("基金", "成長型基金／ETF：" + S.funds.growth.map((f) => f.name).join("、"), `10 年後才用的資金對抗醫療通膨（上限依 KYC ${RISK_LABEL[(c.goals || {}).riskTolerance || 3]}）`, ["optimizeAssetAllocation"], S.alloc.amounts.growth);
    if (S.insurance) for (const k of S.insurance.candidates.filter((x) => x.eligible)) add("保險", k.product.name, `補 ${k.forGap} 缺口（${k.benefit || "依條款"}）；等待期 ${k.waitingDays || "依條款"} 天`, ["analyzeInsuranceGap", k.scenarioId].filter(Boolean), k.annualPremiumEstimate, { simulated: !!k.product.simulated, unit: "年繳（估）" });
    if (S.insurance && !S.insurance.candidates.some((x) => x.eligible)) add("保險", "不建議新投保", S.insurance.candidates.map((x) => x.reasons.join("、")).filter(Boolean)[0] || "核保條件不符", ["searchInsuranceProducts"], 0);
    if (S.trust) add("信託", "安養信託（可先簽預開型）", `${S.trust.urgency}；${S.trust.contractTrigger}`, ["planTrust", "E", "D"].filter((x) => x === "planTrust" || S.scenarioSet.selected.includes(x)), S.trust.trustTotal);
    if (S.homeEquity && S.homeEquity.available && S.extras.homeEquity) add("貸款", "安養房貸（以房養老）＋安養愉生傳承信託", S.homeEquity.caution, ["evaluateHomeEquity", "validateFinancialPlan"], S.homeEquity.monthly, { unit: "每月撥款" });
    const lifeSum = (c.finance.policies || []).filter((p) => p.type === "life").reduce((s, p) => s + (p.sum_assured || 0), 0);
    if (lifeSum) add("信託", "保險金信託", "既有壽險理賠金專款用於遺產稅與家人生活", ["estimateEstate"], lifeSum);
    if (S.estate && S.estate.estateTaxNow > 0 && !S.estate.liquidityForTax) add("傳承", "遺產稅稅源規劃（轉介會計師）", "期末流動資產＋壽險不足以繳遺產稅", ["estimateEstate"], S.estate.estateTaxNow);
    if (S.scenarioSet.selected.includes("E")) add("法律", "意定監護契約（轉介合作律師）", "認知退化情境：先指定未來監護人", ["R-COG", "E"], 0);
    return out;
  }

  /* =====================================================================
   * V6-1. 多模態文件辨識結果（Bedrock Vision）→ 驗證與標準化
   *   模型只負責「讀」；數值換算、單位、範圍、參考值檢查都在這裡由程式做。
   * ===================================================================== */
  const NUM = (x) => { if (x == null || x === "") return null; const m = String(x).replace(/,/g, "").match(/-?\d+(?:\.\d+)?/); return m ? +m[0] : null; };
  function parseRange(r) {
    if (!r) return null; const t = String(r).replace(/\s+/g, "");
    let m = t.match(/(\d+(?:\.\d+)?)[-~–～](\d+(?:\.\d+)?)/); if (m) return { lo: +m[1], hi: +m[2] };
    m = t.match(/^[<≦≤](\d+(?:\.\d+)?)/); if (m) return { lo: null, hi: +m[1] };
    m = t.match(/^[>≧≥](\d+(?:\.\d+)?)/); if (m) return { lo: +m[1], hi: null };
    return null;
  }
  // ext: recordHealthDocument 工具輸出；meta: {name, page, method}
  function fromExtraction(ext, meta = {}) {
    const name = meta.name || "文件", source = `${meta.method === "scan" ? "掃描 PDF" : "照片"}：${name}`;
    const out = { name, source, records: [], diagnoses: [], icope: {}, person: {}, lifestyle: {}, warnings: [], familyHistory: [], meds: [], doctorAdvice: [], pages: [], quality: [], extractionMethod: "bedrock_vision" };
    if (!ext || typeof ext !== "object") { out.error = "辨識結果格式錯誤"; return out; }
    if (ext.documentType === "unreadable") { out.error = "影像無法辨識（模糊、反光或不是健檢文件），請重新拍攝或手動輸入"; out.quality = ext.qualityIssues || []; return out; }
    const docDate = normDate(ext.examinationDate);
    const seen = new Map();
    for (const m of ext.measurements || []) {
      let key = FIELDS[m.fieldId] ? m.fieldId : fieldForName(m.fieldName || m.fieldId);
      const text = String(m.resultText != null ? m.resultText : m.value != null ? m.value : "");
      const page = m.page || meta.page || null, date = normDate(m.examinationDate) || docDate;
      if (key === "bp" || (/血壓/.test(m.fieldName || "") && /\d+\s*\/\s*\d+/.test(text))) {
        const bp = text.match(/(\d{2,3})\s*\/\s*(\d{2,3})/);
        if (bp) for (const [k, v] of [["systolicBP", bp[1]], ["diastolicBP", bp[2]]]) out.records.push(v6rec({ key: k, value: +v, unit: "mmHg", raw: text, date, source, excerpt: m.originalText || text, status: "parsed" }, { sourcePage: page, originalText: m.originalText || "", extractionMethod: "bedrock_vision" }));
        continue;
      }
      if (!key) { if (m.fieldName) out.warnings.push(`未對應的項目：${m.fieldName} ${text}`); continue; }
      if (key === "urineProtein") {
        const hit = PROTEIN.find(([re]) => re.test(text.trim()));
        out.records.push(v6rec({ key, value: hit ? hit[1] : null, unit: "級", raw: text, date, source, excerpt: m.originalText || text, status: hit ? "parsed" : "needs_confirm" }, { sourcePage: page, originalText: m.originalText || "", referenceRange: m.referenceRange || null, extractionMethod: "bedrock_vision" }));
        continue;
      }
      const legible = m.legible !== false;
      const raw = m.value != null ? +m.value : NUM(text);
      if (!legible || raw == null || !isFinite(raw)) {
        out.records.push(v6rec({ key, value: null, unit: m.unit || FIELDS[key].unit, raw: text || "（看不清楚）", date, source, excerpt: m.originalText || "", status: "illegible" }, { sourcePage: page, originalText: m.originalText || "", extractionMethod: "bedrock_vision", confirmationStatus: "missing" }));
        out.warnings.push(`${FIELDS[key].label}：看不清楚，未填入（請重新拍攝或手動輸入）`); continue;
      }
      const n = normalize(key, raw, m.unit || "");
      const rr = parseRange(m.referenceRange), flags = [];
      // 參考範圍防呆：數值剛好等於參考上下限、且結果欄文字沒有這個數字 → 可能抓到參考值
      if (rr && (raw === rr.lo || raw === rr.hi) && !String(text).includes(String(raw))) flags.push("數值等於參考範圍邊界，可能誤取參考值");
      if (m.referenceRange && String(m.referenceRange).replace(/\s/g, "") === String(text).replace(/\s/g, "")) flags.push("結果與參考範圍相同");
      const status = flags.length ? "needs_confirm" : n.status;
      const rec = v6rec({ key, value: n.value, unit: n.unit, raw: `${text}${m.unit ? " " + m.unit : ""}`, date, source, excerpt: (m.originalText || text).slice(0, 80), status },
        { originalValue: text, originalUnit: m.unit || null, referenceRange: m.referenceRange || null, sourcePage: page, originalText: m.originalText || "", abnormalFlag: m.abnormalFlag || null, extractionMethod: "bedrock_vision" });
      if (flags.length) out.warnings.push(`${FIELDS[key].label}：${flags.join("、")}`);
      if (n.status === "unit_unconfirmed") out.warnings.push(`${FIELDS[key].label}：單位「${m.unit || "未標示"}」無法確認，保留原值 ${text}，未納入分析`);
      if (n.status === "out_of_range") out.warnings.push(`${FIELDS[key].label} ${text} 超出合理範圍，請確認`);
      const k2 = key + "|" + (date || "");
      if (seen.has(k2)) { const prev = seen.get(k2); if (prev.value !== rec.value) { rec.status = "conflict"; rec.confirmationStatus = "conflicting"; out.warnings.push(`${FIELDS[key].label}：同一日期出現不同數值 ${prev.value} / ${rec.value}`); } else continue; }
      seen.set(k2, rec); out.records.push(rec);
    }
    const p = ext.person || {};
    if (p.age != null && NUM(p.age)) out.person.age = NUM(p.age);
    if (p.sex) out.person.sex = /男|M/i.test(p.sex) ? "M" : /女|F/i.test(p.sex) ? "F" : undefined;
    if (p.birthDate) out.person.birthDate = normDate(p.birthDate);
    for (const d of ext.diagnoses || []) { const w = DX_WORDS.find(([x]) => String(d.text || d).includes(x)); if (w) out.diagnoses.push({ code: w[1], label: DX_LABEL[w[1]], source, date: normDate(d.date) || docDate, excerpt: String(d.text || d).slice(0, 60) }); }
    for (const fh of ext.familyHistory || []) { const w = DX_WORDS.find(([x]) => String(fh).includes(x)); if (w && !out.familyHistory.includes(w[1])) out.familyHistory.push(w[1]); }
    const ls = ext.lifestyle || {};
    if (ls.smoking) out.lifestyle.smokingStatus = /已戒|former/i.test(ls.smoking) ? "former" : /無|否|never|不/i.test(ls.smoking) ? "never" : /有|是|current/i.test(ls.smoking) ? "current" : undefined;
    if (ls.exercise) out.lifestyle.exerciseStatus = /規律|regular/i.test(ls.exercise) ? "regular" : /偶爾|occasional/i.test(ls.exercise) ? "occasional" : /很少|無|rare/i.test(ls.exercise) ? "rare" : undefined;
    for (const k of Object.keys(ICOPE)) { const v = (ext.functional || {})[k]; if (v === "normal" || v === "concern") out.icope[k] = v; }
    out.meds = (ext.medications || []).map((m) => ({ name: String(m) }));
    out.doctorAdvice = (ext.doctorAdvice || []).map(String).slice(0, 10);
    out.quality = (ext.qualityIssues || []).map(String);
    out.warnings.push(...(ext.warnings || []).map(String).slice(0, 8));
    out.missingImportant = (ext.missingImportant || []).map(String);
    out.date = docDate;
    if (!docDate) out.warnings.push("找不到檢查日期，請補上（趨勢判讀需要日期）");
    if (!out.records.length && !out.diagnoses.length) out.error = "沒有辨識到任何健檢項目，請確認照片是否為健檢報告，或改用手動輸入";
    return out;
  }
  // 多頁（多張照片、掃描 PDF 每頁）合併成同一份文件；同欄位同日期取第一個可讀值，不同值標示衝突
  /* =====================================================================
   * V6-1b. 文字型 PDF 的 AI 語意理解（Bedrock，/api/assist task=health_semantic）與規則式結果合併
   *   - 規則式數值優先：AI 只補規則沒有的項目；同欄位同日期數值不同 → 標示衝突
   *   - 每一筆 AI 結果必須能在原文找到（originalText 回查），找不到就不採用
   *   - 認知篩檢警訊不能變成失智症／輕度認知障礙診斷；家人病史不能變成本人病史
   * ===================================================================== */
  const GNORM = (s) => String(s || "").normalize("NFKC").replace(/[\s\u3000，,。．.；;：:、（）()\[\]\/·・\-–—~～|｜"'「」]/g, "").toLowerCase();
  function groundedIn(fullNorm, orig) {
    const o = GNORM(orig); if (o.length < 3) return false;
    if (fullNorm.includes(o)) return true;
    // 容許模型截斷或跨行：前 12 字與後 8 字都要找得到
    return o.length >= 12 && fullNorm.includes(o.slice(0, 12)) && fullNorm.includes(o.slice(-8));
  }
  function applySemantic(doc, ext, fullText) {
    const out = { ...doc, records: [...(doc.records || [])], diagnoses: [...(doc.diagnoses || [])], icope: { ...(doc.icope || {}) }, icopeDetail: { ...(doc.icopeDetail || {}) },
      lifestyle: { ...(doc.lifestyle || {}) }, warnings: [...(doc.warnings || [])], familyHistory: [...(doc.familyHistory || [])], familyHistoryDetail: [...(doc.familyHistoryDetail || [])],
      meds: [...(doc.meds || [])], findings: [...(doc.findings || [])], functionalNotes: [...(doc.functionalNotes || [])], doctorAdvice: [...(doc.doctorAdvice || [])], falls: doc.falls || null };
    const stat = { added: 0, confirmedRule: 0, rejected: [], conflicts: 0, notStated: [] };
    out.aiSemantic = stat;
    if (!ext || typeof ext !== "object") return out;
    const full = GNORM(normalizeExtractedText(fullText || "")), src = doc.source || doc.name, date = doc.date || normDate(ext.examinationDate);
    const AI = { extractionMethod: "bedrock_text", confirmationStatus: "unconfirmed" };
    const ok = (o, what) => { if (groundedIn(full, o)) return true; stat.rejected.push(`${what}「${String(o || "").slice(0, 30)}」`); return false; };
    // 病史
    for (const d of ext.diagnoses || []) {
      const codes = dxFromText(String(d.condition || "")); if (!codes.length) continue;
      if (d.status !== "confirmed") {
        if (d.status === "screening_concern" || d.status === "suspected") out.warnings.push(`AI：「${String(d.originalText || d.condition).slice(0, 40)}」為${d.status === "suspected" ? "疑似" : "篩檢警訊"}，未列為確定病史`);
        continue;
      }
      if (KIN.test(String(d.condition)) || KIN.test(String(d.originalText || "").slice(0, 4))) continue;
      if (!ok(d.originalText, "病史")) continue;
      for (const code of codes) {
        if (["dementia", "mci"].includes(code) && /(篩檢|尚未確診|不等於|疑似|警訊|複評|評估)/.test(String(d.originalText))) { out.warnings.push(`AI 回報的「${String(d.originalText).slice(0, 30)}」屬篩檢結果，未列為失智或認知障礙診斷`); continue; }
        const prev = out.diagnoses.find((x) => x.code === code);
        if (prev) { prev.aiConfirmed = true; stat.confirmedRule++; continue; }
        out.diagnoses.push({ code, label: DX_LABEL[code], source: src, date, excerpt: String(d.originalText).slice(0, 60), sourcePage: d.page || null, durationText: d.durationText || null, ...AI }); stat.added++;
      }
    }
    // 家族史
    for (const f of ext.familyHistory || []) {
      if (!ok(f.originalText, "家族史")) continue;
      for (const code of dxFromText(String(f.condition || "") + String(f.originalText || ""))) {
        if (out.familyHistoryDetail.some((x) => x.code === code && (x.relation || "") === (f.relation || x.relation || ""))) { stat.confirmedRule++; continue; }
        if (!out.familyHistory.includes(code)) out.familyHistory.push(code);
        out.familyHistoryDetail.push({ code, label: DX_LABEL[code], relation: f.relation || null, originalText: String(f.originalText).slice(0, 60), sourcePage: f.page || null, ...AI }); stat.added++;
      }
    }
    // 用藥
    for (const m of ext.medications || []) {
      if (!m.name || !ok(m.originalText || m.name, "用藥")) continue;
      if (out.meds.some((x) => String(x.name || "").toLowerCase() === String(m.name).toLowerCase())) { stat.confirmedRule++; continue; }
      out.meds.push({ name: String(m.name), detail: [m.name, m.dose, m.frequency].filter(Boolean).join(" "), originalText: String(m.originalText || "").slice(0, 80), sourcePage: m.page || null, ...AI }); stat.added++;
    }
    // ICOPE、ADL／IADL、跌倒
    for (const f of ext.functional || []) {
      if (!f.domain || f.result === "unknown" || /(未明確|未判定|無法判斷|未註明)/.test(String(f.detail || "")) || !ok(f.originalText, "功能評估")) continue;
      if (ICOPE[f.domain]) {
        if (out.icope[f.domain]) { if (out.icope[f.domain] !== f.result) { out.warnings.push(`ICOPE ${ICOPE[f.domain]}：規則判讀「${out.icope[f.domain] === "concern" ? "有疑慮" : "正常"}」與 AI 判讀不同，請確認（第 ${f.page || "?"} 頁）`); stat.conflicts++; } else stat.confirmedRule++; continue; }
        out.icope[f.domain] = f.result; out.icopeDetail[f.domain] = { result: f.result, resultText: f.detail || "", originalText: String(f.originalText).slice(0, 80), sourcePage: f.page || null, ...AI }; stat.added++;
      } else if (f.domain === "falls") {
        if (out.falls) { stat.confirmedRule++; continue; }
        out.falls = { hasFall: f.result === "concern", text: String(f.detail || f.originalText).slice(0, 60), sourcePage: f.page || null, ...AI }; stat.added++;
      } else {
        const dom = f.domain.toUpperCase();
        if (out.functionalNotes.some((x) => x.domain === dom)) { stat.confirmedRule++; continue; }
        out.functionalNotes.push({ domain: dom, text: String(f.detail || f.originalText).slice(0, 80), concern: f.result === "concern", sourcePage: f.page || null, ...AI }); stat.added++;
      }
    }
    // 生活習慣（只補空白）
    const ls = ext.lifestyle || {};
    if (ls.originalText ? groundedIn(full, ls.originalText) : false) {
      if (ls.smoking && ls.smoking !== "unknown" && !out.lifestyle.smokingStatus) { out.lifestyle.smokingStatus = ls.smoking; stat.added++; }
      if (ls.exercise && ls.exercise !== "unknown" && !out.lifestyle.exerciseStatus) { out.lifestyle.exerciseStatus = ls.exercise; stat.added++; }
    }
    // 影像
    for (const im of ext.imaging || []) {
      if (!ok(im.originalText, "影像")) continue;
      const ex = String(im.exam || "").replace(/\s+/g, "");
      if (out.findings.some((x) => GNORM(x.exam).slice(0, 3) === GNORM(ex).slice(0, 3) || GNORM(x.text).includes(GNORM(im.finding).slice(0, 6)))) { stat.confirmedRule++; continue; }
      out.findings.push({ exam: ex, text: String(im.finding || "").slice(0, 80), abnormal: !!im.abnormal, abnormalText: im.abnormal ? String(im.finding).slice(0, 40) : "", sourcePage: im.page || null, ...AI }); stat.added++;
    }
    // 追蹤建議（規則沒抓到才用）
    if (!out.doctorAdvice.length) for (const a of (ext.doctorAdvice || []).slice(0, 8)) if (a.text && groundedIn(full, String(a.text).slice(0, 16))) { out.doctorAdvice.push({ timeframe: a.timeframe || null, text: String(a.text).slice(0, 100), sourcePage: a.page || null, ...AI }); stat.added++; }
    // 數值（含歷年）：規則式優先；AI 只補缺，同欄位同日不同值 → 衝突
    for (const m of ext.measurements || []) {
      let key = FIELDS[m.fieldId] ? m.fieldId : fieldForName(m.fieldName || m.fieldId);
      const text = String(m.resultText != null ? m.resultText : m.value != null ? m.value : "");
      if (!key || !ok(m.originalText, "數值")) continue;
      const d = normDate(m.examinationDate) || (m.isCurrentExam ? date : null); if (!d) continue;
      if (m.isCurrentExam === false && d === date) continue; // 歷年欄位不得當成本次
      const pairs = key === "bp" || /\d{2,3}\s*\/\s*\d{2,3}/.test(text) && /血壓|bp/i.test(String(m.fieldName) + key) ? (text.match(/(\d{2,3})\s*\/\s*(\d{2,3})/) || []).slice(1).map((v, i) => [i ? "diastolicBP" : "systolicBP", v, "mmHg"]) : null;
      const items = pairs && pairs.length ? pairs : key === "bp" ? [] : [[key, key === "urineProtein" ? proteinGrade(text) : (m.value != null ? +m.value : NUM(text)), key === "urineProtein" ? "級" : m.unit || ""]];
      for (const [k, raw, unit] of items) {
        if (raw == null || !isFinite(+raw)) continue;
        const n = k === "urineProtein" ? { value: +raw, unit: "級", status: "parsed" } : normalize(k, raw, unit);
        const prev = out.records.find((r) => r.key === k && r.date === d);
        if (prev && prev.value != null && Math.abs(prev.value - n.value) < 1e-6) { stat.confirmedRule++; continue; } // 與規則式（已在原文）一致
        const token = k === "urineProtein" ? (text.match(/trace|微量|陰性|negative|±|[1-4]\s*\+|\+{1,4}|陽性|positive/i) || [text])[0] : String(raw);
        if (!GNORM(m.originalText).includes(GNORM(token))) { stat.rejected.push(`數值「${FIELDS[k].label} ${raw}」原文片段沒有這個值`); continue; }
        if (prev && ["unit_unconfirmed", "out_of_range", "needs_confirm"].includes(prev.status) && ["parsed", "converted"].includes(n.status)) {
          out.records.splice(out.records.indexOf(prev), 1);
          out.warnings.push(`${FIELDS[k].label}：文件解析讀到「${prev.originalValue}」有疑義，改用 AI 依原文讀取的 ${raw}，請確認`);
          out.warnings = out.warnings.filter((w) => !(w.startsWith(FIELDS[k].label) && /單位不明|超出合理範圍/.test(w)));
        } else if (prev) { if (prev.value != null && Math.abs(prev.value - n.value) > 1e-6 && n.status !== "unit_unconfirmed") { out.warnings.push(`${FIELDS[k].label}（${d}）：文件解析 ${prev.originalValue} 與 AI 讀取 ${raw} 不同，請確認`); stat.conflicts++; } else stat.confirmedRule++; continue; }
        out.records.push(v6rec({ key: k, value: n.value, unit: n.unit, raw: `${text}${unit && k !== "urineProtein" ? " " + unit : ""}`, date: d, source: src, excerpt: String(m.originalText).slice(0, 80), status: n.status },
          { originalValue: text, originalUnit: unit || null, sourceDocument: src, sourcePage: m.page || null, originalText: String(m.originalText).slice(0, 80), ...AI }));
        out.records[out.records.length - 1].historical = d !== date;
        stat.added++;
      }
    }
    stat.notStated = (ext.notStated || []).map(String).slice(0, 10);
    if (stat.rejected.length) out.warnings.push(`AI 有 ${stat.rejected.length} 筆結果在原文找不到，未採用：${stat.rejected.slice(0, 4).join("、")}`);
    if (out.error && (out.records.length || out.diagnoses.length)) delete out.error;
    return out;
  }

  function mergeHealthDocuments(parts, name) {
    const ok = parts.filter((p) => p && !p.error);
    const out = { name, source: (ok[0] || parts[0] || {}).source || name, records: [], diagnoses: [], icope: {}, person: {}, lifestyle: {}, warnings: [], familyHistory: [], meds: [], doctorAdvice: [], quality: [], pages: parts.length, extractionMethod: "bedrock_vision" };
    const byKey = new Map();
    for (const p of ok) {
      for (const r of p.records) {
        const k = r.key + "|" + (r.date || "");
        const prev = byKey.get(k);
        if (!prev || (prev.value == null && r.value != null)) { byKey.set(k, r); continue; }
        if (r.value != null && prev.value !== r.value) { prev.status = "conflict"; prev.confirmationStatus = "conflicting"; out.warnings.push(`${(FIELDS[r.key] || {}).label}：第 ${prev.sourcePage || "?"} 頁 ${prev.value} 與第 ${r.sourcePage || "?"} 頁 ${r.value} 不同`); }
      }
      for (const d of p.diagnoses) if (!out.diagnoses.some((x) => x.code === d.code)) out.diagnoses.push(d);
      Object.assign(out.icope, p.icope); Object.assign(out.person, Object.fromEntries(Object.entries(p.person).filter(([, v]) => v != null)));
      Object.assign(out.lifestyle, Object.fromEntries(Object.entries(p.lifestyle).filter(([, v]) => v)));
      out.familyHistory.push(...p.familyHistory.filter((x) => !out.familyHistory.includes(x)));
      out.meds.push(...p.meds); out.doctorAdvice.push(...p.doctorAdvice); out.quality.push(...p.quality); out.warnings.push(...p.warnings);
    }
    out.records = [...byKey.values()];
    out.warnings = [...new Set(out.warnings)].filter((w) => !(ok.some((p) => p.date) && /找不到檢查日期/.test(w)));
    const failed = parts.filter((p) => p && p.error);
    if (failed.length) out.warnings.push(`${failed.length} 頁無法辨識：${failed.map((f) => f.error).join("；").slice(0, 160)}`);
    if (!out.records.length && !out.diagnoses.length) out.error = failed.length ? failed[0].error : "沒有辨識到任何健檢項目";
    return out;
  }

  /* =====================================================================
   * V6-2. 健康歷史趨勢（只描述變化，不推論疾病進展）
   * ===================================================================== */
  const THRESH = { systolicBP: [130, 140], diastolicBP: [85, 90], fastingGlucose: [100, 126], hba1c: [5.7, 6.5], ldl: [130, 160], triglycerides: [150, 200], bmi: [24, 27], waistCircumference: [90, 102], uricAcid: [7, 9], alt: [40, 80] };
  function analyzeHealthTrends(hp) {
    const items = [];
    for (const [k, f] of Object.entries(hp.fields || {})) {
      if (!f || !f.history) continue;
      const pts = f.history.filter((h) => h.date && h.value != null);
      const byDate = new Map(); for (const h of pts) byDate.set(h.date, h);
      const ser = [...byDate.values()].sort((a, b) => a.date.localeCompare(b.date));
      if (ser.length < 2) continue;
      const a = ser[0], b = ser[ser.length - 1], change = +(b.value - a.value).toFixed(2), pctChg = a.value ? +((b.value - a.value) / a.value * 100).toFixed(1) : null;
      const th = THRESH[k], crossed = [];
      if (th) for (const x of th) { if (a.value < x && b.value >= x) crossed.push(`由 ${x} 以下升到 ${x} 以上`); if (a.value >= x && b.value < x) crossed.push(`由 ${x} 以上降到 ${x} 以下`); }
      if (k === "egfr" && a.value >= 60 && b.value < 60) crossed.push("由 60 以上降到 60 以下");
      const worse = k === "egfr" || k === "hdl" ? change < 0 : change > 0;
      const material = Math.abs(pctChg || 0) >= 5 || crossed.length;
      items.push({ fieldId: k, label: FIELDS[k] ? FIELDS[k].label : k, unit: FIELDS[k] ? FIELDS[k].unit : "", points: ser, from: a.value, to: b.value, fromDate: a.date, toDate: b.date, change, changePct: pctChg,
        direction: change === 0 ? "持平" : change > 0 ? "上升" : "下降", crossedThresholds: crossed, needsFollowUp: !!(material && worse), dataPoints: ser.length,
        note: ser.length < 3 ? "只有兩個時間點，只能描述變化，不足以判斷疾病進展" : "多個時間點，仍需醫師判讀" });
    }
    const follow = items.filter((x) => x.needsFollowUp);
    return { items, followUp: follow.map((x) => `${x.label} ${x.from}→${x.to}${x.crossedThresholds.length ? "（" + x.crossedThresholds.join("、") + "）" : ""}`),
      fieldsWithHistory: items.length, limitation: "趨勢只描述檢驗數值變化，不構成醫療診斷；兩次檢查不足以推論疾病進展" };
  }

  /* =====================================================================
   * V6-3. Missing Information Engine：已知／缺少／矛盾／影響範圍
   *   不詢問文件中已存在的資訊；非必要缺漏不阻擋分析。
   * ===================================================================== */
  function detectMissingInformation(input, hp) {
    const c = input.client || {}, f = c.finance || {}, fam = c.family || {}, g = c.goals || {}, prov = input.provided || {};
    const items = [], have = [];
    const add = (id, category, question, impact, status = "missing") => items.push({ id, category, question, impact, status });
    const fields = (hp && hp.fields) || {};
    const fin = (f.deposits || 0) + (f.funds || 0) + (f.bonds || 0);
    if (!c.age) add("age", "基本", "請提供年齡（或出生日期）", "blocking"); else have.push("年齡");
    if (!c.sex) add("sex", "基本", "請提供性別（eGFR、HDL 與腰圍判讀需要）", "health");
    if (!fin) add("financialAssets", "財務", "請提供金融資產（存款、基金、債券約多少）", "blocking"); else have.push("金融資產");
    if (!f.monthlyLiving) add("monthlyLiving", "財務", "每月基本生活費大約多少？", "blocking"); else have.push("每月生活費");
    if (prov.monthlyIncome === false) add("monthlyIncome", "財務", "每月退休金或其他固定收入是多少（沒有請填 0）？", "financial");
    if (prov.liabilities === false) add("liabilities", "財務", "是否有房貸或其他負債？", "financial");
    if (prov.policies === false) add("policies", "保險", "現有保單有哪些？（醫療險、長照險、壽險的保額與給付條件）", "suitability");
    const pol = f.policies || [];
    for (const p of pol) if (p.type === "ltc" && !claimCounts(p)) add("ltcPolicyConfirm", "保險", `長照險每月給付 ${Math.round((p.monthly_benefit || 0) / 1e4)} 萬是否已確認給付條件？目前狀態「${CLAIM_LABEL[claimState(p)]}」，未確認前不計入`, "financial", "unconfirmed");
    for (const p of pol) if (p.type === "medical" && !claimCounts(p)) add("medicalPolicyConfirm", "保險", `醫療險一次給付 ${Math.round((p.lump_sum || 0) / 1e4)} 萬：條款是否涵蓋重大疾病住院／手術？目前狀態「${CLAIM_LABEL[claimState(p)]}」，未確認前不抵扣`, "financial", "unconfirmed");
    if (prov.kyc === false) add("kyc", "適合度", "請確認正式 KYC 風險等級（目前為預設值，商品適合度僅能列待確認）", "suitability", "unconfirmed");
    if (prov.careCapacity === false) add("careCapacity", "家庭", "家中是否有人能協助照護（足夠／有限／沒有）？", "financial");
    if (prov.carePreference === false) add("carePreference", "家庭", "未來若需照護，偏好居家還是機構？", "financial");
    if (prov.legacyTarget === false) add("legacyTarget", "傳承", "希望保留多少資產給家人（傳承目標）？", "later");
    // 健康
    const hk = (k) => fields[k] && fields[k].value != null;
    if (!hk("systolicBP")) add("bp", "健康", "最近一次血壓量測值？", "health"); else have.push("血壓");
    if (!hk("fastingGlucose") && !hk("hba1c")) add("glucose", "健康", "空腹血糖或糖化血色素（HbA1c）？", "health"); else have.push("血糖");
    if (!hk("ldl") && !hk("totalCholesterol")) add("lipid", "健康", "血脂（LDL 或總膽固醇）？", "health"); else have.push("血脂");
    if (!hk("egfr") && !hk("creatinine")) add("kidney", "健康", "腎功能（肌酸酐或 eGFR）？", "health"); else have.push("腎功能");
    const age = c.age || (hp && hp.person && hp.person.age) || 0;
    const ic = (hp && hp.icope) || input.icope || {};
    if (age >= 65) for (const k of ["cognition", "mobility"]) if (!ic[k] || ic[k] === "unknown") add("icope_" + k, "功能評估", `65 歲以上：請補 ICOPE「${ICOPE[k]}」評估（一般血液健檢無法判斷${ICOPE[k]}功能）`, "health");
    for (const [k, v] of Object.entries(fields)) if (v && v.status === "conflict") add("conflict_" + k, "健康", `${v.label} 有不同來源數值，請確認哪一個正確`, "health", "conflicting");
    for (const r of (hp && hp.pendingRecords) || []) add("pending_" + r.key, "健康", `${(FIELDS[r.key] || {}).label || r.key}「${r.raw}」單位不明或看不清楚，請確認`, "health", "unconfirmed");
    const unconf = Object.values(fields).filter((v) => v && v.requiresReview && v.status === "manual");
    if (unconf.length) add("confirmAutofill", "健康", `有 ${unconf.length} 項由文件自動擷取的數值尚未確認（${unconf.slice(0, 4).map((v) => v.label).join("、")}${unconf.length > 4 ? "…" : ""}）`, "health", "unconfirmed");
    const blocking = items.filter((x) => x.impact === "blocking");
    return { have, items, blocking: blocking.map((x) => x.question), canProceed: !blocking.length,
      canContinue: blocking.length ? "缺少必要資料：暫停規劃" : items.length ? "可以繼續；其他缺漏以明確標示的假設處理並列入待確認" : "資料完整",
      byImpact: { blocking: blocking.length, financial: items.filter((x) => x.impact === "financial").length, suitability: items.filter((x) => x.impact === "suitability").length, health: items.filter((x) => x.impact === "health").length, later: items.filter((x) => x.impact === "later").length } };
  }

  /* =====================================================================
   * V6-4. 分類通膨下的未來成本（生活費、醫療、長照分開成長）
   * ===================================================================== */
  function projectCostGrowth(client, econ, opts = {}) {
    const E = econOf(null, econ), age0 = client.age || 65;
    const living0 = opts.monthlyLiving != null ? opts.monthlyLiving : (client.finance || {}).monthlyLiving || 0;
    const care0 = opts.careMonthly || 0, med0 = opts.medicalMonthly || 0;
    const ages = opts.ages || [age0, age0 + 10, age0 + 20, age0 + 30];
    const rows = ages.map((a) => { const t = a - age0; const living = living0 * Math.pow(1 + E.livingInflation, t), care = care0 * Math.pow(1 + E.ltcInflation, t), med = med0 * Math.pow(1 + E.medicalInflation, t);
      return { age: a, years: t, livingMonthly: Math.round(living), medicalMonthly: Math.round(med), careMonthlyIfNeeded: Math.round(care), totalIfCare: Math.round(living + med + care), livingReal: Math.round(living0) }; });
    return { economicScenario: E.id, rates: { living: E.livingInflation, medical: E.medicalInflation, ltc: E.ltcInflation }, base: { livingMonthly: living0, medicalMonthly: med0, careMonthly: care0 }, rows,
      formula: "未來每月金額 = 今日金額 × (1 + 該類成本年增率)^經過年數；長照費只在照護情境發生的年度才計入現金流",
      note: "示範情境，不是官方預測；長照費代表「若該年齡發生相同照護需求」時的成本" };
  }

  const api = { applySemantic, groundedIn, FIELDS, ICOPE, ICD, DX_LABEL, COSTS, SC_NAME, BUCKET, GROWTH_CAP, RISK_LABEL, PRI, PRI_LABEL, SIM_PRODUCTS, TOOLS,
    parseHealthText, normalizeExtractedText, parseNhiJson, parseNhiXml, parseHealthDocuments, buildHealthProfile, assessHealthRisks, generateLifeScenarios, estimateHealthcareCosts,
    currentAllocation, calculateLifetimeCashflow, runMonteCarloSimulation, optimizeAssetAllocation, evaluateLiquidity, analyzeInsuranceGap, searchInsuranceProducts,
    searchFundProducts, planTrust, estimateEstate, evaluateHomeEquity, validateFinancialPlan, checkDataCompleteness, solveSpendingAdjustment, runAgent, liquidOf, costTable, toLegacyClient, makeScenario, portfolioStats,
    stripRanges, v6rec, fromExtraction, mergeHealthDocuments, analyzeHealthTrends, detectMissingInformation, projectCostGrowth, econOf, crashReturn, normalize, THRESH,
    claimState, claimCounts, medCovers, CLAIM_STATES, CLAIM_LABEL };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBHealth = api;
})(typeof window !== "undefined" ? window : globalThis);
