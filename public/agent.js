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

  /* ---------- 應備文件清單 ----------
     依一般信託開辦（KYC、財力證明）、遺產稅申報與失智前規劃實務整理；正式上線前需與華南信託部確認。
     need：required 必備｜recommended 建議｜if_any 有就上傳｜conditional 視情況｜optional 選填 */
  const DOC = ".txt,.csv,text/plain,image/png,image/jpeg,image/webp,application/pdf";
  const SLOTS = [
    { id: "id", group: "身分與家屬", expect: "id", need: "required", title: "身分證與第二證件",
      why: "開立信託與 KYC 都要確認委託人身分；Agent 也用身分證上的姓名核對其他文件是不是本人的",
      where: "客戶本人持有。第二證件可用健保卡、駕照或護照", tip: "正反面各拍一張，四角入鏡、不要反光", accept: DOC, fmt: "照片、PDF" },
    { id: "household", group: "身分與家屬", expect: "household", need: "required", title: "戶籍謄本（或戶口名簿影本）",
      why: "確認配偶與子女，用來算遺產稅扣除額，也拿來核對保單受益人、遺囑和聯絡人是不是家屬",
      where: "任一戶政事務所臨櫃；或用自然人憑證在內政部線上申請電子戶籍謄本", tip: "請申請「現戶全戶」；已分戶的子女不會出現在上面", accept: DOC, fmt: "照片、PDF" },
    { id: "assets_list", group: "財產", expect: "assets_list", need: "recommended", title: "國稅局「財產歸屬資料清單」",
      why: "一張列出名下的房屋、土地、汽車與公司投資。Agent 用它對照其他文件，找出客戶沒提到的財產",
      where: "本人帶身分證到任一國稅局臨櫃申請；或用自然人憑證、健保卡在財政部電子申報繳稅服務網查詢", tip: "清單沒有存款、基金與保單，那些請看下面幾項", accept: DOC, fmt: "照片、PDF" },
    { id: "deposit", group: "財產", expect: "deposit", need: "required", title: "存款對帳單或存摺",
      why: "現金部位，決定有多少現金可以放進信託支付前幾年的照顧費",
      where: "華南網銀下載綜合對帳單；在其他銀行的存款也請一起上傳", tip: "存摺請拍封面戶名頁與最近一頁餘額", accept: DOC, fmt: "照片、PDF、文字檔" },
    { id: "fund", group: "財產", expect: "fund", need: "if_any", title: "基金庫存明細",
      why: "基金可以直接轉進信託繼續投資，不用先賣掉",
      where: "華南網銀「基金庫存」頁面，或請顧問列印", tip: "要有單位數與淨值，Agent 會逐檔驗算市值", accept: DOC, fmt: "照片、PDF、文字檔" },
    { id: "bond", group: "財產", expect: "bond", need: "if_any", title: "海外債券庫存",
      why: "外幣資產需要換算臺幣並納入遺產估算",
      where: "華南網銀或複委託對帳單", tip: "請確認上面有參考匯率", accept: DOC, fmt: "照片、PDF、文字檔" },
    { id: "policy", group: "財產", expect: "policy", need: "if_any", title: "保單明細表或保單首頁",
      why: "判斷保險金能不能當遺產稅稅源，並檢查國稅局實質課稅的常見態樣",
      where: "各保險公司會員網站、保經公司，或保單正本首頁", tip: "要看得到繳費方式、生效日與身故受益人", accept: DOC, fmt: "照片、PDF、文字檔" },
    { id: "tax", group: "財產", expect: "tax", need: "if_any", title: "房屋稅與地價稅繳款書",
      why: "不動產的課稅價值，用來估算遺產稅",
      where: "每年 5 月（房屋稅）與 11 月（地價稅）寄到家，或到地方稅務局網站查詢", tip: "已上傳財產歸屬資料清單的話，這份可以略過", accept: DOC, fmt: "照片、PDF、文字檔" },
    { id: "trust", group: "已經做過的安排", expect: "trust", need: "if_any", title: "既有信託契約或信託單",
      why: "已經在信託裡的財產不能重複規劃；如果已經簽了華南預開型安養信託，這次只要交付財產",
      where: "簽約時拿到的契約正本或副本", tip: "要看得到受託人、受益人與簽約日", accept: DOC, fmt: "照片、PDF" },
    { id: "will", group: "已經做過的安排", expect: "will", need: "if_any", title: "遺囑",
      why: "檢查遺囑的形式是否有效、有沒有侵害特留分，以及和這次的信託安排有沒有衝突",
      where: "本人保管；公證遺囑可以向公證人申請繕本", tip: "自書遺囑請拍正本每一頁，Agent 無法判斷是否親筆，仍需核對正本", accept: DOC, fmt: "照片、PDF" },
    { id: "medical", group: "健康與意願", expect: "medical", need: "conditional", title: "醫師診斷證明或意思能力評估",
      why: "決定還能不能新投保，也是簽約當下意思能力的佐證，降低日後契約被質疑",
      where: "神經內科或精神科門診申請診斷證明書", tip: "已確診或疑似認知退化時必備；上傳前需客戶同意", accept: DOC, fmt: "照片、PDF", consent: true },
    { id: "wish", group: "健康與意願", expect: "wish", need: "optional", title: "意願錄音或錄影",
      why: "讓客戶用自己的話說出想怎麼被照顧。Agent 會整理出每月花費、監護人人選與聯絡人，直接帶入規劃",
      where: "在顧問陪同下用手機錄 1 到 3 分鐘；也可以在這裡直接錄音", tip: "錄音錄影不是遺囑。要指定財產給誰，仍需另立自書或公證遺囑",
      accept: "audio/*,video/*,.txt,text/plain", fmt: "錄音（mp3、m4a、wav）、錄影（mp4、mov）、逐字稿", media: true },
    { id: "people", group: "健康與意願", expect: "people", need: "required", title: "信託監察人與指定聯絡人資料",
      why: "啟動信託要由監察人和聯絡人共同確認，避免單一家屬自己決定",
      where: "請監察人與聯絡人提供身分證影本與同意書", tip: "監察人最好不是家屬，例如會計師、律師或社福機構", accept: DOC, fmt: "照片、PDF、文字檔" },
  ];
  const NEED = { required: "必備", recommended: "建議", if_any: "有就上傳", conditional: "視情況", optional: "選填" };
  const TYPE_LABEL = { deposit: "存款對帳單", fund: "基金庫存明細", bond: "海外債券庫存", policy: "保單明細", tax: "房屋稅與地價稅單",
    id: "身分證件", household: "戶籍謄本", assets_list: "財產歸屬資料清單", trust: "信託契約", will: "遺囑", medical: "診斷證明",
    wish: "意願錄音或錄影", people: "監察人與聯絡人資料", unknown: "無法辨識" };

  const SLOT_SAMPLES = {
    id: { name: "身分證與健保卡.txt", text:
`中華民國國民身分證（範例，虛構資料，以文字示意正反面）
姓名：林ＯＯ
出生年月日：民國50年3月2日
統一編號：A1＊＊＊＊＊＊＊＊（已遮蔽）
第二證件：全民健康保險卡（姓名：林ＯＯ）` },
    household: { name: "戶籍謄本.txt", text:
`戶籍謄本（範例，虛構資料）　申請日期：2026/07/20
稱謂 | 姓名 | 出生日期
戶長（本人） | 林ＯＯ | 1961-03-02
配偶 | 陳ＯＯ | 1963-08-15
長子 | 林ＯＯ | 1989-01-20
長女 | 林ＯＯ | 1992-06-11` },
    assets_list: { name: "財產歸屬資料清單.txt", text:
`財產歸屬資料清單（範例，虛構資料）
納稅義務人：林ＯＯ　查詢日期：2026/11/26
類別 | 名稱 | 數量或持分 | 價值(NT$)
房屋 | 臺北市ＯＯ區ＯＯ路 | 全部 | 8,000,000
土地 | 臺北市ＯＯ區ＯＯ段 | 持分 1/4 | 37,000,000
投資 | ＯＯ精密股份有限公司（未上市） | 2,000,000 股 | 20,000,000
說明：存款、基金、保單不在本清單上；投資價值為面額` },
    trust: { name: "預開型安養信託契約.txt", text:
`預開型安養信託契約（範例，虛構資料）
委託人：林ＯＯ
受託人：華南商業銀行
受益人：委託人本人（自益信託）
簽約日：2025-09-01
信託財產：尚未交付（預開型，日後交付）
契約編號：HN-DEMO-0001（虛構）` },
    will: { name: "自書遺囑.txt", text:
`自書遺囑（範例，虛構資料：為示範而打字，正本須全文親筆）
立遺囑人：林ＯＯ
訂立日期：2024-05-10
一、臺北市ＯＯ區ＯＯ路自住房屋由長子繼承。
二、其餘財產由配偶與子女依法定應繼分繼承。
簽名：林ＯＯ（親簽）` },
    medical: { name: "診斷證明書.txt", text:
`診斷證明書（範例，虛構資料）
姓名：林ＯＯ　出生日期：1961-03-02
診斷：輕度認知障礙（疑似阿茲海默症早期）
診斷日期：2026-10-15
臨床失智評估量表 CDR：0.5
醫囑：目前可理解並表達自身意思，建議每 6 個月追蹤
醫院：ＯＯ醫院神經內科（虛構）` },
    wish: { name: "意願錄音逐字稿.txt", text:
`意願錄音逐字稿（範例，虛構資料）　錄製日期：2026-11-20　長度 3 分 10 秒
在場：林ＯＯ（本人）、顧問
顧問：您以後希望怎麼被照顧？
林ＯＯ：我想住在家裡，請看護就好，每個月大概 20 萬，不要讓孩子先出錢。
顧問：如果您沒辦法自己做決定，希望誰幫您？
林ＯＯ：監護人我想請我太太。
顧問：有事情要通知誰？
林ＯＯ：太太、大兒子、女兒都要通知。
林ＯＯ：現在住的房子不要賣。` },
    people: { name: "監察人與聯絡人資料.txt", text:
`信託監察人與指定聯絡人資料（範例，虛構資料）
信託監察人：會計師 王小姐（虛構）｜關係：無親屬關係｜同意擔任：是
指定聯絡人：配偶 陳ＯＯ、長子 林ＯＯ、長女 林ＯＯ` },
  };
  SLOT_SAMPLES.deposit = SAMPLES[0]; SLOT_SAMPLES.fund = SAMPLES[1]; SLOT_SAMPLES.bond = SAMPLES[2];
  SLOT_SAMPLES.policy = SAMPLES[3]; SLOT_SAMPLES.tax = SAMPLES[4];

  /* ---------- 工具 ---------- */
  const num = (s) => Number(String(s).replace(/[^\d.\-]/g, ""));
  const fmt = (x) => Math.round(x).toLocaleString("en-US");
  const wan = (x) => `${Math.round(x / 1e4).toLocaleString()} 萬`;
  const near = (a, b, tol = 1) => Math.abs(a - b) <= tol;
  const AS_OF = "2026-12-01";
  const pad = (n) => String(n).padStart(2, "0");
  const isoDate = (s) => {
    if (!s) return "";
    const roc = s.match(/民國\s*(\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日/);
    if (roc) return `${+roc[1] + 1911}-${pad(roc[2])}-${pad(roc[3])}`;
    const m = s.match(/(\d{4})[\/\-.](\d{1,2})[\/\-.](\d{1,2})/);
    return m ? `${m[1]}-${pad(m[2])}-${pad(m[3])}` : "";
  };
  const days = (a, b) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
  const ageOf = (birth, asOf) => { const [y, m, d] = birth.split("-").map(Number), [Y, M, D] = asOf.split("-").map(Number); return Y - y - (M < m || (M === m && D < d) ? 1 : 0); };
  const REL = { 太太: "配偶", 老婆: "配偶", 先生: "配偶", 老公: "配偶", 配偶: "配偶", 大兒子: "長子", 兒子: "長子", 長子: "長子", 二兒子: "次子", 次子: "次子",
    女兒: "長女", 大女兒: "長女", 長女: "長女", 二女兒: "次女", 小女兒: "次女", 次女: "次女" };
  const relRe = new RegExp(Object.keys(REL).sort((a, b) => b.length - a.length).join("|"), "g");
  const rels = (s) => [...new Set((String(s || "").match(relRe) || []).map((w) => REL[w]))];
  const isChild = (r) => /^(長|次|三|四|五|么)?(子|女)$|養子|養女/.test(r);

  /* ---------- 1. 讀文件 ---------- */
  function parseDoc(name, text, asOf = AS_OF) {
    const t = text.replace(/\r/g, "");
    const out = { name, type: "unknown", items: [], policies: [], taxable_real_estate: 0, fields: {}, checks: [], warnings: [], info: [] };
    const head = t.split("\n").find((l) => l.trim()) || "";
    const field = (k) => { const m = t.match(new RegExp(k + "[：:]\\s*([^｜|\\n　]+)")); return m ? m[1].trim() : ""; };
    const rows = () => t.split("\n").filter((l) => l.includes("|")).map((l) => l.split("|").map((s) => s.trim()));
    const ok = (s) => out.checks.push(s), warn = (s) => out.warnings.push(s), info = (s) => out.info.push(s);
    const F = out.fields;

    if (/身分證/.test(head)) {
      out.type = "id";
      F.owner_name = field("姓名"); F.birth_date = isoDate(field("出生年月日") || field("出生日期"));
      F.second_id = (t.match(/全民健康保險卡|健保卡|駕照|駕駛執照|護照/) || [""])[0];
      F.owner_name ? ok(`姓名：${F.owner_name}`) : warn("看不到姓名，請重拍正面");
      F.birth_date ? ok(`出生 ${F.birth_date}，${ageOf(F.birth_date, asOf)} 歲`) : warn("看不到出生日期");
      F.second_id ? ok(`第二證件：${F.second_id}`) : warn("只有一種證件；開辦需要雙證件，請再補健保卡、駕照或護照");
      if (/統一編號：(?![A-Z]\d?[＊*])/.test(t) && /[A-Z]\d{9}/.test(t)) info("身分證字號未遮蔽；示範站不保存檔案，正式環境會加密存放");
    } else if (/戶籍謄本|戶口名簿/.test(head)) {
      out.type = "household";
      F.members = rows().filter((r) => !/稱謂/.test(r[0]) && r[1]).map((r) => ({ relation: /本人/.test(r[0]) ? "本人" : r[0], name: r[1], birth: r[2] || "" }));
      F.owner_name = (F.members.find((m) => m.relation === "本人") || {}).name || "";
      F.spouse = F.members.some((m) => m.relation === "配偶");
      F.children = F.members.filter((m) => isChild(m.relation)).length;
      F.apply_date = isoDate((t.match(/申請日期[：:]\s*([\d\/\-.]+)/) || [])[1]);
      if (!F.members.length) warn("看不到戶內成員，請重拍或改上傳 PDF");
      else ok(`本人 ${F.owner_name || "（未標示）"}；配偶 ${F.spouse ? "1 位" : "無"}；同戶子女 ${F.children} 位`);
      if (!F.owner_name) warn("找不到標示「本人」的那一列");
      if (F.apply_date) days(F.apply_date, asOf) <= 90 ? ok(`申請日期 ${F.apply_date}，在 3 個月內`) : warn(`申請日期 ${F.apply_date} 已超過 3 個月；銀行通常要求近 3 個月內的謄本，請確認是否需要重新申請`);
      info("已分戶的子女不會出現在謄本上，請向客戶確認是否還有其他子女");
    } else if (/財產歸屬資料清單/.test(head)) {
      out.type = "assets_list";
      F.owner_name = field("納稅義務人"); F.query_date = isoDate(field("查詢日期"));
      const rs = rows().filter((r) => !/類別/.test(r[0]) && r[1]);
      F.real_estate = rs.filter((r) => /房屋|土地/.test(r[0])).reduce((s, r) => s + num(r[3]), 0);
      F.equity = rs.filter((r) => /投資/.test(r[0])).map((r) => ({ name: r[1], qty: r[2], face: num(r[3]) }));
      F.cars = rs.filter((r) => /汽車|機車/.test(r[0])).length;
      if (!rs.length) warn("看不到清單內容，請重拍");
      else ok(`列出 ${rs.length} 筆：不動產 ${rs.filter((r) => /房屋|土地/.test(r[0])).length} 筆（課稅價值 ${fmt(F.real_estate)} 元）、投資 ${F.equity.length} 筆`);
      F.equity.forEach((e) => ok(`投資「${e.name}」${e.qty}，面額 ${fmt(e.face)} 元`));
      info("存款、基金與保單不在這份清單上，請以對帳單與保單明細為準");
    } else if (/遺囑/.test(head)) {
      out.type = "will";
      F.form = (t.match(/(自書|公證|密封|代筆|口授)遺囑/) || [])[1] || "";
      F.owner_name = field("立遺囑人"); F.date = isoDate(field("訂立日期"));
      F.bequests = t.split("\n").filter((l) => /^[一二三四五六七八九十]+、/.test(l.trim())).map((l) => l.trim());
      F.signed = /簽名|親簽|簽章/.test(t);
      F.witnesses = (t.match(/見證人[：:]/g) || []).length;
      F.notary = /公證人/.test(t);
      F.heirs = rels(F.bequests.join(""));
      F.home_to = (F.bequests.find((b) => /自住|房屋|房子/.test(b)) || "").match(relRe) ? REL[F.bequests.find((b) => /自住|房屋|房子/.test(b)).match(relRe)[0]] : "";
      if (!F.form) warn("看不出是哪一種遺囑（自書、公證、密封、代筆、口授），請律師確認");
      else ok(`形式：${F.form}遺囑，訂立日 ${F.date || "（未載明）"}`);
      if (F.form === "自書") {
        F.date && F.signed ? ok("自書遺囑要件：有年月日、有親自簽名") : warn("自書遺囑必須記明年月日並親自簽名（民法第 1190 條），這份缺少其中一項");
        info("自書遺囑必須全文親筆，打字或電腦列印無效；Agent 無法從檔案判斷，請核對正本");
      }
      if (F.form === "公證" && !(F.notary && F.witnesses >= 2)) warn("公證遺囑需公證人與 2 位以上見證人（民法第 1191 條），文件上看不到");
      if (F.form === "代筆" && F.witnesses < 3) warn("代筆遺囑需 3 位以上見證人（民法第 1194 條），文件上看不到");
      if (F.form === "口授") warn("口授遺囑只能在生命危急等特殊情形使用，遺囑人能用其他方式立遺囑後經過 3 個月就失效（民法第 1196 條）");
      if (/全部(財產|遺產)/.test(F.bequests.join(""))) warn("遺囑把全部財產給特定人，可能侵害其他繼承人的特留分（民法第 1223 條），請律師確認");
      else if (F.bequests.length) ok(`共 ${F.bequests.length} 條分配：${F.home_to ? `自住房屋給${F.home_to}，` : ""}沒有把全部財產給單一繼承人的寫法`);
      if (!F.bequests.length) warn("看不到分配內容，請確認是否完整上傳每一頁");
    } else if (/信託契約|信託單/.test(head)) {
      out.type = "trust";
      F.owner_name = field("委託人"); F.trustee = field("受託人"); F.beneficiary = field("受益人");
      F.signed = isoDate(field("簽約日")); F.assets_text = field("信託財產"); F.contract_no = field("契約編號");
      F.kind = /預開型/.test(t) ? "預開型" : "";
      F.self_benefit = /自益|本人/.test(F.beneficiary);
      F.funded = !/尚未交付|未交付/.test(F.assets_text);
      F.trustee ? ok(`受託人：${F.trustee}；受益人：${F.beneficiary || "（未載明）"}；簽約日 ${F.signed || "（未載明）"}`) : warn("看不到受託人");
      if (F.kind === "預開型" && /華南/.test(F.trustee) && !F.funded) ok("華南預開型安養信託：契約已簽、財產尚未交付，這次直接交付財產，不必重簽");
      else if (F.funded) info(`信託財產：${F.assets_text}。已在信託裡的財產不會再重複規劃，請在建檔時標示`);
      if (F.beneficiary && !F.self_benefit) warn("他益信託：簽約時可能已涉及贈與稅，請會計師確認");
    } else if (/診斷證明|意思能力評估/.test(head)) {
      out.type = "medical";
      F.owner_name = field("姓名"); F.diagnosis = field("診斷"); F.diagnosis_date = isoDate(field("診斷日期"));
      F.cdr = (t.match(/CDR[^\d]*([\d.]+)/) || [])[1] || ""; F.note = field("醫囑");
      F.cognitive = /認知|失智|阿茲海默|巴金森/.test(F.diagnosis);
      F.capable = /可理解|能表達|可表達|具意思能力|意思能力正常/.test(F.note + t);
      F.diagnosis ? ok(`診斷：${F.diagnosis}${F.cdr ? `（CDR ${F.cdr}）` : ""}`) : warn("看不到診斷內容");
      if (F.diagnosis_date) { const d = days(F.diagnosis_date, asOf); d <= 180 ? ok(`診斷日期 ${F.diagnosis_date}，距今 ${d} 天`) : warn(`診斷日期 ${F.diagnosis_date} 已超過 6 個月，簽約前建議重新評估`); }
      else warn("看不到診斷日期");
      if (F.cognitive) ok("屬認知退化：健康狀態會設為「已確診認知退化初期」，方案不建議新投保");
      F.capable ? ok("醫囑寫明目前可理解並表達意思，可作為簽約當下意思能力的佐證") : warn("醫囑沒有寫到意思能力，簽約前建議請醫師另做評估");
    } else if (/逐字稿|意願錄音|意願錄影/.test(head)) {
      out.type = "wish";
      F.recorded = isoDate((t.match(/錄製日期[：:]\s*([\d\/\-.]+)/) || [])[1]);
      F.present = field("在場");
      const mm = t.match(/每個月[^\d\n]{0,8}([\d.]+)\s*萬/); F.monthly = mm ? Math.round(num(mm[1]) * 1e4) : 0;
      const gl = t.split("\n").find((l) => /監護人/.test(l) && !/^顧問/.test(l)) || ""; F.guardian = rels(gl)[0] || "";
      const cl = t.split("\n").find((l) => /通知/.test(l) && !/^顧問/.test(l)) || ""; F.contacts = rels(cl);
      F.keep_home = /房子不要賣|不要賣[^。\n]*房|房[^。\n]*不要賣/.test(t);
      F.family_present = rels(F.present.replace(/本人/g, "")).length > 0;
      const got = [F.monthly && `每月約 ${wan(F.monthly)}`, F.guardian && `意定監護人選：${F.guardian}`, F.contacts.length && `聯絡人：${F.contacts.join("、")}`, F.keep_home && "希望保留自住房屋"].filter(Boolean);
      got.length ? ok(`整理出 ${got.length} 項意願：${got.join("；")}`) : warn("沒有聽到每月花費、監護人或聯絡人，可以請客戶再錄一段");
      if (F.recorded) ok(`錄製日期 ${F.recorded}`);
      F.present && !F.family_present ? ok("在場只有本人與顧問，沒有利害關係人") : F.family_present && info("錄音時有家屬在場；若家屬也是受益人，建議另錄一段只有本人與顧問的版本");
      info("錄音錄影不是法律上的遺囑；要指定財產給誰，需另立自書或公證遺囑");
    } else if (/信託監察人/.test(head)) {
      out.type = "people";
      F.supervisor = field("信託監察人"); F.supervisor_relation = field("關係"); F.agree = field("同意擔任");
      F.contacts = rels(field("指定聯絡人"));
      F.supervisor ? ok(`信託監察人：${F.supervisor}（${F.supervisor_relation || "關係未載明"}）`) : warn("看不到信託監察人");
      /^是|同意/.test(F.agree) ? ok("監察人已同意擔任") : warn("看不到監察人同意擔任的紀錄，請補同意書");
      F.contacts.length >= 2 ? ok(`指定聯絡人 ${F.contacts.length} 位：${F.contacts.join("、")}`) : warn("指定聯絡人少於 2 位，建議至少兩位，避免單一家屬決定");
      if (/配偶|子|女|家屬/.test(F.supervisor_relation) && !/無親屬/.test(F.supervisor_relation)) warn("監察人是家屬：啟動信託時等於家屬自己確認自己，建議改由會計師、律師或社福機構擔任");
    } else if (/保單名稱：/.test(t)) {
      out.type = "policy";
      t.split(/\n-{3,}\n/).forEach((blk, i) => {
        const g = (k) => { const m = blk.match(new RegExp(k + "：\\s*(.+)")); return m ? m[1].trim() : ""; };
        const p = { id: `P${i + 1}`, name: g("保單名稱"), sum_assured: num(g("保險金額")), premium_paid: num(g("累計已繳保費")),
          single_premium: /躉繳/.test(g("繳費方式")), issue_date: g("契約生效日"), insured_age_at_issue: num(g("被保險人投保年齡")),
          // 保單明細不會載明投保時健康狀況與是否舉債投保：標示未知（null），由顧問在建檔問題中確認，不預設為「否」
          ill_at_issue: null, financed_by_loan: null, unknown_fields: ["ill_at_issue", "financed_by_loan"],
          beneficiaries: g("身故受益人").split(/[、,，]/).map((s) => s.trim()).filter(Boolean) };
        if (!p.name || !p.sum_assured) { out.warnings.push(`第 ${i + 1} 張保單缺少名稱或保額，已略過`); return; }
        if (!/^\d{4}-\d{2}-\d{2}$/.test(p.issue_date)) out.warnings.push(`「${p.name}」的生效日格式無法辨識`);
        if (!p.beneficiaries.length) out.warnings.push(`「${p.name}」未載明身故受益人，保險金可能併入遺產`);
        out.policies.push(p);
      });
      out.checks.push(`找到 ${out.policies.length} 張保單`);
      if (out.policies.length) out.info.push("投保時健康狀況、是否舉債投保：文件未載明（未知）。建檔時需由顧問逐張確認，未確認的保單不納入正式試算");
    } else if (/房屋評定現值|公告現值/.test(t)) {
      out.type = "tax";
      const h = t.match(/房屋評定現值：\s*NT\$\s*([\d,]+)/), l = t.match(/公告現值[^：]*：\s*NT\$\s*([\d,]+)/);
      out.taxable_real_estate = (h ? num(h[1]) : 0) + (l ? num(l[1]) : 0);
      out.checks.push(`不動產課稅價值 ${fmt(out.taxable_real_estate)} 元（房屋評定現值＋土地公告現值）；稅單沒有市價，需向顧問確認`);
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
      F.owner_name = field("戶名");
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
    if (out.type === "unknown") out.warnings.push("看不出這是哪一種文件。文字檔請用範例格式；照片、PDF、錄音與錄影需連上 Bedrock 由 AI 讀取");
    return out;
  }

  /* ---------- 1b. 逐份核對：種類、欄位、跨文件交叉檢查 ---------- */
  // all：{ slotId: doc }，只含種類正確的文件。回傳 [{ slots, lv: ok|warn|info, t }]
  function crossAll(all) {
    const X = [], push = (slots, lv, t) => X.push({ slots, lv, t });
    const f = (id) => (all[id] && all[id].fields) || {};
    const idName = f("id").owner_name;
    if (idName) Object.keys(all).forEach((sid) => {
      const n = f(sid).owner_name;
      if (sid === "id" || !n) return;
      n === idName ? push([sid], "ok", `${TYPE_LABEL[all[sid].type]}上的姓名與身分證一致`)
        : push([sid, "id"], "warn", `${TYPE_LABEL[all[sid].type]}上的姓名「${n}」和身分證「${idName}」不同，可能是別人的文件`);
    });
    const fam = all.household ? (f("household").members || []).map((m) => m.relation) : null;
    const inFam = (list, sid, what) => {
      list = [...new Set(list)];
      if (!fam || !list.length) return;
      const miss = list.filter((r) => !fam.includes(r));
      miss.length ? push([sid, "household"], "warn", `${what}「${miss.join("、")}」不在戶籍謄本上；可能已分戶，請確認身分`)
        : push([sid, "household"], "ok", `${what}（${list.join("、")}）都在戶籍謄本上`);
    };
    if (all.policy) inFam([...new Set(all.policy.policies.flatMap((p) => p.beneficiaries).flatMap((b) => rels(b)))], "policy", "保單受益人");
    if (all.will) inFam(f("will").heirs || [], "will", "遺囑提到的繼承人");
    if (all.people) inFam(f("people").contacts || [], "people", "指定聯絡人");
    if (all.wish) inFam([f("wish").guardian, ...(f("wish").contacts || [])].filter(Boolean), "wish", "錄音提到的人");
    if (all.assets_list && all.tax) {
      const a = f("assets_list").real_estate, b = all.tax.taxable_real_estate;
      near(a, b) ? push(["assets_list", "tax"], "ok", `清單上的不動產課稅價值 ${fmt(a)} 元，與稅單一致`)
        : push(["assets_list", "tax"], "warn", `清單上的不動產 ${fmt(a)} 元和稅單 ${fmt(b)} 元不同，可能還有其他不動產或年度不同`);
    }
    if (all.assets_list) (f("assets_list").equity || []).forEach((e) =>
      push(["assets_list"], "info", `發現「${e.name}」股權，文件裡沒有它的價值；遺產稅依公司資產淨值計算，建檔時會請您補淨值`));
    const dx = f("medical").diagnosis_date;
    if (dx) [["will", "date", "遺囑"], ["trust", "signed", "信託契約"]].forEach(([sid, k, label]) => {
      const d = f(sid)[k]; if (!d) return;
      d < dx ? push([sid, "medical"], "ok", `${label}在 ${d} 訂立，早於診斷日 ${dx}，效力爭議較低`)
        : push([sid, "medical"], "warn", `${label}在診斷之後才訂立（${d}），日後可能被質疑意思能力，建議律師評估並保留醫師證明`);
    });
    if (dx && f("wish").recorded >= dx && f("medical").capable) push(["wish", "medical"], "info", "錄音在診斷之後錄製；醫師評估仍可表達意思，可作為意願佐證");
    if (all.will && all.wish && f("will").home_to && f("wish").keep_home)
      push(["will", "wish"], "ok", `遺囑把自住房屋留給${f("will").home_to}，錄音也說房子不要賣：方案不把房屋放進信託，兩者一致`);
    const sup = f("people").supervisor;
    if (sup && fam && fam.some((r) => r !== "本人" && sup.includes(r))) push(["people"], "warn", "監察人看起來是家屬，建議改由第三方擔任");
    return X;
  }
  function verify(slotId, doc, all) {
    const slot = SLOTS.find((s) => s.id === slotId), L = [], add = (lv, t) => L.push({ lv, t });
    if (!doc || doc.type === "unknown") { (doc ? doc.warnings : ["沒有內容"]).forEach((w) => add("warn", w)); return { status: "fail", lines: L }; }
    if (doc.type !== slot.expect) {
      const other = SLOTS.find((s) => s.expect === doc.type);
      add("warn", `這份看起來是「${TYPE_LABEL[doc.type]}」，不是「${slot.title}」`);
      return { status: "fail", lines: L, moveTo: other ? other.id : null };
    }
    add("ok", `文件種類正確：${TYPE_LABEL[doc.type]}`);
    doc.checks.forEach((c) => add("ok", c));
    doc.warnings.forEach((w) => add("warn", w));
    (doc.info || []).forEach((w) => add("info", w));
    const others = { ...all, [slotId]: doc };
    crossAll(others).filter((x) => x.slots.includes(slotId)).forEach((x) => add(x.lv, x.t));
    return { status: L.some((x) => x.lv === "warn") ? "issue" : "ok", lines: L };
  }

  /* ---------- 1c. 從文件帶入資訊，少問顧問 ---------- */
  function prefill(all) {
    const a = {}, src = {}, hint = {}, goals = {};
    const f = (id) => (all[id] && all[id].fields) || {};
    if (all.household) { a.spouse = !!f("household").spouse; a.children = f("household").children; src.spouse = src.children = "戶籍謄本"; }
    if (all.medical && f("medical").cognitive) { a.health = "early_cognitive"; a.consent = true; src.health = "診斷證明"; }
    if (f("wish").guardian) { a.guardian = f("wish").guardian; src.guardian = "意願錄音"; }
    if ((f("wish").contacts || []).length) { a.contacts = f("wish").contacts.join("、"); src.contacts = "意願錄音"; }
    if (f("wish").monthly) goals.care_monthly = f("wish").monthly;
    if (f("people").supervisor) { a.supervisor = f("people").supervisor; src.supervisor = "監察人資料"; }
    if ((f("people").contacts || []).length) { a.contacts = f("people").contacts.join("、"); src.contacts = "監察人資料"; }
    const eq = f("assets_list").equity || [];
    if (eq.length) hint.equity = `財產歸屬資料清單有 ${eq.map((e) => e.name).join("、")}（面額合計 ${wan(eq.reduce((s, e) => s + e.face, 0))}），請填公司淨值`;
    if (all.household) hint.children = "已分戶的子女不在謄本上，請向客戶確認";
    return { answers: a, src, hint, goals };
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
      if (d.type === "tax") reTaxable += d.taxable_real_estate || 0;
    }
    const al = docs.find((d) => d.type === "assets_list");
    if (!reTaxable && al && al.fields.real_estate) { reTaxable = al.fields.real_estate; notes.push("沒有稅單，不動產課稅價值改用財產歸屬資料清單"); }
    const tr = docs.find((d) => d.type === "trust");
    if (tr && tr.fields.funded) notes.push(`既有信託已交付「${tr.fields.assets_text}」，請確認沒有和對帳單重複計算`);
    return { assets, policies, reTaxable, notes };
  }
  function questions(profile, pre) {
    const q = qlist(profile);
    if (!pre) return q;
    return q.map((x) => {
      const keys = x.type === "gift" ? ["gift_amount"] : [x.key];
      const k = keys[0];
      return { ...x, src: pre.src[k] || null, hint: pre.hint[k] || null };
    });
  }
  function qlist(profile) {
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
    profile.policies.forEach((p) => (p.unknown_fields || []).forEach((f) => {
      const meta = POLICY_FIELDS[f] || { label: f, type: "text" };
      q.push({ key: policyKey(p.id, f), label: `保單「${p.name}」：${meta.label}`, type: "policy_flag", field: f, ftype: meta.type,
        why: "文件未載明（未知）。未確認前，這張保單不納入稅源與資金試算" });
    }));
    return q;
  }
  // 保單未知欄位：key 為 pf_<保單 id>_<欄位>
  const POLICY_FIELDS = {
    ill_at_issue: { label: "投保時是否已帶病", type: "bool" }, financed_by_loan: { label: "是否舉債投保", type: "bool" },
    single_premium: { label: "是否躉繳", type: "bool" }, premium_paid: { label: "累計已繳保費（元）", type: "num" },
    insured_age_at_issue: { label: "投保時被保險人年齡", type: "num" }, issue_date: { label: "契約生效日（YYYY-MM-DD）", type: "date" },
    beneficiaries: { label: "身故受益人（用頓號分隔）", type: "list" },
  };
  const policyKey = (id, f) => `pf_${id}_${f}`;
  // 顧問的答案 → 欄位值；回傳 undefined 代表仍未確認
  function policyValue(type, v) {
    if (v === undefined || v === null || v === "") return undefined;
    if (type === "bool") return v === true || v === "1" || v === "yes" ? true : v === false || v === "0" || v === "no" ? false : undefined;
    if (type === "num") { const n = Number(v); return Number.isFinite(n) && n >= 0 ? n : undefined; }
    if (type === "date") return /^\d{4}-\d{2}-\d{2}$/.test(String(v)) ? String(v) : undefined;
    if (type === "list") { const a = Array.isArray(v) ? v : String(v).split(/[、,，]/).map((s) => s.trim()).filter(Boolean); return a.length ? a : undefined; }
    return String(v);
  }
  // 依顧問確認結果分成可計算的保單與待確認的保單（待確認者不進入正式計算）
  function resolvePolicies(policies, ans) {
    const ok = [], pending = [];
    for (const p of policies) {
      const left = [], q = { ...p };
      for (const f of p.unknown_fields || []) {
        const v = policyValue((POLICY_FIELDS[f] || { type: "text" }).type, ans[policyKey(p.id, f)]);
        if (v === undefined) left.push(f); else q[f] = v;
      }
      if (left.length) pending.push({ id: p.id, name: p.name, unknown_fields: left });
      else { delete q.unknown_fields; ok.push(q); }
    }
    return { ok, pending };
  }
  const DEMO_ANSWERS = { re_market: 8000, equity: 5000, debt: 500, spouse: true, children: 2, gift_amount: 244, gift_date: "2025-06-01",
    gift_to: "長子", health: "early_cognitive", consent: true, guardian: "配偶", supervisor: "會計師 王小姐（虛構）", contacts: "配偶、長子、長女",
    // 示範答案：與 data/demo_client.json 相同（兩張保單投保時未帶病、未舉債），僅供範例文件使用
    pf_P1_ill_at_issue: false, pf_P1_financed_by_loan: false, pf_P2_ill_at_issue: false, pf_P2_financed_by_loan: false };

  function buildClient(profile, ans, monthly) {
    const assets = profile.assets.map((a) => ({ ...a }));
    if (profile.reTaxable > 0) assets.push({ id: "R1", name: "自住不動產", kind: "real_estate", market_value: Math.max(ans.re_market || 0, 0) * 1e4 || profile.reTaxable, taxable_value: profile.reTaxable, institution: "—", in_trust: false, liquid: false });
    if (ans.equity > 0) assets.push({ id: "Q1", name: "未上市公司股權", kind: "private_equity", market_value: ans.equity * 1e4, taxable_value: ans.equity * 1e4, institution: "—", in_trust: false, liquid: false });
    const gifts = ans.gift_amount > 0 && ans.gift_date ? [{ to: ans.gift_to || "子女", relation: "child", amount: ans.gift_amount * 1e4, gift_date: ans.gift_date }] : [];
    const contacts = (ans.contacts || "").split(/[、,，]/).map((s) => s.trim()).filter(Boolean);
    const pol = resolvePolicies(profile.policies, ans);
    return { id: "AG", name: "林ＯＯ", family: { spouse: !!ans.spouse, children: Number(ans.children) || 0 }, assets, liabilities: (ans.debt || 0) * 1e4,
      policies: pol.ok, pending_policies: pol.pending, gifts, wishes: { monthly_care_budget: monthly, voluntary_guardian: ans.guardian || null, trust_supervisor: ans.supervisor || null, designated_contacts: contacts } };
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
  function checklist(client, r, health, docs, na = [], issues = []) {
    const get = (t) => docs.find((d) => d.type === t), has = (t) => !!get(t), no = (id) => na.includes(id);
    const F = (t) => (get(t) || {}).fields || {};
    const opt = (id, label, note, missing) => [label, has(id) ? "完成" : no(id) ? "不適用" : "待補", has(id) ? note : no(id) ? "客戶表示沒有" : missing];
    const items = [
      ["身分證明文件（雙證件）", has("id") && F("id").second_id ? "完成" : "待補", has("id") ? (F("id").second_id ? `已核對：身分證、${F("id").second_id}` : "缺第二證件") : "尚未上傳"],
      ["戶籍謄本", has("household") ? "完成" : "待補", has("household") ? `配偶 ${F("household").spouse ? "1 位" : "無"}、同戶子女 ${F("household").children} 位，已帶入` : "尚未上傳；配偶與子女改由顧問填寫"],
      opt("assets_list", "國稅局財產歸屬資料清單", "已核對，並用來找出文件沒提到的財產", "建議上傳，用來找出漏報的不動產與公司投資"),
      ["財力資料：存款", has("deposit") ? "完成" : "待補", has("deposit") ? "已由對帳單建檔" : "未上傳存款對帳單"],
      ["財力資料：基金與債券", has("fund") || has("bond") ? "完成" : no("fund") && no("bond") ? "不適用" : "待補", has("fund") || has("bond") ? "已由庫存明細建檔" : no("fund") && no("bond") ? "客戶表示沒有" : "未上傳"],
      ["不動產課稅價值與市價", has("tax") || F("assets_list").real_estate ? "完成" : no("tax") ? "不適用" : "待補", has("tax") ? "課稅價值取自稅單，市價由顧問確認" : F("assets_list").real_estate ? "課稅價值取自財產歸屬資料清單，市價由顧問確認" : no("tax") ? "客戶表示沒有不動產" : "未上傳稅單"],
      ["保單資料", client.policies.length ? "完成" : no("policy") ? "不適用" : "待補", client.policies.length ? `${client.policies.length} 張保單已建檔` : no("policy") ? "客戶表示沒有保單" : "未上傳保單明細"],
      ...((client.pending_policies || []).length ? [["保單待確認", "需注意", `${client.pending_policies.map((p) => `「${p.name}」（${p.unknown_fields.map((f) => (POLICY_FIELDS[f] || { label: f }).label).join("、")}）`).join("；")}未確認，未納入稅源與資金試算`]] : []),
      ["客戶風險屬性（KYC 問卷）", "待補", "基金轉入信託前需完成，並確認適合度"],
    ];
    if (has("trust")) items.push(["既有信託契約", "完成", F("trust").kind === "預開型" && !F("trust").funded ? `${F("trust").trustee}預開型安養信託（${F("trust").signed} 簽約），本次直接交付財產` : `受託人 ${F("trust").trustee}；請確認已交付的財產沒有重複規劃`]);
    if (has("will")) items.push(["遺囑", "需注意", `${F("will").form || ""}遺囑（${F("will").date || "日期未載明"}）。請律師核對正本形式要件、特留分，以及和信託安排是否一致`]);
    else if (no("will")) items.push(["遺囑", "需注意", "客戶沒有遺囑：信託只管生前照顧，身後依法定繼承；建議轉介律師討論是否訂立"]);
    if (health === "early_cognitive") items.push(["醫師診斷證明", has("medical") ? "完成" : "待補", has("medical") ? `${F("medical").diagnosis}，診斷日 ${F("medical").diagnosis_date}` : "已確診但尚未上傳診斷證明"]);
    issues.forEach((x) => items.push([`文件核對：${x.item}`, "需注意", x.note]));
    if (has("wish")) items.push(["意願錄音或錄影", "完成", `${F("wish").recorded || ""} 錄製，作為意願佐證（不是遺囑）`]);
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
  function drafts(client, r, health, docs, asOf, na = [], issues = []) {
    const g = r.goals, w = client.wishes, sim = r.simulation;
    const F = (t) => ((docs.find((d) => d.type === t) || {}).fields) || null;
    const tr = F("trust"), wl = F("will"), ws = F("wish");
    const basis = tr && tr.kind === "預開型" && !tr.funded ? `\n本指示書依委託人於 ${tr.signed} 與受託人簽訂之預開型安養信託契約（${tr.contract_no || "契約編號待填"}）辦理信託財產交付，不另立新約。\n` : "";
    const funds = docs.filter((d) => d.type === "fund").flatMap((d) => d.items);
    const fundRatio = r.fund && funds.length ? r.fund / funds.reduce((s, f) => s + f.market_value, 0) : 0;
    const fundLines = funds.map((f) => `　・${f.name}：約 ${fmt(f.market_value * Math.min(fundRatio, 1))} 元`).join("\n");
    const contacts = w.designated_contacts.join("、") || "（待指定）";
    const ck = checklist(client, r, health, docs, na, issues);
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
華南銀行 顧問 敬上　${asOf}`;

    const trustDoc = `信託指示書草稿（需華南信託部與法務審閱）
${basis}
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
      ...(wl ? [`既有${wl.form || ""}遺囑（${wl.date || "日期未載明"}）：請核對正本形式要件${wl.form === "自書" ? "（全文親筆、年月日、簽名）" : ""}，確認特留分，以及信託終止後剩餘財產的歸屬與遺囑一致。`]
        : na.includes("will") ? ["客戶目前沒有遺囑：請評估是否訂立公證遺囑，安排信託終止後的剩餘財產。"] : []),
      ...(ws ? [`客戶意願錄音（${ws.recorded || "日期未載明"}）：可作為意定監護人選與照顧方式的意願佐證，不具遺囑效力。`] : []),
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

  const api = { SAMPLES, SLOTS, SLOT_SAMPLES, NEED, TYPE_LABEL, DEMO_ANSWERS, POLICY_FIELDS, policyKey, resolvePolicies, parseDoc, verify, crossAll, prefill, buildProfile, questions, buildClient, validateAnswers, checklist, drafts };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.WBAgent = api;
})(typeof window !== "undefined" ? window : globalThis);
