"""/api/tool 與 /api/agent 的共用請求處理（第二批）。HTTP handler 只負責讀寫，驗證與調度都在這裡，方便測試。

安全限制
- 本機與 Demo：未設定 WILLBRIDGE_API_TOKEN 時不驗證身分（security = demo_no_auth），只能使用虛構示範客戶。
- 正式部署：至少要設定 WILLBRIDGE_API_TOKEN（請求標頭 X-WillBridge-Token），並另外實作顧問登入與
  「顧問 × 客戶」授權；本模組的權杖只是最低限度的共用密鑰，不足以保護真實客戶資料。
- 回應不包含 AWS 憑證、環境變數或例外細節；Bedrock 錯誤只回傳錯誤類型名稱。
- 未實際呼叫 Bedrock 時，不回報為已連線（connection_verified 一律為 false；connected 只在真實呼叫成功後為 true）。
"""
from __future__ import annotations

import hmac
import json
import os
import threading

from . import client_profile as cpf
from . import toolkit
from .toolkit import ToolError

MAX_BODY_BYTES = 256_000
MAX_MESSAGE_CHARS = 4_000
TOKEN_ENV = "WILLBRIDGE_API_TOKEN"
TOKEN_HEADER = "X-WillBridge-Token"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def error_body(code: str, message: str) -> dict:
    return {"ok": False, "error": {"code": code, "message": message}}


def security_mode() -> str:
    return "token_required" if os.getenv(TOKEN_ENV) else "demo_no_auth"


def check_token(headers) -> bool:
    token = os.getenv(TOKEN_ENV)
    if not token:
        return True
    got = (headers.get(TOKEN_HEADER) if headers is not None else None) or ""
    return hmac.compare_digest(got.encode("utf-8"), token.encode("utf-8"))


def parse_body(headers, rfile) -> dict:
    try:
        length = int(headers.get("Content-Length", 0))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_request", "Content-Length 無效") from None
    if length < 0:
        raise ApiError(400, "invalid_request", "Content-Length 無效")
    if length > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large", f"請求超過 {MAX_BODY_BYTES} bytes")
    try:
        req = json.loads(rfile.read(length) or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "invalid_json", "請求內容不是有效的 JSON") from None
    if not isinstance(req, dict):
        raise ApiError(400, "invalid_request", "請求內容必須是 JSON 物件")
    return req


def tool_index() -> dict:
    return {"ok": True, "tools": toolkit.api_tool_names(),
            "agent_tools": {m: [t["toolSpec"]["name"] for t in toolkit.agent_tool_specs(m)]
                            for m in (toolkit.QUICK, toolkit.DETAILED)},
            "clients": cpf.list_clients(), "security": security_mode(),
            "request_format": {"client_id": "必填", "member_id": "詳細模式必填", "scenario_id": "詳細模式必填",
                               "name": "工具名稱", "args": "工具參數（不可含客戶識別或計算資料）",
                               "detail": "summary（預設）或 full"}}


def handle_tool_request(req: dict):
    """POST /api/tool → (status, body)."""
    if not isinstance(req, dict):
        return 400, error_body("invalid_request", "請求內容必須是 JSON 物件")
    name = req.get("name")
    if not isinstance(name, str) or name not in toolkit.TOOLS:
        return 400, error_body("unknown_tool", f"未知或未開放的工具：{name}")
    detail = req.get("detail", "summary")
    if detail not in ("summary", "full"):
        return 400, error_body("invalid_request", "detail 必須是 summary 或 full")
    args = req.get("args")
    if args is not None and not isinstance(args, dict):
        return 400, error_body("invalid_argument", "args 必須是物件")
    try:
        ctx = toolkit.resolve_context(req.get("client_id"), req.get("member_id"), req.get("scenario_id"))
    except ToolError as e:
        return 400, error_body(e.code, e.message)
    out = toolkit.execute_tool(name, args or {}, toolkit.ToolSession(ctx), channel="api", detail=detail)
    out["security"] = security_mode()
    if out["ok"]:
        return 200, out
    return (500 if out["error"]["code"] == "internal_error" else 400), out


def ai_mode() -> str:
    """統一的 AI 狀態（/api/agent、/api/plan、/api/extract 共用）：

    - "offline"：未設定 BEDROCK_MODEL_ID，也沒有明確指定 WILLBRIDGE_BEDROCK_MODE=real。
    - "mock"   ：willbridge.bedrock 判定為 Mock（明確設定 mock，或有模型 ID 但沒有偵測到 AWS 憑證）。
    - "real"   ：willbridge.bedrock 判定可呼叫真實 Bedrock（仍未驗證連線，見 connection_verified）。
    mock 與 offline 都不會呼叫真實 AI，回應一律不得標示為真實 AI。
    """
    from . import bedrock as br
    mode = br.current_mode()
    if mode == "real":
        return "real"
    explicit = os.getenv("WILLBRIDGE_BEDROCK_MODE", "").strip().lower()
    if explicit != "mock" and not os.getenv("BEDROCK_MODEL_ID"):
        return "offline"
    return "mock"


AI_MODE_LABEL = {"real": "真實 Amazon Bedrock（受控展示）", "mock": "Mock 模擬（不是真實 AI）",
                 "offline": "離線（未設定 Bedrock，不是真實 AI）"}


AI_CALL_LIMIT_ENV = "WILLBRIDGE_MAX_AI_CALLS"
DEFAULT_AI_CALL_LIMIT = 300
_ai_calls = 0
_ai_lock = threading.Lock()


