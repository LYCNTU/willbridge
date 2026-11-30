"""產生前端離線資料 public/snapshot.js：網路或 API 不通時，Demo 仍能完整操作。

用法：python scripts/build_snapshot.py（每次改引擎或 data/ 後重跑）
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from willbridge.agent import dispatch, load_client  # noqa: E402



def main() -> None:
    c = load_client()
    snap = {
        "client": c.to_dict(),
        "triggers": {s: dispatch("trigger_verify", {"scenario": s})
                     for s in ["none", "behavior_only", "docs_pending", "activated", "deceased"]},
        "behavior": dispatch("behavior_scan", {}),
    }
    out = ROOT / "public" / "snapshot.js"
    out.write_text("window.WB_SNAPSHOT = " + json.dumps(snap, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
