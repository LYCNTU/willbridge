/* WillBridge 建檔與文件 Agent（瀏覽器版）
   - 讀文件：文字格式的對帳單、庫存明細、保單明細、稅單由本檔解析；圖片與 PDF 交給 /api/extract（Amazon Bedrock）
   - 建檔：合併、換匯、交叉檢查，找出缺少的資訊並提問
   - 法遵：開辦檢核表、意思能力提醒、保單態樣
   - 產出：客戶方案說明、信託指示書草稿、開辦檢核表、律師與會計師轉介摘要
   所有範例資料皆為虛構。依賴 engine.js（window.WB）。 */
(function (root) {
  "use strict";
  const WB = root.WB;

  /* ---------- 範例文件（虛構） ---------- */
  const SAMPLES = [
    { name: "存款對帳單.txt", text:
`華南銀行 綜合對帳單（範例，虛構資料）
戶名：林ＯＯ　對帳期間：2026/11/01–2026/11/30
【存款】
臺幣活期存款　　　餘額 NT$ 8,500,000
臺幣定期存款　　　餘額 NT$ 21,500,000
存款合計　　　　　NT$ 30,000,000` },
    { name: "基金庫存明細.txt", text:
`基金庫存明細（範例，虛構資料）　資料日期：2026/11/30
基金名稱 | 單位數 | 參考淨值 | 參考市值(NT$)
全球股票基金A | 1,200,000 | 25.00 | 30,000,000
亞太收益基金B | 1,000,000 | 18.00 | 18,000,000
科技成長基金C | 400,000 | 30.00 | 12,000,000` },
    { name: "海外債券庫存.txt", text:
`海外債券庫存明細（範例，虛構資料）　資料日期：2026/11/30
參考匯率 USD/TWD 32.00
債券名稱 | 面額(USD) | 參考價格 | 參考市值(USD)
美國公債 2034 | 300,000 | 98.50 | 295,500
投資級公司債X 2031 | 329,500 | 100.00 | 329,500` },
    { name: "保單明細表.txt", text:
`保單明細表（範例，虛構資料）
保單名稱：定期壽險
保險金額：NT$ 30,000,000
繳費方式：年繳
契約生效日：2012-03-01
被保險人投保年齡：46
累計已繳保費：NT$ 6,000,000
身故受益人：長子、長女
---
保單名稱：投資型保單
保險金額：NT$ 8,000,000
繳費方式：躉繳
契約生效日：2025-10-01
被保險人投保年齡：59
累計已繳保費：NT$ 8,000,000
身故受益人：配偶` },
    { name: "房屋稅地價稅單.txt", text:
`115年房屋稅／地價稅繳款書（範例，虛構資料）
坐落：臺北市ＯＯ區ＯＯ路
房屋評定現值：NT$ 8,000,000
土地公告現值（持分）：NT$ 37,000,000` },
  ];

  /* ---------- 工具 ---------- */
  const num = (s) => Number(String(s).replace(/[^\d.\-]/g, ""));
  const fmt = (x) => Math.round(x).toLocaleString("en-US");
  const wan = (x) => `${Math.round(x / 1e4).toLocaleString()} 萬`;
  const near = (a, b, tol = 1) => Math.abs(a - b) <= tol;

  /* ---------- 1. 讀文件 ---------- */
  function parseDoc(name, text) {
    const t = text.replace(/\r/g, "");
    const out = { name, type: "unknown", items: [], policies: [], taxable_real_estate: 0, checks: [], warnings: [] };
    if (/保單名稱：/.test(t)) {
      out.type = "policy";
      t.split(/\n-{3,}\n/).forEach((blk, i) => {
        const g = (k) => { const m = blk.match(new RegExp(k + "：\\s*(.+)")); return m ? m[1].trim() : ""; };
        const p = { id: `P${i + 1}`, name: g("保單名稱"), sum_assured: num(g("保險金額")), premium_paid: num(g("累計已繳保費")),
          single_premium: /躉繳/.test(g("繳費方式")), issue_date: g("契約生效日"), insured_age_at_issue: num(g("被保險人投保年齡")),
          ill_at_issue: false, financed_by_loan: false, beneficiaries: g("身故受益人").split(/[、,，]/).map((s) => s.trim()).filter(Boolean) };
        if (!p.name || !p.sum_assured) { out.warnings.push(`第 ${i + 1} 張保單缺少名稱或保額，已略過`); return; }
        if (!/^\d{4}-\d{2}-\d{2}$/.test(p.issue_date)) out.warnings.push(`「${p.name}」的生效日格式無法辨識`);
        if (!p.beneficiaries.length) out.warnings.push(`「${p.name}」未載明身故受益人，保險金可能併入遺產`);
        out.policies.push(p);
      });
      out.checks.push(`找到 ${out.policies.length} 張保單；投保時健康狀況文件未載明，先視為「否」，請理專確認`);
    } else if (/房屋評定現值|公告現值/.test(t)) {
      out.type = "tax";
      const h = t.match(/房屋評定現值：\s*NT\$\s*([\d,]+)/), l = t.match(/公告現值[^：]*：\s*NT\$\s*([\d,]+)/);
      out.taxable_real_estate = (h ? num(h[1]) : 0) + (l ? num(l[1]) : 0);
      out.checks.push(`不動產課稅價值 ${fmt(out.taxable_real_estate)} 元（房屋評定現值＋土地公告現值）；稅單沒有市價，需向理專確認`);
    } else if (/基金名稱\s*\|/.test(t)) {
      out.type = "fund";
      t.split("\n").filter((l) => l.includes("|") && !/基金名稱/.test(l)).forEach((l) => {
        const [n, units, nav, mv] = l.split("|").map((s) => s.trim());
        const v = num(mv);
        if (!n || !(v > 0)) { out.warnings.push(`無法辨識這一列：${l}`); return; }
        if (!near(num(units) * num(nav), v, Math.max(1, v * 0.001))) out.warnings.push(`「${n}」單位數 × 淨值與市值不符，請確認`);
        out.items.push({ name: n, kind: "fund", market_value: v, taxable_value: v });
      });
      out.checks.push(`找到 ${out.items.length} 檔基金，合計 ${fmt(out.items.reduce((s, x) => s + x.market_value, 0))} 元；單位數 × 淨值已逐檔核對`);
    } else if (/債券名稱\s*\|/.test(t)) {
      out.type = "bond";
      const fx = t.match(/USD\/TWD\s*([\d.]+)/);
      const rate = fx ? num(fx[1]) : null;
      if (!rate) out.warnings.push("文件沒有匯率，無法換算臺幣");
      let usd = 0;
      t.split("\n").filter((l) => l.includes("|") && !/債券名稱/.test(l)).forEach((l) => {
        const [n, face, price, mv] = l.split("|").map((s) => s.trim());
        const v = num(mv);
        if (!near(num(face) * num(price) / 100, v, 1)) out.warnings.push(`「${n}」面額 × 價格與市值不符，請確認`);
        usd += v;
        if (rate) out.items.push({ name: n, kind: "foreign_bond", market_value: Math.round(v * rate), taxable_value: Math.round(v * rate) });
      });
      out.checks.push(`找到 ${out.items.length} 檔債券，合計 USD ${fmt(usd)}` + (rate ? `，依文件匯率 ${rate} 換算 ${fmt(usd * rate)} 元` : ""));
    } else if (/餘額\s*NT\$/.test(t)) {
      out.type = "deposit";
      t.split("\n").filter((l) => /存款/.test(l) && /餘額\s*NT\$/.test(l)).forEach((l) => {
        const m = l.match(/^(.+?)\s+餘額\s*NT\$\s*([\d,]+)/);
        if (m) out.items.push({ name: m[1].replace(/[\s　]+$/, ""), kind: "deposit", market_value: num(m[2]), taxable_value: num(m[2]) });
      });
      const sum = out.items.reduce((s, x) => s + x.market_value, 0);
      const tot = t.match(/合計\s*NT\$\s*([\d,]+)/);
      if (tot) out.checks.push(near(num(tot[1]), sum) ? `找到 ${out.items.length} 個帳戶，加總 ${fmt(sum)} 元，與對帳單合計一致` : `帳戶加總 ${fmt(sum)} 元與對帳單合計 ${tot[1]} 元不一致`);
      else out.checks.push(`找到 ${out.items.length} 個帳戶，加總 ${fmt(sum)} 元`);
      if (tot && !near(num(tot[1]), sum)) out.warnings.push("存款加總與合計不一致");
    }
    if (out.type === "unknown") out.warnings.push("看不出這是哪一種文件。文字檔請用範例格式；圖片或 PDF 需連上 Bedrock 由 AI 讀取");
    return out;
  }

  /* ---------- 2. 建檔與找缺口 ---------- */
  function buildProfile(docs) {
    const assets = [], policies = [];
    let reTaxable = 0, i = 0;
    const seen = new Set(), notes = [];
    for (const d of docs) {
      for (const it of d.items) {
        const key = `${it.kind}|${it.name}|${it.market_value}`;
        if (seen.has(key)) { notes.push(`「${it.name}」在兩份文件中重複出現，只計一次`); continue; }
        seen.add(key); i += 1;
        assets.push({ id: `D${i}`, institution: "華南銀行", in_trust: false, liquid: true, ...it });
      }
      d.policies.forEach((p) => policies.push({ ...p, id: `P${policies.length + 1}` }));
      reTaxable += d.taxable_real_estate || 0;
    }
    return { assets, policies, reTaxable, notes };
  }
  function questions(profile) {
    const q = [];
    if (profile.reTaxable > 0) q.push({ key: "re_market", label: "自住不動產的市價大約多少？（萬）", type: "money", why: "稅單只有課稅價值，壓力測試需要市價" });
    q.push({ key: "equity", label: "是否持有未上市公司股權？淨值大約多少？（萬，沒有填 0）", type: "money", why: "文件中沒有找到公司股權" });
    q.push({ key: "debt", label: "房貸或其他負債（萬，沒有填 0）", type: "money", why: "遺產稅可扣除負債" });
    q.push({ key: "spouse", label: "是否有配偶？", type: "yesno", why: "影響遺產稅扣除額" });
    q.push({ key: "children", label: "子女人數", type: "int", why: "影響遺產稅扣除額" });
    q.push({ key: "gift", label: "近 2 年內是否贈與配偶或子女？金額（萬，沒有填 0）與日期", type: "gift", why: "死亡前 2 年內的贈與會併入遺產" });
    q.push({ key: "health", label: "健康狀態（需客戶同意後填寫）", type: "health", why: "決定能否新投保，以及簽約時需不需要意思能力證明" });
    q.push({ key: "guardian", label: "意定監護人人選", type: "text", why: "寫入轉介律師的摘要" });
    q.push({ key: "supervisor", label: "信託監察人", type: "text", why: "啟動信託需要監察人確認" });
    q.push({ key: "contacts", label: "指定聯絡人（用頓號分隔）", type: "text", why: "大額交易通知與啟動確認" });
    return q;
  }
  const DEMO_ANSWERS = { re_market: 8000, equity: 5000, debt: 500, spouse: true, children: 2, gift_amount: 244, gift_date: "2025-06-01",
    gift_to: "長子", health: "early_cognitive", consent: true, guardian: "配偶", supervisor: "會計師 王小姐（虛構）", contacts: "配偶、長子、長女" };

  function buildClient(profile, ans, monthly) {
    const assets = profile.assets.map((a) => ({ ...a }));
    if (profile.reTaxable > 0) assets.push({ id: "R1", name: "自住不動產", kind: "real_estate", market_value: Math.max(ans.re_market || 0, 0) * 1e4 || profile.reTaxable, taxable_value: profile.reTaxable, institution: "—", in_trust: false, liquid: false });
    if (ans.equity > 0) assets.push({ id: "Q1", name: "未上市公司股權", kind: "private_equity", market_value: ans.equity * 1e4, taxable_value: ans.equity * 1e4, institution: "—", in_trust: false, liquid: false });
    const gifts = ans.gift_amount > 0 && ans.gift_date ? [{ to: ans.gift_to || "子女", relation: "child", amount: ans.gift_amount * 1e4, gift_date: ans.gift_date }] : [];
    const contacts = (ans.contacts || "").split(/[、,，]/).map((s) => s.trim()).filter(Boolean);
    return { id: "AG", name: "林ＯＯ", family: { spouse: !!ans.spouse, children: Number(ans.children) || 0 }, assets, liabilities: (ans.debt || 0) * 1e4,
      policies: profile.policies, gifts, wishes: { monthly_care_budget: monthly, voluntary_guardian: ans.guardian || null, trust_supervisor: ans.supervisor || null, designated_contacts: contacts } };
  }
  function validateAnswers(ans) {
    const e = [];
    for (const k of ["re_market", "equity", "debt"]) if (ans[k] !== undefined && !(ans[k] >= 0)) e.push("金額需為 0 以上的數字");
    if (!(Number.isInteger(Number(ans.children)) && ans.children >= 0 && ans.children <= 15)) e.push("子女人數請填 0 到 15 的整數");
    if (ans.gift_amount > 0 && !/^\d{4}-\d{2}-\d{2}$/.test(ans.gift_date || "")) e.push("有贈與時請填日期（例如 2025-06-01）");
    if (ans.health && ans.health !== "unknown" && !ans.consent) e.push("填寫健康狀態前，需勾選「客戶已同意」");
    return [...new Set(e)];
  }

  /* ---------- 3. 法遵檢核 ---------- */
  function checklist(client, r, health, docs) {
    const has = (t) => docs.some((d) => d.type === t);
    const items = [
      ["身分證明文件（雙證件）", "待補", "尚未上傳"],
      ["財力資料：存款", has("deposit") ? "完成" : "待補", has("deposit") ? "已由對帳單建檔" : "未上傳存款對帳單"],
      ["財力資料：基金與債券", has("fund") || has("bond") ? "完成" : "待補", has("fund") || has("bond") ? "已由庫存明細建檔" : "未上傳"],
      ["不動產課稅價值與市價", has("tax") ? "完成" : "待補", has("tax") ? "課稅價值取自稅單，市價由理專確認" : "未上傳稅單"],
      ["保單資料", client.policies.length ? "完成" : "待補", client.policies.length ? `${client.policies.length} 張保單已建檔` : "未上傳保單明細"],
      ["客戶風險屬性（KYC 問卷）", "待補", "基金轉入信託前需完成，並確認適合度"],
    ];
    r.tax.lint.filter((l) => l.risk === "高").forEach((l) => items.push([`保單風險：${l.policy}`, "需注意", `命中 ${l.flags.join("、")}，可能依實質課稅計入遺產`]));
    r.tax.gifts.forEach((g) => items.push(["2 年內贈與", "需注意", `${g.gift}，${g.warning}`]));
    if (health === "early_cognitive") items.push(["簽約時的意思能力", "需注意", "已確診認知退化：建議取得醫師的意思能力評估，並以見證或公證方式簽約，降低日後契約效力爭議"]);
    if (health === "unknown") items.push(["健康狀態", "待補", "尚未確認，影響是否建議新投保"]);
    const w = client.wishes;
    items.push(["意定監護人", w.voluntary_guardian ? "完成" : "待補", w.voluntary_guardian ? `人選：${w.voluntary_guardian}（轉介律師辦理）` : "尚未指定"]);
    items.push(["信託監察人", w.trust_supervisor ? "完成" : "待補", w.trust_supervisor || "尚未指定，啟動信託需要監察人確認"]);
    items.push(["指定聯絡人", w.designated_contacts.length >= 2 ? "完成" : "待補", w.designated_contacts.length ? `${w.designated_contacts.join("、")}` + (w.designated_contacts.length < 2 ? "；建議至少兩位，避免單一家屬決定" : "") : "尚未指定"]);
    return items.map(([item, status, note]) => ({ item, status, note }));
  }

  /* ---------- 4. 產出文件 ---------- */
  function drafts(client, r, health, docs, asOf) {
    const g = r.goals, w = client.wishes, sim = r.simulation;
    const funds = docs.filter((d) => d.type === "fund").flatMap((d) => d.items);
    const fundRatio = r.fund && funds.length ? r.fund / funds.reduce((s, f) => s + f.market_value, 0) : 0;
    const fundLines = funds.map((f) => `　・${f.name}：約 ${fmt(f.market_value * Math.min(fundRatio, 1))} 元`).join("\n");
    const contacts = w.designated_contacts.join("、") || "（待指定）";
    const ck = checklist(client, r, health, docs);
    const todo = ck.filter((c) => c.status !== "完成");

    const clientDoc = `${client.name} 您好：

這是我們依照您提供的資料，為您準備的安心信託方案草稿。

一、我們建議怎麼做
把 ${wan(r.trust_total)} 放進華南的「好好安養信託」：
　・${wan(r.cash)} 放現金，用來支付前 ${g.cash_buffer_months} 個月的照顧費
　・${wan(r.fund)} 是您原本的基金，不用賣掉，直接轉進信託繼續投資${r.reserve ? `\n　・${wan(r.reserve)} 先留著，將來用來繳遺產稅` : ""}

二、這樣能做到什麼
每個月 ${wan(g.care_monthly)} 的照顧費，大約有 ${Math.round(sim.success_prob * 100)}% 的機會可以付滿 ${g.care_years} 年。
萬一以後您沒辦法自己處理，信託會照您今天的意思，每個月繼續撥付，家人不用先墊錢。

三、需要您準備的東西
${todo.filter((t) => t.status === "待補").map((t) => `　・${t.item}`).join("\n") || "　・目前沒有"}

四、提醒
這份是草稿，不是合約。數字是依假設試算，實際條件以華南正式文件為準。
華南銀行 理專 敬上　${asOf}`;

    const trustDoc = `信託指示書草稿（需華南信託部與法務審閱）

一、當事人
委託人：${client.name}
受託人：華南商業銀行（信託部）
受益人：委託人本人（自益信託）
信託監察人：${w.trust_supervisor || "（待指定）"}
指定聯絡人：${contacts}

二、信託財產
1. 現金 ${fmt(r.cash)} 元（來源：臺幣存款）
2. 基金 ${fmt(r.fund)} 元，以基金直接轉入方式交付：
${fundLines || "　（無）"}${r.reserve ? `\n3. 預留稅源 ${fmt(r.reserve)} 元（來源：臺幣存款），專款用於繳納遺產稅` : ""}
合計 ${fmt(r.trust_total)} 元

三、信託財產的管理與運用
1. 現金部分存放於受託人之存款帳戶。
2. 基金部分得於委託人簽約時同意之基金清單範圍內繼續持有；每年初由基金贖回補足現金，使現金至少足以支付 12 個月給付。
3. 委託人具有意思能力期間，得以書面或數位指示調整運用。

四、給付
1. 給付開始：本指示書第五條所定啟動條件成就之日。
2. 每月給付照護與生活費新臺幣 ${fmt(g.care_monthly)} 元（${asOf} 幣值），每年調整方式由委託人與受託人另行約定。
3. 給付對象：委託人帳戶，或經信託監察人同意之照護機構、看護費用帳戶。

五、啟動條件（全部成立時啟動）
1. 醫師診斷證明或法院輔助／監護宣告文件，經受託人核對。
2. 信託監察人、指定聯絡人一位、受託人信託專員各一位書面確認。
3. 上傳或提出文件者，不得同時擔任確認人。
4. 委託人恢復意思能力時，得書面通知暫停給付並恢復自行指示。

六、禁止事項
信託財產不得用於贈與他人，亦不得作為委託人以外之人借款擔保。

七、信託關係消滅
委託人死亡時信託關係消滅，剩餘信託財產依法定程序交付委託人之繼承人或遺囑指定之人；${r.reserve ? "預留稅源專款優先用於繳納遺產稅。" : "遺產稅以保險金信託之保險金支應。"}

（本草稿由 WillBridge 依試算結果產生，條款文字需經專業審閱）`;

    const checkDoc = ck.map((c) => `[${c.status}] ${c.item}：${c.note}`).join("\n");

    const t = r.tax;
    const acct = [
      `遺產稅估算 ${fmt(t.estate_tax)} 元；若高風險保單被依實質課稅計入，保守估算 ${fmt(t.estate_tax_conservative)} 元。`,
      `稅源：低風險保單可領保險金 ${fmt(t.safe_insurance_cash)} 元，缺口 ${fmt(t.gap)} 元。${t.how}`,
      ...t.lint.filter((l) => l.flags.length).map((l) => `保單「${l.policy}」風險${l.risk}：${l.flags.join("、")}`),
      ...t.gifts.map((x) => `${x.gift}：${x.warning}`),
    ];
    const law = [
      `意定監護契約：候選人 ${w.voluntary_guardian || "（待指定）"}，需經公證。`,
      "信託指示書草稿條款審閱，特別是第五條啟動條件與第六條禁止事項。",
      ...(health === "early_cognitive" ? ["客戶已確診認知退化初期：請協助安排簽約時的意思能力評估與見證。"] : []),
    ];
    const numbered = (arr) => arr.map((x, i) => `${i + 1}. ${x}`).join("\n");
    const referDoc = `轉介摘要（${asOf}）

【給律師】
${numbered(law)}

【給會計師】
${numbered(acct)}

（金額依 2026 年稅率與假設值試算，需專業確認）`;

    return [
      { id: "client", title: "給客戶的方案說明", body: clientDoc, big: true },
      { id: "trust", title: "信託指示書草稿", body: trustDoc },
      { id: "check", title: "開辦檢核表", body: checkDoc, checklist: ck },
      { id: "refer", title: "律師與會計師轉介摘要", body: referDoc },
    ];
  }

  const api = { SAMPLES, DEMO_ANSWERS, parseDoc, buildProfile, questions, buildClient, validateAnswers, checklist, drafts };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBAgent = api;
})(typeof window !== "undefined" ? window : globalThis);
