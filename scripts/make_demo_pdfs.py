"""產生三份虛構示範健檢報告 PDF（多頁、文字型），供 AC04「真實 PDF 解析」使用。

用法（Windows，需要 Microsoft Edge）：
    python scripts/make_demo_pdfs.py
輸出：public/samples/health_report_{A,B,C}.pdf
內容來源：public/samples/health_report_{A,B,C}.txt（同一份虛構資料，避免兩份不一致）。
"""
import html
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "public" / "samples"
EDGE = [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"]

ADVICE = {
    "A": ["各項檢查大致在參考範圍內。", "建議維持規律運動與均衡飲食，每年定期接受成人預防保健服務。"],
    "B": ["血壓、空腹血糖、糖化血色素、低密度脂蛋白偏高，體重過重。", "建議三個月內至家醫科或新陳代謝科追蹤，評估是否需要藥物治療。", "建議減重、減少精緻糖與飽和脂肪攝取，每週運動至少一百五十分鐘。"],
    "C": ["生化檢查大致在參考範圍內。", "長者功能評估：認知與行動功能異常，近半年曾跌倒。", "建議轉介神經內科或記憶門診進一步評估，並安排居家環境防跌改善。", "建議家屬共同參與後續照護安排。"],
}

CSS = """
@page { size: A4; margin: 18mm 16mm; }
body { font-family: "Microsoft JhengHei", "Noto Sans TC", sans-serif; font-size: 12pt; color: #222; }
h1 { font-size: 18pt; margin: 0 0 4mm; border-bottom: 2px solid #c8102e; padding-bottom: 2mm; }
h2 { font-size: 13pt; margin: 6mm 0 2mm; color: #c8102e; }
p { margin: 1.6mm 0; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
.foot { margin-top: 10mm; font-size: 9pt; color: #777; }
.box { border: 1px solid #ccc; padding: 3mm 4mm; border-radius: 2mm; }
"""


def build(key: str) -> str:
    lines = (SAMPLES / f"health_report_{key}.txt").read_text(encoding="utf-8").splitlines()
    title, head = lines[0], [l for l in lines[1:3]]
    body = [l for l in lines[3:] if l.strip()]
    icope_i = next((i for i, l in enumerate(body) if "ICOPE" in l), len(body))
    physical = [l for l in body[:icope_i] if any(k in l for k in ("身高", "BMI", "腰圍", "血壓", "吸菸"))]
    labs = [l for l in body[:icope_i] if l not in physical]
    icope = body[icope_i:]
    P = lambda ls: "".join(f"<p>{html.escape(l)}</p>" for l in ls)
    foot = lambda n: f'<div class="foot">示範健檢中心　虛構示範文件，僅供 WillBridge 黑客松展示　第 {n} 頁</div>'
    pages = [
        f'<div class="page"><h1>{html.escape(title)}</h1><div class="box">{P(head)}</div><h2>一、身體量測與生活習慣</h2>{P(physical)}{foot(1)}</div>',
        f'<div class="page"><h2>二、血液與尿液檢查</h2>{P(labs)}{foot(2)}</div>',
        f'<div class="page"><h2>三、長者功能評估與醫師建議</h2>{P(icope) if icope else "<p>本次未進行長者功能評估。</p>"}<h2>醫師建議</h2>{P(ADVICE[key])}{foot(3)}</div>',
    ]
    return f'<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>{html.escape(title)}</title><style>{CSS}</style><body>{"".join(pages)}</body></html>'


def main():
    edge = next((e for e in EDGE if Path(e).exists()), None) or shutil.which("msedge")
    if not edge:
        raise SystemExit("找不到 Microsoft Edge，無法產生 PDF")
    with tempfile.TemporaryDirectory() as tmp:
        for key in "ABC":
            (SAMPLES / f"health_report_{key}.pdf").unlink(missing_ok=True)
            src = Path(tmp) / f"r{key}.html"
            src.write_text(build(key), encoding="utf-8")
            out = SAMPLES / f"health_report_{key}.pdf"
            subprocess.run([edge, "--headless", "--disable-gpu", "--no-pdf-header-footer", f"--user-data-dir={tmp}\\edge",
                            f"--print-to-pdf={out}", src.as_uri()], check=True, timeout=120)
            # Edge 啟動器可能先結束、由子程序寫檔：等待輸出完成
            for _ in range(120):
                if out.exists() and out.stat().st_size > 0:
                    time.sleep(1)
                    break
                time.sleep(0.5)
            print(out, out.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
