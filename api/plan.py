"""Vercel Python 函式：WillBridge V3 AI Agent 的單一步驟（Bedrock Converse + Tool Use）。

GET  /api/plan  → {online, mode, promptVersion, tools}
POST /api/plan  {"messages": [...]} → 呼叫一次 Bedrock，回傳模型訊息（可能含 toolUse）。

- System Prompt 與工具定義只在後端載入（prompts/），前端不能覆寫。
- 工具由前端（理專瀏覽器）實際執行，結果以 toolResult 回傳；每一步都重新帶入同一份 System Prompt。
- 每次請求只呼叫一次模型，避免超過 Vercel 執行時間；整個任務由前端逐步推進並保存狀態。
"""
import base64
import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("BEDROCK_TIMEOUT", "50")
os.environ.setdefault("BEDROCK_MAX_RETRIES", "2")

from willbridge import bedrock  # noqa: E402

PROMPTS = ROOT / "prompts"
ORDER = ["base.md", "orchestrator.md", "health-document-parser.md", "health-risk.md", "life-scenario.md",
         "macroeconomic-analysis.md", "financial-planning.md", "investment.md", "insurance.md", "trust-estate.md", "product-matching.md",
         "validation.md", "replanning.md", "report-generator.md"]
MAX_BODY = 900_000
MAX_MESSAGES = 90


def load_prompt():
    parts = [(PROMPTS / n).read_text(encoding="utf-8") for n in ORDER]
    tools = json.loads((PROMPTS / "tools.json").read_text(encoding="utf-8"))["tools"]
    h = hashlib.sha256(("\n".join(parts) + json.dumps(tools, ensure_ascii=False, sort_keys=True)).encode("utf-8")).hexdigest()[:12]
    return "\n\n---\n\n".join(parts), tools, h


SYSTEM, TOOLS, VERSION = load_prompt()
TOOL_NAMES = {t["toolSpec"]["name"] for t in TOOLS}


def _enc(x):
    """bytes（例如 reasoningContent.redactedContent）→ JSON 可傳的 base64 標記。"""
    if isinstance(x, (bytes, bytearray)):
        return {"__b64__": base64.b64encode(bytes(x)).decode("ascii")}
    if isinstance(x, dict):
        return {k: _enc(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_enc(v) for v in x]
    return x


def _dec(x):
    if isinstance(x, dict):
        if set(x.keys()) == {"__b64__"}:
            return base64.b64decode(x["__b64__"])
        return {k: _dec(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_dec(v) for v in x]
    return x


def validate_messages(msgs):
    if not isinstance(msgs, list) or not msgs:
        return "messages 必須是非空陣列"
    if len(msgs) > MAX_MESSAGES:
        return f"對話超過 {MAX_MESSAGES} 則，請重新開始任務"
    expect = "user"
    for m in msgs:
        if not isinstance(m, dict) or m.get("role") != expect or not isinstance(m.get("content"), list):
            return "messages 角色必須 user/assistant 交替，且以 user 開始"
        for b in m["content"]:
            if not isinstance(b, dict):
                return "content 區塊格式錯誤"
            if "toolUse" in b and b["toolUse"].get("name") not in TOOL_NAMES:
                return f"不允許的工具：{b['toolUse'].get('name')}"
            if "system" in b:
                return "不允許在訊息中覆寫 system"
        expect = "assistant" if expect == "user" else "user"
    if msgs[-1]["role"] != "user":
        return "最後一則訊息必須是 user"
    return None


class handler(BaseHTTPRequestHandler):
    def _send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        mode = bedrock.current_mode()
        self._send(200, {"online": mode == "real", "mode": mode, "promptVersion": VERSION, "tools": sorted(TOOL_NAMES)})

    def do_POST(self):
        if bedrock.current_mode() == "mock":
            return self._send(503, {"offline": True, "error": "Bedrock 未設定（Mock 模式），AI Agent 無法執行", "promptVersion": VERSION})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY:
                return self._send(413, {"error": "請求過大"})
            req = json.loads(self.rfile.read(length) or b"{}")
            msgs = req.get("messages")
            err = validate_messages(msgs)
            if err:
                return self._send(400, {"error": err})
            resp = bedrock.converse(_dec(msgs), system=SYSTEM, tool_config={"tools": TOOLS})
            msg = resp["output"]["message"]
            bad = [b["toolUse"]["name"] for b in msg.get("content", []) if "toolUse" in b and b["toolUse"]["name"] not in TOOL_NAMES]
            self._send(200, {"message": _enc(msg), "stopReason": resp.get("stopReason"), "usage": resp.get("usage", {}),
                             "promptVersion": VERSION, "rejectedTools": bad, "model": bedrock.get_session().model_id})
        except bedrock.BedrockError as e:
            self._send(502, {"error": str(e), "promptVersion": VERSION})
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}", "promptVersion": VERSION})
