"""Vercel Python 函式：/api/tool（第二批）。

GET  /api/tool → 工具清單、各模式的 Agent 工具、示範客戶清單、安全模式
POST /api/tool  {"client_id": "...", "member_id": "...", "scenario_id": "...", "name": "...", "args": {...}, "detail": "summary|full"}
  - client_id 必填；家戶詳細模式另需 member_id 與 scenario_id；缺少或未知時回 400，不會預設任何客戶。
  - args 不可含客戶識別、保單、照護階段或計算結果（回 400 forbidden_argument）。
  - 驗證與調度在 willbridge/api_service.py 與 willbridge/toolkit.py；與 /api/agent 共用同一套工具。
注意：scripts/dev_server.py 會把這裡的方法套用在自己的 handler 上執行，所以方法內只使用 self._send 與標準屬性。
"""
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from willbridge import api_service as svc  # noqa: E402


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
        self._send(200, svc.tool_index())

    def do_POST(self):
        if not svc.check_token(self.headers):
            return self._send(401, svc.error_body("unauthorized", "缺少或錯誤的存取權杖"))
        try:
            req = svc.parse_body(self.headers, self.rfile)
        except svc.ApiError as e:
            return self._send(e.status, svc.error_body(e.code, e.message))
        try:
            status, body = svc.handle_tool_request(req)
        except Exception:  # noqa: BLE001 - never leak internals
            status, body = 500, svc.error_body("internal_error", "伺服器內部錯誤")
        self._send(status, body)
