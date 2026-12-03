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

from willbridge import bedrock  # noqa: E402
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
        mode = bedrock.current_mode()
        self._send(200, {"online": mode == "real", "mode": mode})

    def do_POST(self):
        # Mock 模式（雲端、無憑證）回 503，前端自動改用內建離線模擬；真實回答由本機設好 AWS 後執行。
        if bedrock.current_mode() == "mock":
            return self._send(503, {"offline": True,
                                    "error": "雲端目前為 Mock 模式，未串接真實 Bedrock；前端已改用離線模擬，真實回答請在本機設定 AWS 憑證後執行"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            msg = json.loads(self.rfile.read(length) or b"{}").get("message", "").strip()
            if not msg:
                return self._send(400, {"error": "請輸入問題"})
            trace: list = []
            answer = run(msg, trace=trace)
            self._send(200, {"answer": answer, "trace": trace})
        except bedrock.BedrockError as e:
            self._send(502, {"error": str(e)})
        except Exception as e:
            self._send(500, {"error": str(e)})
