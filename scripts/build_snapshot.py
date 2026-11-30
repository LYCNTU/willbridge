"""產生前端離線資料 public/snapshot.js：網路或 API 不通時，Demo 仍能完整操作。

用法：python scripts/build_snapshot.py（每次改引擎或 data/ 後重跑）
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from willbridge.agent import dispatch, load_client  # noqa: E402

STEP = 10_000_000  # 拉桿每格 1,000 萬


def main() -> None:
    c = load_client()
    fund = next(a for a in c.assets if a.id == "A2").market_value
    dep = next(a for a in c.assets if a.id == "A1").market_value
    stress = {}
    for f in range(0, fund + 1, STEP):
        for d in range(0, dep + 1, STEP):
            stress[f"{f}|{d}"] = dispatch("incapacity_stress_test", {"move_to_trust": {"A2": f, "A1": d}})
    snap = {
        "client": c.to_dict(),
        "step": STEP,
        "stress": stress,
        "estate": dispatch("estate_tax_estimate", {"death_date": "2027-03-01"}),
        "lint": dispatch("tax_risk_lint", {}),
        "triggers": {s: dispatch("trigger_verify", {"scenario": s})
                     for s in ["none", "behavior_only", "docs_pending", "activated", "deceased"]},
        "actions": {f"{a}|{int(t)}": dispatch("check_action", {"action": a, "incapacitated": True, "in_trust": t})
                    for a in ["gift", "new_fund_purchase", "buy_insurance", "sell_real_estate", "monthly_payout"]
                    for t in [False, True]},
        "behavior": dispatch("behavior_scan", {}),
    }
    out = ROOT / "public" / "snapshot.js"
    out.write_text("window.WB_SNAPSHOT = " + json.dumps(snap, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB, {len(stress)} stress cases)")


if __name__ == "__main__":
    main()
