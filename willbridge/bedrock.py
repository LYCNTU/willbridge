"""可重複使用的 Amazon Bedrock Converse 呼叫模組（WillBridge 產品內部 AI）。

設計目標
--------
- Mock / 真實雙模式：雲端或沒有 AWS 憑證時自動走 Mock，讓 Demo、CI 都能跑；
  本機設好 AWS 臨時憑證後走真實 Bedrock。
- 憑證不寫進程式：一律用 Boto3 預設憑證鏈（環境變數、SSO、IAM Role…）。
- 全組呼叫頻率預設 ≤ 1 req/s（token bucket）；可選同機多行程檔案鎖。
- 處理逾時、重試、節流（Throttling）與臨時憑證過期，回傳乾淨的錯誤。
- 只取模型回傳的「文字」內容，明確丟掉 reasoningContent / signature。

環境變數
--------
- WILLBRIDGE_BEDROCK_MODE : "mock" | "real"。未設時自動判斷（偵測到憑證且有
  BEDROCK_MODEL_ID 走 real，否則 mock）。
- AWS_REGION              : 預設 us-west-2。
- BEDROCK_MODEL_ID        : 預設 us.anthropic.claude-sonnet-5-5。
- BEDROCK_MAX_RPS         : 每秒最大呼叫次數，預設 1。
- BEDROCK_TIMEOUT         : 讀取逾時秒數，預設 60。
- BEDROCK_MAX_RETRIES     : botocore 自動重試次數，預設 3。
- BEDROCK_RATE_LOCK       : 選填。限流狀態檔路徑；設定後，同一台機器的多個行程
                           （例如兩個 serverless function）共用同一個 1/s 節流。

本模組不在最上層 import boto3；只有真實呼叫時才延遲載入，Mock 模式與測試
完全不需要安裝 boto3。
"""
from __future__ import annotations

import os
import threading
import time

__all__ = [
    "BedrockError", "BedrockCredentialsError", "BedrockThrottledError",
    "BedrockTimeoutError", "BedrockUnavailableError",
    "current_mode", "converse", "extract_text", "get_session",
]


# ── 錯誤型別 ─────────────────────────────────────────────
class BedrockError(RuntimeError):
    """Bedrock 呼叫失敗的基底錯誤。"""


class BedrockCredentialsError(BedrockError):
    """找不到憑證，或 AWS 臨時憑證已過期。"""


class BedrockThrottledError(BedrockError):
    """被 Bedrock 節流（重試後仍失敗）。"""


class BedrockTimeoutError(BedrockError):
    """呼叫逾時。"""


class BedrockUnavailableError(BedrockError):
    """模型不存在、權限不足或服務暫時無法使用。"""


# ── 設定 ─────────────────────────────────────────────────
DEFAULT_REGION = "us-west-2"
DEFAULT_MODEL_ID = "us.anthropic.claude-sonnet-5-5"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, ""))
    except (TypeError, ValueError):
        return default


def current_mode() -> str:
    """回傳目前模式："mock" 或 "real"。

    明確設定 WILLBRIDGE_BEDROCK_MODE 時以其為準；否則自動判斷：有設
    BEDROCK_MODEL_ID 且偵測得到 AWS 憑證才走 real，其餘走 mock。
    """
    explicit = os.getenv("WILLBRIDGE_BEDROCK_MODE", "").strip().lower()
    if explicit in ("mock", "real"):
        return explicit
    if not os.getenv("BEDROCK_MODEL_ID"):
        return "mock"
    return "real" if _has_credentials() else "mock"


def _has_credentials() -> bool:
    """盡量不觸發網路地判斷本機是否有可用憑證。"""
    if os.getenv("AWS_ACCESS_KEY_ID") and os.getenv("AWS_SECRET_ACCESS_KEY"):
        return True
    if os.getenv("AWS_PROFILE") or os.getenv("AWS_ROLE_ARN"):
        return True
    try:
        import botocore.session  # 延遲載入
        return botocore.session.get_session().get_credentials() is not None
    except Exception:
        return False


