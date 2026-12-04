"""Vercel Python 函式：/api/agent（第二批）。

GET  /api/agent → {"online", "configured", "connection_verified": false, ...}
     online／configured 只代表已設定 BEDROCK_MODEL_ID，不代表已連線成功。
POST /api/agent  {"message": "...", "client_id": "...", "member_id": "...", "scenario_id": "..."}
  - client_id 必填；家戶詳細模式另需 member_id 與 scenario_id；先驗證，再判斷是否已設定 Bedrock。
  - 每次請求都是新的對話與 ToolSession，不沿用其他客戶的對話或結果。
  - 回答中的金額必須引用工具結果 [R#]；核對失敗時回答放在 answer_unverified。
需要在 Vercel 專案設定環境變數：AWS_ACCESS_KEY_ID、AWS_SECRET_ACCESS_KEY、（臨時憑證另加 AWS_SESSION_TOKEN）、
AWS_REGION、BEDROCK_MODEL_ID；可選 WILLBRIDGE_API_TOKEN（請求標頭 X-WillBridge-Token）。
沒設定 BEDROCK_MODEL_ID 時回傳 503 offline，前端改用離線模式。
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
        self._send(200, svc.agent_status())

    def do_POST(self):
        if not svc.check_token(self.headers):
            return self._send(401, svc.error_body("unauthorized", "缺少或錯誤的存取權杖"))
        try:
            req = svc.parse_body(self.headers, self.rfile)
        except svc.ApiError as e:
            return self._send(e.status, svc.error_body(e.code, e.message))
        try:
            status, body = svc.handle_agent_request(req)
        except Exception:  # noqa: BLE001 - never leak internals
            status, body = 500, svc.error_body("internal_error", "伺服器內部錯誤")
        self._send(status, body)
