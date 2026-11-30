"""比對 Python 引擎與瀏覽器版 public/engine.js 的結果是否一致（需要 Node.js）。

用法：python scripts/parity_check.py
"""
import json
import subprocess
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from willbridge.agent import load_client  # noqa: E402
from willbridge.planning import plan  # noqa: E402

CASES = [
    ({}, {}, "early_cognitive", True),
    ({"care_monthly": 120000, "care_years": 10}, {"sims": 400}, "healthy", True),
    ({"care_monthly": 300000, "care_years": 20, "keep_home": False}, {"sims": 400}, "early_cognitive", False),
]


def main() -> int:
    c = load_client()
    payload = {"client": asdict(c), "cases": CASES}
    js = f"""
const WB = require({json.dumps(str(ROOT / 'public' / 'engine.js'))});
const p = {json.dumps(payload, ensure_ascii=False)};
const out = p.cases.map(([g, a, h, t]) => WB.plan(p.client, g, a, h, "2026-12-01", t));
process.stdout.write(JSON.stringify(out));
"""
    js_out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    ok = True
    for (g, a, h, t), j in zip(CASES, js_out):
        py = plan(c, g, a, h, date(2026, 12, 1), t)
        checks = {
            "need_pv": (py["need_pv"], j["need_pv"], 1),
            "trust_total": (py["trust_total"], j["trust_total"], 0),
            "success_prob": (py["simulation"]["success_prob"], j["simulation"]["success_prob"], 0.002),
            "median_years": (py["simulation"]["median_years"], j["simulation"]["median_years"], 0.11),
            "p50_y10": (py["simulation"]["bands"][10]["p50"], j["simulation"]["bands"][10]["p50"], 1000),
            "affected_after": (py["stress_after"]["affected_share"], j["stress_after"]["affected_share"], 0),
            "revenue": (py["revenue"]["total_annual"], j["revenue"]["total_annual"], 1),
        }
        if t:
            checks["estate_tax"] = (py["tax"]["estate_tax_conservative"], j["tax"]["estate_tax_conservative"], 0)
        for k, (x, y, tol) in checks.items():
            good = abs(x - y) <= tol
            ok &= good
            print(f"{'OK ' if good else 'BAD'} {k:<15} py={x} js={y}")
        print("---")
    print("PARITY OK" if ok else "PARITY FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