# ── 限流（token bucket；可選同機多行程檔案鎖）───────────────
class _RateLimiter:
    """最小間隔限流：確保呼叫之間至少間隔 1/rps 秒。

    預設為單行程（threading.Lock）。設定 BEDROCK_RATE_LOCK 後，改用該檔案記錄
    上次呼叫時間並以檔案鎖協調同機多個行程（跨機器無法僅靠客戶端達成，見 README）。
    """

    def __init__(self, rps: float, lock_path: str | None = None):
        self.min_interval = 1.0 / rps if rps and rps > 0 else 0.0
        self.lock_path = lock_path or None
        self._lock = threading.Lock()
        self._last = 0.0

    def acquire(self) -> None:
        if self.min_interval <= 0:
            return
        if self.lock_path:
            self._acquire_file()
        else:
            self._acquire_mem()

    def _acquire_mem(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait = self._last + self.min_interval - now
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    def _acquire_file(self) -> None:
        # 以檔案鎖協調同機多行程；平台不支援 fcntl 時退回單行程行為。
        try:
            import fcntl
        except Exception:
            self._acquire_mem()
            return
        while True:
            with open(self.lock_path, "a+") as fh:
                fcntl.flock(fh, fcntl.LOCK_EX)
                try:
                    fh.seek(0)
                    raw = fh.read().strip()
                    last = float(raw) if raw else 0.0
                    now = time.time()
                    wait = last + self.min_interval - now
                    if wait <= 0:
                        fh.seek(0)
                        fh.truncate()
                        fh.write(str(now))
                        return
                finally:
                    fcntl.flock(fh, fcntl.LOCK_UN)
            time.sleep(min(wait, self.min_interval))


# ── Session ──────────────────────────────────────────────
class BedrockSession:
    """封裝一個（延遲建立的）bedrock-runtime client 與限流器。"""

    def __init__(self):
        self.region = os.getenv("AWS_REGION") or DEFAULT_REGION
        self.model_id = os.getenv("BEDROCK_MODEL_ID") or DEFAULT_MODEL_ID
        self.timeout = _env_float("BEDROCK_TIMEOUT", 60.0)
        self.max_retries = _env_int("BEDROCK_MAX_RETRIES", 3)
        self.limiter = _RateLimiter(_env_float("BEDROCK_MAX_RPS", 1.0),
                                    os.getenv("BEDROCK_RATE_LOCK"))
        self._client = None

    def client(self):
        if self._client is None:
            import boto3  # 延遲載入：Mock 模式與測試不需要 boto3
            from botocore.config import Config
            cfg = Config(
                read_timeout=self.timeout,
                connect_timeout=min(self.timeout, 10.0),
                retries={"max_attempts": self.max_retries, "mode": "standard"},
            )
            self._client = boto3.client("bedrock-runtime", region_name=self.region, config=cfg)
        return self._client

    def converse(self, messages, system=None, tool_config=None, model_id=None):
        """真實呼叫 Bedrock Converse，回傳原生 response dict。"""
        self.limiter.acquire()
        kwargs = {
            "modelId": model_id or self.model_id,
            "messages": messages,
        }
        if system:
            kwargs["system"] = system if isinstance(system, list) else [{"text": system}]
        if tool_config:
            kwargs["toolConfig"] = tool_config
        try:
            return self.client().converse(**kwargs)
        except Exception as exc:  # 轉成乾淨的錯誤型別
            raise _map_error(exc) from exc


_session: BedrockSession | None = None
_session_lock = threading.Lock()


def get_session() -> BedrockSession:
    """取得（並快取）目前的 BedrockSession。"""
    global _session
    with _session_lock:
        if _session is None:
            _session = BedrockSession()
        return _session


def reset_session() -> None:
    """清掉快取的 session（測試或換環境變數後用）。"""
    global _session
    with _session_lock:
        _session = None


def _map_error(exc: Exception) -> BedrockError:
    name = exc.__class__.__name__
    code = ""
    try:  # botocore ClientError
        code = exc.response.get("Error", {}).get("Code", "")  # type: ignore[attr-defined]
    except Exception:
        pass
    text = f"{name}:{code}:{exc}"
    low = text.lower()
    if code in ("ExpiredTokenException", "ExpiredToken", "UnrecognizedClientException",
                "InvalidSignatureException") or "expired" in low or "security token" in low:
        return BedrockCredentialsError(
            "AWS 臨時憑證無效或已過期，請重新取得（例如 aws sso login，或更新 "
            "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY / AWS_SESSION_TOKEN）。")
    if name in ("NoCredentialsError", "PartialCredentialsError") or "unable to locate credentials" in low:
        return BedrockCredentialsError("找不到 AWS 憑證，請先設定 Boto3 預設憑證。")
    if code in ("ThrottlingException", "TooManyRequestsException") or "throttl" in low:
        return BedrockThrottledError("Bedrock 呼叫被節流，請降低頻率後重試（全組上限每秒 1 次）。")
    if name in ("ReadTimeoutError", "ConnectTimeoutError") or "timeout" in low:
        return BedrockTimeoutError("Bedrock 呼叫逾時，請稍後重試。")
    # 合併 V3：錯誤訊息只帶錯誤代碼／類型，不帶原始例外文字（可能含 ARN、帳號 ID 或請求內容），
    # 這些訊息會直接回傳給前端；原始例外仍保留在 __cause__（raise ... from exc）供伺服器端除錯。
    if code in ("AccessDeniedException", "ValidationException", "ResourceNotFoundException",
                "ModelNotReadyException", "ServiceUnavailableException"):
        return BedrockUnavailableError(f"Bedrock 無法提供服務（{code or name}）")
    return BedrockError(f"Bedrock 呼叫失敗（{name}）")


# ── 對外主介面 ───────────────────────────────────────────
def converse(messages, system=None, tool_config=None, model_id=None, mock_message=None):
    """呼叫 Bedrock Converse，回傳 Converse 原生格式的 response dict。

    Mock 模式回傳一個同樣結構、stopReason=end_turn 的假 response，其文字為
    mock_message（未提供時給預設字串）。真實模式會套用限流、逾時、重試，並把
    botocore 例外轉成本模組的錯誤型別。
    """
    if current_mode() == "mock":
        return _mock_response(mock_message)
    return get_session().converse(messages, system=system, tool_config=tool_config, model_id=model_id)


def _mock_response(mock_message=None):
    text = mock_message or "（Mock 模式）這是模擬的模型回覆，雲端未串接真實 AWS Bedrock。"
    return {
        "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
        "_mock": True,
    }


def extract_text(obj) -> str:
    """只取出模型回覆的純文字，丟掉 reasoningContent / signature / toolUse 等。

    接受 Converse 的 response dict、message dict，或 content 區塊 list。
    """
    msg = obj
    if isinstance(obj, dict) and "output" in obj:
        msg = obj.get("output", {}).get("message", {})
    if isinstance(msg, dict):
        content = msg.get("content", [])
    elif isinstance(msg, list):
        content = msg
    else:
        return ""
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        # 只收 text；reasoningContent、toolUse、guardContent 等一律略過
        if "text" in block and isinstance(block["text"], str):
            parts.append(block["text"])
    return "".join(parts).strip()
