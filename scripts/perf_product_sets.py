"""量測「單次」照護資金與金融商品組合 API 呼叫的耗時（不是整套測試的耗時）。

用法（在專案根目錄）：
    py -B scripts/perf_product_sets.py                       # 後端函式路徑（與 /api/tool 相同的驗證與調度，不含 HTTP）
    py -B scripts/perf_product_sets.py --directions A,C      # 快速展示範圍
    py -B scripts/perf_product_sets.py --http http://127.0.0.1:8000   # 經由本機 dev_server 的 HTTP 呼叫
每次呼叫都建立新的 ToolSession，所以包含 care_pipeline 計算；模擬次數與所有假設都使用正式預設值，不做任何調整。
Vercel 函式上限為 vercel.json 的 maxDuration（目前 60 秒），請以「單次」數字比較。
"""
import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from willbridge import api_service as svc  # noqa: E402

CTX = {"client_id": "zhang_handout_2026", "member_id": "mr", "scenario_id": "sim_mr_dementia_at_70"}


def call_local(name, args):
    t = time.perf_counter()
    status, body = svc.handle_tool_request({**CTX, "name": name, "args": args})
    return time.perf_counter() - t, status, body


def call_http(base, name, args):
    req = urllib.request.Request(f"{base}/api/tool", data=json.dumps({**CTX, "name": name, "args": args}).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    t = time.perf_counter()
    try:
        with opener.open(req, timeout=600) as r:
            status, body = r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        status, body = e.code, json.loads(e.read())
    return time.perf_counter() - t, status, body


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--directions", default="A,B,C,D,E")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--http", default=None, help="例如 http://127.0.0.1:8000")
    a = ap.parse_args()
    dirs = [d.strip() for d in a.directions.split(",") if d.strip()]
    call = (lambda n, x: call_http(a.http.rstrip("/"), n, x)) if a.http else call_local
    print(f"路徑：{'HTTP ' + a.http if a.http else '後端函式（不含 HTTP）'}；方向：{dirs}；重複 {a.repeat} 次")
    sec, st, body = call("care_funding_pipeline", {})
    print(f"care_funding_pipeline：{sec:.2f} 秒（HTTP {st}，ok={body.get('ok')}）")
    times = []
    for i in range(a.repeat):
        sec, st, body = call("product_sets_plan", {"directions": dirs})
        times.append(sec)
        err = body.get("error")
        print(f"product_sets_plan 第 {i + 1} 次：{sec:.2f} 秒（HTTP {st}，ok={body.get('ok')}"
              + (f"，錯誤 {err}" if err else f"，可行方案 {body['data']['feasible_sets']}") + "）")
    print(f"單次 product_sets_plan：最短 {min(times):.2f} 秒、中位數 {statistics.median(times):.2f} 秒、最長 {max(times):.2f} 秒")
    print("比較基準：vercel.json maxDuration = 60 秒（單次函式呼叫上限）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
