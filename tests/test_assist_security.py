"""api/assist.py 安全性回歸測試（第一批）。

全部不連外部網路、不需要 boto3 或 AWS 憑證：
- 「real」模式以 WILLBRIDGE_BEDROCK_MODE=real 明確指定，並把 willbridge.bedrock.converse／get_session 換成假的（MOCK）。
- 真實 Bedrock 連線不在本測試範圍（NOT TESTED）。
- 呼叫上限是單一行程內的計數；本測試只驗證這個行程內的行為，不代表跨執行個體的全域限流。
"""
import base64
import importlib.util
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from willbridge import api_service as svc, bedrock

ROOT = Path(__file__).resolve().parent.parent
ARN = "arn:aws:iam::123456789012:role/secret-demo-role"
MODEL_ARN = "arn:aws:bedrock:us-west-2:123456789012:inference-profile/us.fake"
ENV_KEYS = ("BEDROCK_MODEL_ID", "BEDROCK_MEDIA_MODEL_ID", "WILLBRIDGE_BEDROCK_MODE", svc.TOKEN_ENV, svc.AI_CALL_LIMIT_ENV,
            "BEDROCK_RATE_LOCK", "BEDROCK_MAX_RPS")

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"0" * 32


def b64(raw):
    return base64.b64encode(raw).decode()


def clean_env(test, **env):
    p = mock.patch.dict(os.environ)
    p.start()
    test.addCleanup(p.stop)
    for k in ENV_KEYS:
        os.environ.pop(k, None)
    os.environ["BEDROCK_MAX_RPS"] = "0"
    os.environ.update(env)
    bedrock.reset_session()
    svc.reset_ai_calls()
    test.addCleanup(bedrock.reset_session)
    test.addCleanup(svc.reset_ai_calls)