def reserve_ai_call() -> bool:
    """真實 AI 呼叫的行程內上限（受控展示用的最低限度保護，搭配 bedrock 模組的每秒 1 次限流）。

    每個伺服器行程（Vercel 每個執行個體）最多 WILLBRIDGE_MAX_AI_CALLS 次請求（預設 300；設 0 代表停用真實 AI）。
    這不是跨執行個體的配額；公開網址仍應設定 WILLBRIDGE_API_TOKEN，或只在受控期間設定 AWS 憑證。
    """
    global _ai_calls
    try:
        limit = int(os.getenv(AI_CALL_LIMIT_ENV, DEFAULT_AI_CALL_LIMIT))
    except ValueError:
        limit = DEFAULT_AI_CALL_LIMIT
    with _ai_lock:
        if _ai_calls >= limit:
            return False
        _ai_calls += 1
        return True


def reset_ai_calls() -> None:
    global _ai_calls
    with _ai_lock:
        _ai_calls = 0


def quota_body() -> dict:
    return {"ok": False, "offline": True, "connected": False, "real_ai": False,
            "error": {"code": "ai_quota_exceeded", "message": "已達本次展示的 AI 呼叫上限，請改用離線模式"}}


def public_model_id(model_id) -> str:
    """前端可見的模型名稱：BEDROCK_MODEL_ID 若是 ARN（含 AWS 帳號 ID），只保留最後的資源名稱。"""
    s = str(model_id or "")
    if s.startswith("arn:"):
        return s.rsplit("/", 1)[-1] if "/" in s else "（已隱藏的模型 ARN）"
    return s


def agent_status() -> dict:
    configured = bool(os.getenv("BEDROCK_MODEL_ID"))
    mode = ai_mode()
    return {"online": configured, "configured": configured, "connection_verified": False,
            "mode": mode, "real_ai": mode == "real", "mode_label": AI_MODE_LABEL[mode],
            "note": "online／configured 只代表已設定 BEDROCK_MODEL_ID，尚未實際連線驗證；是否會呼叫真實 AI 以 mode 為準"
                    "（只有 real 會呼叫），是否連線成功以 POST 回應的 connected 為準。",
            "security": security_mode()}


def handle_agent_request(req: dict, *, bedrock=None):
    """POST /api/agent → (status, body). bedrock: injected mock client for tests only (never from HTTP)."""
    if not isinstance(req, dict):
        return 400, error_body("invalid_request", "請求內容必須是 JSON 物件")
    msg = req.get("message")
    if not isinstance(msg, str) or not msg.strip():
        return 400, error_body("invalid_request", "請輸入問題")
    if len(msg) > MAX_MESSAGE_CHARS:
        return 400, error_body("invalid_request", f"問題超過 {MAX_MESSAGE_CHARS} 字")
    try:
        ctx = toolkit.resolve_context(req.get("client_id"), req.get("member_id"), req.get("scenario_id"))
    except ToolError as e:
        return 400, error_body(e.code, e.message)
    mode = "test_double" if bedrock is not None else ai_mode()
    if mode in ("offline", "mock"):
        # mock／offline 都不呼叫模型，也不回傳模擬文字當作 AI 回答；前端改用離線模式
        code = "bedrock_not_configured" if mode == "offline" else "bedrock_mock_mode"
        message = ("尚未設定 BEDROCK_MODEL_ID；未連線 Bedrock，請使用離線模式" if mode == "offline"
                   else "目前為 Mock 模式（未偵測到可用的 AWS 憑證或已明確設定 mock），不會呼叫真實 AI，請使用離線模式")
        return 503, {"ok": False, "offline": True, "connected": False, "mode": mode, "real_ai": False,
                     "context": toolkit.public_context(ctx), "error": {"code": code, "message": message}}
    if mode == "real" and not reserve_ai_call():
        return 429, {**quota_body(), "mode": mode, "context": toolkit.public_context(ctx)}
    from . import agent  # lazy: agent imports toolkit
    try:
        r = agent.run(msg.strip(), client_id=ctx["client_id"], member_id=ctx["member_id"],
                      scenario_id=ctx["scenario_id"], bedrock=bedrock)
    except ToolError as e:
        return 400, error_body(e.code, e.message)
    except Exception as e:  # noqa: BLE001 - never return exception text (may contain account / ARN details)
        return 502, {"ok": False, "connected": False, "mode": mode, "real_ai": False, "context": toolkit.public_context(ctx),
                     "error": {"code": "bedrock_error",
                               "message": f"Bedrock 呼叫失敗（{type(e).__name__}）；未產生回答，請改用離線模式或稍後再試"}}
    # 若呼叫期間 bedrock 模組退回 mock（環境在請求中途改變），也不得標示為真實 AI
    real = mode == "real" and not r.get("mock")
    body = {"ok": r.get("error") is None, "bedrock": "mock" if bedrock is not None else ("called" if real else "mock"),
            "connected": real, "mode": mode if real or bedrock is not None else "mock", "real_ai": real,
            "context": r["context"], "amount_check": r["amount_check"],
            "trace": r["trace"], "amount_ledger": r["amount_ledger"],
            "pending_confirmation": r.get("pending_confirmation", []),
            "human_review_required": r.get("human_review_required") or [toolkit.ALWAYS_REVIEW],
            "warnings": r.get("warnings", []), "limitations": r.get("limitations", []),
            "security": security_mode()}
    if r.get("error"):
        body["error"] = r["error"]
    if r.get("answer") is not None:
        if r["amount_check"]["status"] == "passed":
            body["answer"] = r["answer"]
        else:
            body["answer_unverified"] = r["answer"]
            body["warning"] = "回答中有金額無法追溯到本次工具結果，已改列 answer_unverified，需顧問核對後才能使用。"
    return 200, body
