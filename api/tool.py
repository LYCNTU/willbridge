"""Vercel Python 函式：POST /api/tool  {"name": "...", "args": {...}} → 引擎計算結果。"""
import json
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from willbridge.agent import dispatch, TOOL_SPECS  # noqa: E402

ALLOWED = {t["toolSpec"]["name"] for t in TOOL_SPECS}


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200, {"ok": True, "tools": sorted(ALLOWED)})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            name = req.get("name")
            if name not in ALLOWED:
                return self._send(400, {"error": f"未知的工具：{name}"})
            self._send(200, dispatch(name, req.get("args") or {}))
        except Exception as e:  # 回傳錯誤訊息，方便前端改用離線資料
            self._send(500, {"error": str(e)})
