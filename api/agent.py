"""Vercel Python 函式：POST /api/agent  {"message": "..."} → Bedrock Agent 回答與工具呼叫紀錄。

需要在 Vercel 專案設定環境變數：AWS_ACCESS_KEY_ID、AWS_SECRET_ACCESS_KEY、
（臨時憑證另加 AWS_SESSION_TOKEN）、AWS_REGION、BEDROCK_MODEL_ID。
沒設定時回傳 offline，前端自動改用離線模式。
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from willbridge.agent import run  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"online": bool(os.getenv("BEDROCK_MODEL_ID"))})

    def do_POST(self):
        if not os.getenv("BEDROCK_MODEL_ID"):
            return self._send(503, {"offline": True, "error": "尚未設定 BEDROCK_MODEL_ID"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(length) or b"{}").get("message", "").strip()
            if not msg:
                return self._send(400, {"error": "請輸入問題"})
            trace: list = []
            answer = run(msg, trace=trace)
            self._send(200, {"answer": answer, "trace": trace})
        except Exception as e:
            self._send(500, {"error": str(e)})
