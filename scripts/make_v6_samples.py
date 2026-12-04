"""產生 V6 測試用虛構健康文件（全部為虛構人物與數值，非真實個人資料）。

用法（Windows，需要 Microsoft Edge 與 Pillow）：
    python scripts/make_v6_samples.py
輸出 public/samples/v6/：
  photo_report_D.jpg   手機拍攝風格的健檢表格照片（多年度欄位、傾斜、陰影）→ 走 Bedrock 影像辨識
  blurry_I.jpg         同一張照片但模糊、低解析 → 應被畫質檢查標示「模糊，建議重拍」
  scan_report_E.pdf    掃描型 PDF（只有影像、沒有文字層，2 頁）→ 轉影像後辨識
  lab_table_F.pdf      表格版文字型 PDF：參考值在數值之前、SI 單位（mmol/L、µmol/L、mmol/mol）
  report_G_2024.pdf    同一位客戶兩年的報告 → 趨勢分析
  report_G_2026.pdf
  missing_report_H.pdf 缺少血脂與腎功能、其中一項沒有單位 → 缺漏與待確認
"""
import html
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "public" / "samples" / "v6"
EDGE = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]
FOOT = "虛構示範文件，僅供 WillBridge 黑客松測試，非真實個人資料"

CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: "Microsoft JhengHei", "Noto Sans TC", sans-serif; font-size: 12pt; color: #222; margin: 0; }
.sheet { padding: 28px 34px; background: #fff; }
h1 { font-size: 18pt; margin: 0 0 4mm; border-bottom: 2px solid #1d5c8c; padding-bottom: 2mm; }
h2 { font-size: 13pt; margin: 5mm 0 2mm; color: #1d5c8c; }
p { margin: 1.5mm 0; }
table { border-collapse: collapse; width: 100%; font-size: 11.5pt; }
th, td { border: 1px solid #999; padding: 4px 6px; text-align: left; }
th { background: #eef3f8; }
.flag { color: #b00020; font-weight: bold; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
.foot { margin-top: 8mm; font-size: 9pt; color: #777; }
"""


def doc(title, body):
    return f'<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>{html.escape(title)}</title><style>{CSS}</style><body>{body}</body></html>'


def table(head, rows):
    th = "".join(f"<th>{html.escape(h)}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f'<td{" class=flag" if str(c).endswith(("H", "L")) and len(str(c)) <= 2 else ""}>{html.escape(str(c))}</td>' for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>"


# ---------- D：照片（多年度欄位） ----------
D_HTML = doc("健康檢查結果 D", f"""<div class="sheet"><h1>健康檢查結果報告（虛構示範）</h1>
<p>姓名：示範客戶 D　性別：女　年齡：72　病歷號：DEMO-0000</p><p>本次檢查日期：2026/09/18　檢查單位：示範醫院健康管理中心</p>
<h2>檢驗結果（含前次比較）</h2>
{table(["檢驗項目", "2025/09/20", "2026/09/18", "單位", "參考值", "判讀"], [
    ["收縮壓", "138", "146", "mmHg", "<130", "H"],
    ["舒張壓", "82", "86", "mmHg", "<85", "H"],
    ["空腹血糖", "104", "112", "mg/dL", "70-99", "H"],
    ["糖化血色素 HbA1c", "5.9", "6.1", "%", "4.0-5.6", "H"],
    ["總膽固醇", "212", "224", "mg/dL", "<200", "H"],
    ["低密度脂蛋白 LDL-C", "128", "141", "mg/dL", "<130", "H"],
    ["高密度脂蛋白 HDL-C", "55", "52", "mg/dL", ">50", ""],
    ["三酸甘油酯 TG", "130", "148", "mg/dL", "<150", ""],
    ["肌酸酐 Creatinine", "0.9", "1.0", "mg/dL", "0.5-0.9", "H"],
    ["腎絲球過濾率 eGFR", "66", "57", "mL/min/1.73m²", ">60", "L"],
    ["身體質量指數 BMI", "24.8", "25.6", "kg/m²", "18.5-24", "H"],
])}
<h2>醫師建議</h2><p>血壓與腎功能較去年變差，建議三個月內至腎臟科及家醫科追蹤。</p>
<p>本次未進行長者功能評估（認知、行動）。</p>
<div class="foot">{FOOT}</div></div>""")

# ---------- E：掃描型（2 頁） ----------
E_PAGES = [
    f"""<div class="sheet"><h1>成人預防保健檢查結果（虛構示範）</h1><p>受檢者：示範客戶 E　性別：男　年齡：69</p><p>檢查日期：2026/08/05　檢查單位：示範診所</p>
<h2>一、身體量測</h2>{table(["項目", "結果", "單位", "參考值"], [["身高", "168", "cm", ""], ["體重", "71", "kg", ""], ["BMI", "25.2", "kg/m²", "18.5-24"], ["腰圍", "92", "cm", "<90"], ["血壓", "152/94", "mmHg", "<130/85"]])}
<h2>二、血液檢查</h2>{table(["項目", "結果", "單位", "參考值"], [["空腹血糖", "126", "mg/dL", "70-99"], ["總膽固醇", "198", "mg/dL", "<200"], ["LDL-C", "121", "mg/dL", "<130"], ["HDL-C", "44", "mg/dL", ">40"], ["三酸甘油酯", "162", "mg/dL", "<150"]])}
<div class="foot">{FOOT}　第 1 頁／共 2 頁</div></div>""",
    f"""<div class="sheet"><h2>三、腎功能與其他</h2>{table(["項目", "結果", "單位", "參考值"], [["肌酸酐", "1.3", "mg/dL", "0.7-1.3"], ["eGFR", "56", "mL/min/1.73m²", ">60"], ["尿蛋白", "+", "", "陰性"], ["尿酸", "7.9", "mg/dL", "3.5-7.2"]])}
<h2>四、長者功能評估（ICOPE）</h2><p>認知：正常　行動：起立行走測試 14 秒（需注意）　營養：正常　視力：需追蹤　聽力：正常　憂鬱：正常</p>
<h2>醫師建議</h2><p>疑似高血壓與血糖偏高，請至家醫科確認診斷；腎功能輕度下降，建議半年後複查。</p>
<div class="foot">{FOOT}　第 2 頁／共 2 頁</div></div>""",
]

# ---------- F：表格版（參考值在前、SI 單位） ----------
F_HTML = doc("檢驗報告 F", f"""<div class="page"><div class="sheet"><h1>檢驗報告單（虛構示範）</h1>
<p>受檢者：示範客戶 F　性別：女　年齡：66　採檢日期：2026/11/03</p>
<h2>生化檢驗</h2>
{table(["檢驗項目", "參考區間", "結果", "單位", "註記"], [
    ["空腹血糖 Glucose AC", "3.9-5.5", "6.8", "mmol/L", "H"],
    ["糖化血色素 HbA1c", "20-42", "47", "mmol/mol", "H"],
    ["總膽固醇 T-CHO", "<5.2", "6.1", "mmol/L", "H"],
    ["低密度脂蛋白 LDL-C", "<3.4", "4.2", "mmol/L", "H"],
    ["高密度脂蛋白 HDL-C", ">1.3", "1.2", "mmol/L", "L"],
    ["三酸甘油酯 TG", "<1.7", "1.9", "mmol/L", "H"],
    ["肌酸酐 Creatinine", "45-84", "88", "µmol/L", "H"],
    ["尿酸 Uric Acid", "155-357", "381", "µmol/L", "H"],
])}
<p>血壓 134/82 mmHg　BMI 23.1</p>
<div class="foot">{FOOT}　第 1 頁／共 2 頁</div></div></div>
<div class="page"><div class="sheet"><h2>醫師建議</h2><p>血糖與血脂偏高，建議至新陳代謝科追蹤；腎功能請三個月後複查。</p>
<p>家族史：母親糖尿病。吸菸：無。</p><div class="foot">{FOOT}　第 2 頁／共 2 頁</div></div></div>""")


def g_doc(year, age, v):
    return doc(f"健康檢查 G {year}", f"""<div class="page"><div class="sheet"><h1>{year} 年度健康檢查報告（虛構示範）</h1>
<p>受檢者：示範客戶 G　性別：男　年齡：{age}</p><p>檢查日期：{v['date']}　檢查單位：示範健檢中心</p>
<h2>身體量測與檢驗</h2>
<p>血壓 {v['bp']} mmHg</p><p>BMI {v['bmi']}</p>
<p>空腹血糖 (FPG) {v['fpg']} mg/dL</p><p>糖化血色素 HbA1c {v['a1c']} %</p>
<p>低密度脂蛋白膽固醇 LDL-C {v['ldl']} mg/dL</p><p>高密度脂蛋白膽固醇 HDL-C {v['hdl']} mg/dL</p>
<p>肌酸酐 Creatinine {v['cr']} mg/dL</p><p>腎絲球過濾率 eGFR {v['egfr']}</p>
<div class="foot">{FOOT}　第 1 頁／共 2 頁</div></div></div>
<div class="page"><div class="sheet"><h2>醫師建議</h2><p>{v['advice']}</p><div class="foot">{FOOT}　第 2 頁／共 2 頁</div></div></div>""")


G = {
    "2024": (68, dict(date="2024/10/15", bp="134/84", bmi="26.1", fpg="106", a1c="5.9", ldl="138", hdl="46", cr="0.9", egfr="79", advice="血糖與血脂略高，建議調整飲食並增加運動，一年後複查。")),
    "2026": (70, dict(date="2026/10/20", bp="151/93", bmi="27.4", fpg="132", a1c="6.7", ldl="161", hdl="41", cr="1.2", egfr="58", advice="血壓、血糖較前次明顯上升，腎功能下降，建議儘速至家醫科與腎臟科追蹤，評估藥物治療。")),
}

H_HTML = doc("健康檢查 H", f"""<div class="page"><div class="sheet"><h1>社區健康檢查紀錄（虛構示範）</h1>
<p>受檢者：示範客戶 H　性別：女　年齡：74　檢查日期：2026/09/30</p>
<h2>量測結果</h2><p>血壓 128/78 mmHg</p><p>BMI 21.8</p><p>空腹血糖 96 mg/dL</p><p>總膽固醇 210</p>
<p>（本次未抽血檢驗血脂分項與腎功能）</p>
<h2>備註</h2><p>本表僅記錄社區篩檢項目，未包含長者功能評估。</p>
<div class="foot">{FOOT}</div></div></div>""")


def edge_path():
    e = next((e for e in EDGE if Path(e).exists()), None) or shutil.which("msedge")
    if not e:
        raise SystemExit("找不到 Microsoft Edge")
    return e


def wait(out):
    for _ in range(120):
        if out.exists() and out.stat().st_size > 0:
            time.sleep(1)
            return
        time.sleep(0.5)
    raise SystemExit(f"Edge 沒有產生 {out}")


def edge_pdf(edge, tmp, name, content):
    src = Path(tmp) / (name + ".html"); src.write_text(content, encoding="utf-8")
    out = OUT / (name + ".pdf"); out.unlink(missing_ok=True)
    subprocess.run([edge, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={tmp}\\edge", f"--print-to-pdf={out}", src.as_uri()], check=True, timeout=120)
    wait(out); return out


def edge_png(edge, tmp, name, content, size=(1000, 1300)):
    src = Path(tmp) / (name + ".html"); src.write_text(content, encoding="utf-8")
    out = Path(tmp) / (name + ".png")
    subprocess.run([edge, "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={tmp}\\edge", f"--window-size={size[0]},{size[1]}", f"--screenshot={out}", src.as_uri()], check=True, timeout=120)
    wait(out); return Image.open(out).convert("RGB")


def photo_effect(img):
    """模擬手機拍攝：桌面背景、輕微傾斜、左上亮右下暗。"""
    W, H = img.size
    bg = Image.new("RGB", (int(W * 1.18), int(H * 1.14)), (120, 98, 76))
    rot = img.rotate(-1.5, expand=True, fillcolor=(120, 98, 76), resample=Image.BICUBIC)
    bg.paste(rot, ((bg.width - rot.width) // 2, (bg.height - rot.height) // 2))
    shade = Image.new("L", bg.size, 0); d = ImageDraw.Draw(shade)
    for i in range(0, bg.width + bg.height, 8):
        d.line([(i, 0), (0, i)], fill=int(70 * i / (bg.width + bg.height)), width=8)
    dark = ImageEnhance.Brightness(bg).enhance(0.72)
    return Image.composite(dark, bg, shade)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    edge = edge_path()
    with tempfile.TemporaryDirectory() as tmp:
        d = photo_effect(edge_png(edge, tmp, "d", D_HTML, (1000, 860)))
        d.save(OUT / "photo_report_D.jpg", quality=86); print("photo_report_D.jpg", (OUT / "photo_report_D.jpg").stat().st_size)
        blur = d.resize((d.width // 2, d.height // 2)).filter(ImageFilter.GaussianBlur(3.2))
        blur.save(OUT / "blurry_I.jpg", quality=70); print("blurry_I.jpg", (OUT / "blurry_I.jpg").stat().st_size)
        pages = []
        for i, pg in enumerate(E_PAGES):
            im = edge_png(edge, tmp, f"e{i}", doc("E", pg), (1000, 1300)).convert("L")
            im = im.rotate(0.8, expand=False, fillcolor=255, resample=Image.BICUBIC)   # 掃描歪斜
            pages.append(ImageEnhance.Contrast(im).enhance(1.15).convert("RGB"))
        pages[0].save(OUT / "scan_report_E.pdf", save_all=True, append_images=pages[1:], resolution=120); print("scan_report_E.pdf", (OUT / "scan_report_E.pdf").stat().st_size)
        for name, content in [("lab_table_F", F_HTML), ("report_G_2024", g_doc("2024", *G["2024"])), ("report_G_2026", g_doc("2026", *G["2026"])), ("missing_report_H", H_HTML)]:
            o = edge_pdf(edge, tmp, name, content); print(o.name, o.stat().st_size)


if __name__ == "__main__":
    main()
