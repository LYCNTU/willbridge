"""willbridge.bedrock 的單元測試（全部跑在 Mock 模式，不需要 boto3 或 AWS 憑證）。"""
import time

import pytest

from willbridge import bedrock


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    # 每個測試從乾淨狀態開始，並重設快取的 session
    for k in ("WILLBRIDGE_BEDROCK_MODE", "BEDROCK_MODEL_ID", "BEDROCK_MAX_RPS",
              "BEDROCK_RATE_LOCK", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(k, raising=False)
    bedrock.reset_session()
    yield
    bedrock.reset_session()


def test_mode_defaults_to_mock_without_model():
    assert bedrock.current_mode() == "mock"


def test_mode_explicit_mock(monkeypatch):
    monkeypatch.setenv("WILLBRIDGE_BEDROCK_MODE", "mock")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "whatever")
    assert bedrock.current_mode() == "mock"


def test_converse_mock_returns_given_text(monkeypatch):
    monkeypatch.setenv("WILLBRIDGE_BEDROCK_MODE", "mock")
    resp = bedrock.converse([{"role": "user", "content": [{"text": "hi"}]}],
                            mock_message="你好（模擬）")
    assert resp["_mock"] is True
    assert resp["stopReason"] == "end_turn"
    assert bedrock.extract_text(resp) == "你好（模擬）"


def test_converse_mock_default_text(monkeypatch):
    monkeypatch.setenv("WILLBRIDGE_BEDROCK_MODE", "mock")
    resp = bedrock.converse([{"role": "user", "content": [{"text": "hi"}]}])
    assert "Mock" in bedrock.extract_text(resp)


def test_extract_text_drops_reasoning_and_signature():
    message = {"role": "assistant", "content": [
        {"reasoningContent": {"reasoningText": {"text": "內部思考", "signature": "abc"}}},
        {"text": "答案一。"},
        {"toolUse": {"name": "x", "input": {}, "toolUseId": "t1"}},
        {"text": "答案二。"},
    ]}
    assert bedrock.extract_text(message) == "答案一。答案二。"


def test_extract_text_accepts_response_message_and_list():
    resp = {"output": {"message": {"content": [{"text": "A"}]}}}
    assert bedrock.extract_text(resp) == "A"
    assert bedrock.extract_text({"content": [{"text": "B"}]}) == "B"
    assert bedrock.extract_text([{"text": "C"}]) == "C"
    assert bedrock.extract_text(None) == ""


def test_rate_limiter_enforces_interval():
    rl = bedrock._RateLimiter(rps=50)  # 間隔 0.02 秒
    start = time.monotonic()
    for _ in range(3):
        rl.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.04 - 0.005  # 3 次至少間隔 2 段


def test_rate_limiter_zero_rps_no_wait():
    rl = bedrock._RateLimiter(rps=0)
    start = time.monotonic()
    for _ in range(5):
        rl.acquire()
    assert time.monotonic() - start < 0.05


# ── 錯誤對應 ─────────────────────────────────────────────
class _FakeClientError(Exception):
    def __init__(self, code, msg="boom"):
        super().__init__(msg)
        self.response = {"Error": {"Code": code}}


class ReadTimeoutError(Exception):
    pass


class NoCredentialsError(Exception):
    pass


@pytest.mark.parametrize("code,exc_type", [
    ("ExpiredTokenException", bedrock.BedrockCredentialsError),
    ("UnrecognizedClientException", bedrock.BedrockCredentialsError),
    ("ThrottlingException", bedrock.BedrockThrottledError),
    ("AccessDeniedException", bedrock.BedrockUnavailableError),
    ("ResourceNotFoundException", bedrock.BedrockUnavailableError),
])
def test_map_client_errors(code, exc_type):
    assert isinstance(bedrock._map_error(_FakeClientError(code)), exc_type)


def test_map_timeout_and_nocreds():
    assert isinstance(bedrock._map_error(ReadTimeoutError("timed out")), bedrock.BedrockTimeoutError)
    assert isinstance(bedrock._map_error(NoCredentialsError("Unable to locate credentials")),
                      bedrock.BedrockCredentialsError)


def test_agent_run_works_in_mock_mode(monkeypatch):
    monkeypatch.setenv("WILLBRIDGE_BEDROCK_MODE", "mock")
    bedrock.reset_session()
    from willbridge.agent import run
    out = run("請幫林先生做失能壓力測試", trace=[])
    assert isinstance(out, str) and len(out) > 0