def load_module():
    spec = importlib.util.spec_from_file_location("api_assist_security_test", ROOT / "api" / "assist.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tool_resp(name="recordHealthDocument"):
    out = {"documentType": "health_checkup_report", "examinationDate": None, "measurements": [], "qualityIssues": [], "missingImportant": [], "warnings": []}
    return {"output": {"message": {"content": [{"toolUse": {"toolUseId": "t", "name": name, "input": out}}]}}, "usage": {"inputTokens": 1, "outputTokens": 1}}


def text_only_resp():
    return {"output": {"message": {"content": [{"text": "我直接用文字回答"}]}}, "usage": {"inputTokens": 1, "outputTokens": 1}}


class FakeClientError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.response = {"Error": {"Code": code}}


class FakeSession:
    model_id = MODEL_ARN


def img(raw=JPEG, mime="image/jpeg", page=1):
    return {"mime": mime, "b64": b64(raw), "page": page}


def extract_body(*images):
    return {"task": "health_extract", "docName": "x", "images": list(images) or [img()]}


class AssistSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()
        quiet = type("Quiet", (cls.mod.handler,), {"log_message": lambda self, *a: None})
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), quiet)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def call(self, method="POST", body=None, headers=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_address[1]}/api/assist", data=data, method=method, headers=h)
        try:
            with self.opener.open(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def real(self, **env):
        clean_env(self, WILLBRIDGE_BEDROCK_MODE="real", BEDROCK_MODEL_ID=MODEL_ARN, **env)

    # ------------------------------------------------------------ 權杖
    def test_token_required_for_get_and_post(self):
        clean_env(self, WILLBRIDGE_BEDROCK_MODE="mock", **{svc.TOKEN_ENV: "secret-token"})
        self.assertEqual(self.call("GET")[0], 401)
        self.assertEqual(self.call("POST", extract_body())[0], 401)
        self.assertEqual(self.call("POST", extract_body(), {svc.TOKEN_HEADER: "wrong"})[0], 401)
        st, b = self.call("GET", headers={svc.TOKEN_HEADER: "secret-token"})
        self.assertEqual((st, b["real_ai"]), (200, False))
        st, b = self.call("POST", extract_body(), {svc.TOKEN_HEADER: "secret-token"})
        self.assertEqual((st, b["real_ai"]), (503, False))  # 通過驗證後才因 mock 模式回 503，不是 401

    # ------------------------------------------------------------ AI 狀態
    def test_offline_and_mock_never_call_bedrock_or_claim_real(self):
        for env, mode in (({}, "offline"), ({"WILLBRIDGE_BEDROCK_MODE": "mock"}, "mock")):
            clean_env(self, **env)
            with mock.patch.object(bedrock, "converse", side_effect=AssertionError("不應呼叫 Bedrock")):
                st, b = self.call("POST", extract_body())
            self.assertEqual((st, b["ai_mode"], b["real_ai"]), (503, mode, False), b)

    def test_real_success_hides_model_arn(self):
        self.real()
        with mock.patch.object(bedrock, "converse", return_value=tool_resp()), mock.patch.object(bedrock, "get_session", return_value=FakeSession()):
            st, b = self.call("POST", extract_body())
        self.assertEqual((st, b["real_ai"], b["model"]), (200, True, "us.fake"), b)
        self.assertNotIn("123456789012", json.dumps(b, ensure_ascii=False))

    # ------------------------------------------------------------ 圖片驗證
    def test_image_header_and_mime_are_verified_without_spending_quota(self):
        self.real(**{svc.AI_CALL_LIMIT_ENV: "1"})
        bad = [
            extract_body(img(PNG, "image/jpeg")),                                   # 檔頭是 PNG、宣告 JPEG
            extract_body(img(b"this is not an image at all", "image/png")),         # 內容不是圖片
            extract_body(img(JPEG, "image/gif")),                                   # 不支援的 MIME
            extract_body({"mime": "image/jpeg", "b64": "!!!不是 base64!!!", "page": 1}),
            extract_body({"mime": "image/jpeg", "b64": "A" * (self.mod.MAX_IMAGE * 4 // 3 + 100), "page": 1}),  # 解碼前就擋掉
            extract_body(*[img() for _ in range(self.mod.MAX_IMAGES + 1)]),
            {"task": "health_extract", "images": []},
        ]
        with mock.patch.object(bedrock, "converse", side_effect=AssertionError("驗證失敗的請求不應呼叫 Bedrock")), \
                mock.patch.object(bedrock, "get_session", return_value=FakeSession()):
            for body in bad:
                st, b = self.call("POST", body)
                self.assertEqual(st, 400, (body.get("images") or [{}])[0].get("mime"))
                self.assertNotIn("123456789012", json.dumps(b, ensure_ascii=False))
        # 額度只有 1：前面 7 個失敗請求若耗用額度，下面這個會變成 429
        with mock.patch.object(bedrock, "converse", return_value=tool_resp()), mock.patch.object(bedrock, "get_session", return_value=FakeSession()):
            self.assertEqual(self.call("POST", extract_body())[0], 200)
            st, b = self.call("POST", extract_body())
        self.assertEqual((st, b["real_ai"]), (429, False))

    def test_png_and_webp_with_matching_header_are_accepted(self):
        self.real()
        with mock.patch.object(bedrock, "converse", return_value=tool_resp()) as conv, mock.patch.object(bedrock, "get_session", return_value=FakeSession()):
            self.assertEqual(self.call("POST", extract_body(img(PNG, "image/png")))[0], 200)
            self.assertEqual(self.call("POST", extract_body(img(WEBP, "image/webp")))[0], 200)
        sent = conv.call_args_list[0][0][0][0]["content"]
        self.assertTrue(any("image" in blk and blk["image"]["format"] == "png" for blk in sent))  # 格式取自檔頭

    def test_malformed_structures_are_400_not_500(self):
        self.real()
        bodies = [[], {"task": ["x"]}, {"task": "nope"}, {"task": "health_extract", "images": [1]}, {"task": "health_semantic", "pages": [1]},
                  {"task": "health_semantic", "pages": [{"page": 1, "text": 5}]}, {"task": "intake", "text": ["a"]}, {"task": "intake", "text": "x"}]
        with mock.patch.object(bedrock, "converse", side_effect=AssertionError("不應呼叫 Bedrock")):
            for body in bodies:
                self.assertEqual(self.call("POST", body)[0], 400, body)

    # ------------------------------------------------------------ 請求大小與 JSON
    def test_body_size_and_json_checks(self):
        m = self.mod
        with self.assertRaises(m._Reject) as cm:
            m.read_json_body({"Content-Length": str(m.MAX_BODY + 1)}, io.BytesIO(b""))
        self.assertEqual(cm.exception.status, 413)
        for length in ("abc", "-5"):
            with self.assertRaises(m._Reject) as cm:
                m.read_json_body({"Content-Length": length}, io.BytesIO(b""))
            self.assertEqual(cm.exception.status, 400)
        with self.assertRaises(m._Reject) as cm:
            m.read_json_body({"Content-Length": "3"}, io.BytesIO(b"{x:"))
        self.assertEqual((cm.exception.status, "x:" in cm.exception.message), (400, False))  # 不回傳原始解析錯誤
        with self.assertRaises(m._Reject):
            m.read_json_body({"Content-Length": "2"}, io.BytesIO(b"[]"))

    # ------------------------------------------------------------ 錯誤資訊
    def test_unexpected_exception_text_is_hidden(self):
        self.real()
        with mock.patch.object(bedrock, "converse", side_effect=RuntimeError(f"boom {ARN}")):
            st, b = self.call("POST", extract_body())
        self.assertEqual(st, 500)
        text = json.dumps(b, ensure_ascii=False)
        self.assertNotIn("123456789012", text)
        self.assertNotIn("arn:aws", text)

    def test_bedrock_error_is_fixed_text(self):
        self.real()
        err = bedrock._map_error(FakeClientError("AccessDeniedException", f"denied {ARN}"))
        with mock.patch.object(bedrock, "converse", side_effect=err):
            st, b = self.call("POST", extract_body())
        self.assertEqual((st, b["errorType"]), (502, "BedrockUnavailableError"))
        self.assertNotIn("123456789012", json.dumps(b, ensure_ascii=False))

    # ------------------------------------------------------------ 呼叫上限（單一行程）
    def test_retry_without_tool_call_uses_a_second_reservation(self):
        self.real(**{svc.AI_CALL_LIMIT_ENV: "2"})
        with mock.patch.object(bedrock, "converse", return_value=text_only_resp()) as conv, mock.patch.object(bedrock, "get_session", return_value=FakeSession()):
            st, _ = self.call("POST", extract_body())
            self.assertEqual((st, conv.call_count), (502, 2))   # 沒呼叫工具：再要求一次，兩次都計入上限
            st, b = self.call("POST", extract_body())
        self.assertEqual((st, b["real_ai"]), (429, False))
        self.assertEqual(conv.call_count, 2)                     # 額度用完後不再呼叫

    # ------------------------------------------------------------ 靜態檢查
    def test_source_uses_shared_security_helpers_and_does_not_echo_exceptions(self):
        src = (ROOT / "api" / "assist.py").read_text(encoding="utf-8")
        for fn in ("svc.check_token", "svc.reserve_ai_call", "svc.ai_mode", "svc.public_model_id"):
            self.assertIn(fn, src)
        self.assertNotIn("{e}", src)
        self.assertNotIn("bedrock.get_session().model_id,", src)  # 模型名稱必須經 public_model_id
        for forbidden in ("AKIA", "aws_secret_access_key", "WILLBRIDGE_API_TOKEN="):
            self.assertNotIn(forbidden, src)

    def test_front_end_sends_token_from_session_storage_only(self):
        hn = (ROOT / "public" / "huanan.html").read_text(encoding="utf-8")
        for call in ('authFetch("api/assist"', 'authFetch("api/plan"'):
            self.assertIn(call, hn)
        self.assertNotIn('fetch("api/assist"', hn.replace('authFetch("api/assist"', ""))
        self.assertNotIn('fetch("api/plan"', hn.replace('authFetch("api/plan"', ""))
        self.assertIn("sessionStorage.getItem(TOKEN_KEY)", hn)
        self.assertNotIn("WILLBRIDGE_API_TOKEN=", hn)

    def test_dev_server_serves_assist(self):
        spec = importlib.util.spec_from_file_location("dev_server_assist_test", ROOT / "scripts" / "dev_server.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertIn("/api/assist", mod.APIS)


if __name__ == "__main__":
    unittest.main()
