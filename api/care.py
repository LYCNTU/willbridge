"""Vercel Python 函式：/api/care（照護引擎橋接，huanan.html 使用）。

GET  /api/care → 橋接層說明與可用動作
POST /api/care {"action": "rates", "room": "residential_double"}
      → 有來源的照護費用資料庫月費（care_costs），供瀏覽器放進 costOverrides
POST /api/care {"action": "pipeline", "scenarioId": "D", "careGrowth": 0.04, "cms": 5,
                "schedule": [{"months": 36, "grossMonthly": 49000}, ...]}
      → 以 care_pipeline 計算逐月照護資金需求（今日幣值）、限制與給付狀態

- 不呼叫 Bedrock，不使用 AWS 憑證；只重用 willbridge/care_bridge.py。
- 權杖：設定 WILLBRIDGE_API_TOKEN 後需帶 X-WillBridge-Token（與 /api/plan 等一致）。
- 請求大小與 JSON 驗證沿用 svc.parse_body（上限 256 KB）；欄位範圍由 care_bridge 驗證。
- 錯誤：驗證訊息是本模組寫的固定說明；其他例外只回類型名稱。
注意：scripts/dev_server.py 會把這裡的方法套用到自己的 handler 上，所以方法內只使用 self._send、self.headers、self.rfile。
"""
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from willbridge import api_service as svc  # noqa: E402
from willbridge import care_bridge  # noqa: E402


def drain_body(headers, rfile, limit=svc.MAX_BODY_BYTES) -> None:
    """未驗證就回 401 時，先讀掉（有上限的）請求內容，但完全不解析、不使用。

    原因：BaseHTTPRequestHandler 是 HTTP/1.0，回應後立刻關閉連線；如果 client 的 POST 內容還留在接收緩衝區，
    Windows 關閉 socket 時會送出 RST，client 端就會得到 ConnectionAbortedError（WinError 10053）而收不到 401。
    超過上限的請求不讀（避免未驗證的請求耗用資源）。權杖檢查仍在讀取內容之前。
    模組層級函式：scripts/dev_server.py 會把 handler 的方法套用到別的物件上，所以不能是類別方法。
    """
    try:
        n = int(headers.get("Content-Length", 0))
    except (TypeError, ValueError):
        return
    if 0 < n <= limit:
        rfile.read(n)


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not svc.check_token(self.headers):
            return self._send(401, svc.error_body("unauthorized", "缺少或錯誤的存取權杖"))
        self._send(200, care_bridge.describe())

    def do_POST(self):
        if not svc.check_token(self.headers):
            drain_body(self.headers, self.rfile)  # 先讀掉內容再回 401，避免 Windows 連線被 RST（見 drain_body）；內容不解析、不使用
            return self._send(401, svc.error_body("unauthorized", "缺少或錯誤的存取權杖"))
        try:
            req = svc.parse_body(self.headers, self.rfile)
        except svc.ApiError as e:
            return self._send(e.status, svc.error_body(e.code, e.message))
        try:
            action = req.get("action")
            if action == "rates":
                room = req.get("room", care_bridge.DEFAULT_ROOM)
                if not isinstance(room, str):
                    raise ValueError("room 需為字串")
                return self._send(200, {"ok": True, **care_bridge.price_rates(room)})
            if action == "pipeline":
                return self._send(200, {"ok": True, **care_bridge.run_pipeline(req)})
            return self._send(400, svc.error_body("unknown_action", "action 需為 rates 或 pipeline"))
        except ValueError as e:  # 驗證訊息由 care_bridge／care_pipeline 以固定中文寫成，不含客戶資料以外的內容
            self._send(400, svc.error_body("invalid_request", str(e)[:300]))
        except Exception as e:  # noqa: BLE001 - 不回傳原始例外文字
            self._send(500, svc.error_body("internal_error", f"伺服器內部錯誤（{type(e).__name__}）"))
