"""驗證／更新華南商品資料庫（public/data/hncb-catalog.json）。

用法：
    python scripts/validate_catalog.py                      # 檢查目前的 JSON
    python scripts/validate_catalog.py --from-json 新檔.json  # 先檢查新檔，通過才覆蓋 public/data/hncb-catalog.json

檢查項目（不通過就不更新）：
  - 三個分類都存在：funds / insurance / trusts
  - 必要欄位存在（基金代號、基金名稱、計價幣別、RR、Agent用途、查詢日期；保險與信託的內部ID、名稱、類型、查詢日期）
  - ID 不重複；RR 格式為 RR1–RR5 或空值；費率為小數（> 1 會提出警告，前端會視為百分數換算）
  - 查詢日期格式 YYYY-MM-DD；來源 URL 為 https
  - 基金「Agent用途（設計標籤）」能對應到 public/catalog.js 的 RULES.fundTag（否則該基金無法媒合任何資金桶）
不檢查也不宣稱：現行銷售狀態（資料庫本身標示「待核」，前端一律最多列為 pending_verification）。
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "public" / "data" / "hncb-catalog.json"
FUND_TAGS = ["短期流動性", "中期固定收益", "中長期分散配置", "長期成長", "信用風險部位"]
REQ = {
    "funds": ["基金代號", "基金名稱（簡稱；警語另列）", "計價幣別", "RR", "Agent用途（設計標籤）", "查詢日期"],
    "insurance": ["內部ID", "承保公司", "商品名稱", "保險類型", "查詢日期"],
    "trusts": ["內部ID", "信託商品／服務", "類別", "查詢日期"],
}
ID = {"funds": "基金代號", "insurance": "內部ID", "trusts": "內部ID"}


def validate(d):
    errors, warns = [], []
    for cat, req in REQ.items():
        rows = d.get(cat)
        if not isinstance(rows, list) or not rows:
            errors.append(f"缺少分類 {cat}")
            continue
        ids = [r.get(ID[cat]) for r in rows]
        dup = {i for i in ids if ids.count(i) > 1}
        if dup:
            errors.append(f"{cat} ID 重複：{sorted(dup)}")
        for r in rows:
            rid = r.get(ID[cat])
            for k in req:
                if k not in r:
                    errors.append(f"{cat} {rid} 缺少欄位「{k}」")
            q = r.get("查詢日期")
            if q and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(q)):
                errors.append(f"{cat} {rid} 查詢日期格式錯誤：{q}")
            for k, v in r.items():
                if "URL" in k and v and not str(v).startswith("https://"):
                    warns.append(f"{cat} {rid} {k} 不是 https：{v}")
            if cat == "funds":
                rr = r.get("RR")
                if rr is not None and not re.match(r"^RR[1-5]$", str(rr)):
                    errors.append(f"基金 {rid} RR 格式錯誤：{rr}")
                for k in ("申購費率（公示）", "最高管理年費", "保管費率"):
                    v = r.get(k)
                    if isinstance(v, (int, float)) and v > 1:
                        warns.append(f"基金 {rid} {k}={v} > 1，前端會視為百分數換算")
                tag = r.get("Agent用途（設計標籤）") or ""
                if not any(t in tag for t in FUND_TAGS):
                    warns.append(f"基金 {rid} 用途標籤「{tag}」無法對應資金桶（不會出現在任何媒合結果）")
    return errors, warns


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-json", help="新的資料庫 JSON；驗證通過才覆蓋 public/data/hncb-catalog.json")
    a = ap.parse_args()
    src = Path(a.from_json) if a.from_json else TARGET
    d = json.loads(src.read_text(encoding="utf-8"))
    errors, warns = validate(d)
    counts = {k: len(d.get(k) or []) for k in REQ}
    print(f"來源 {src}：as_of={d.get('as_of')}，{counts}，合計 {sum(counts.values())} 項")
    for w in warns:
        print("警告：", w)
    for e in errors:
        print("錯誤：", e)
    if errors:
        sys.exit(1)
    if a.from_json:
        shutil.copyfile(src, TARGET)
        print(f"已更新 {TARGET}")
    print("驗證通過")


if __name__ == "__main__":
    main()
