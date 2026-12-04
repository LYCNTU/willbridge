"""第二批：/api/tool 與 /api/agent。

- HttpTests：在本機 127.0.0.1 啟動真正的 HTTP 伺服器（api/tool.py、api/agent.py 的 handler），不連外部網路。
- MockBedrockTests：Bedrock 一律使用 FakeBedrock（MOCK，不連線、不需要 AWS 憑證），回應欄位 bedrock="mock"、
  connected=false。真實 Bedrock 連線不在本測試範圍（NOT TESTED）。
客戶皆為虛構示範資料。
"""
import copy
import importlib.util
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from willbridge import api_service as svc

ROOT = Path(__file__).resolve().parent.parent
Z = {"client_id": "zhang_handout_2026", "member_id": "mr", "scenario_id": "sim_mr_dementia_at_70"}
ENV_KEYS = ("BEDROCK_MODEL_ID", "BEDROCK_MEDIA_MODEL_ID", svc.TOKEN_ENV)


def clean_env(test):
    p = mock.patch.dict(os.environ)
    p.start()
    test.addCleanup(p.stop)
    for k in ENV_KEYS:
        os.environ.pop(k, None)


def load_handler(name):
    spec = importlib.util.spec_from_file_location(f"api_{name}_under_test", ROOT / "api" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.handler


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers = {}
        for name in ("tool", "agent"):
            quiet = type("Quiet", (load_handler(name),), {"log_message": lambda self, *a: None})
            srv = ThreadingHTTPServer(("127.0.0.1", 0), quiet)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            cls.servers[name] = srv
        cls.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 不經過系統代理

    @classmethod
    def tearDownClass(cls):
        for srv in cls.servers.values():
            srv.shutdown()
            srv.server_close()

    def setUp(self):
        clean_env(self)

    def call(self, name, method="GET", body=None, raw=None, headers=None):
        port = self.servers[name].server_address[1]
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else None)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/{name}", data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with self.opener.open(req, timeout=120) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_tool_index(self):
        st, b = self.call("tool")
        self.assertEqual(st, 200)
        self.assertIn("care_funding_pipeline", b["tools"])
        self.assertEqual({c["client_id"] for c in b["clients"]}, {"C-0001", "C-0002", "zhang_handout_2026"})
        self.assertEqual(b["security"], "demo_no_auth")
        self.assertNotIn("list_clients", b["agent_tools"]["quick"])

    def test_missing_client_rejected(self):
        st, b = self.call("tool", "POST", {"name": "plan_trust", "args": {}})
        self.assertEqual((st, b["error"]["code"]), (400, "client_invalid"))

    def test_detailed_tool_over_http(self):
        st, b = self.call("tool", "POST", {**Z, "name": "care_funding_pipeline", "args": {}, "detail": "full"})
        self.assertEqual(st, 200, b)
        self.assertTrue(b["ok"])
        self.assertEqual(len(b["full_result"]["monthly"]), 300)
        self.assertEqual(b["full_result"]["result_id"], b["result_id"])

    def test_forbidden_argument_over_http(self):
        st, b = self.call("tool", "POST", {"client_id": "C-0001", "name": "estate_tax_estimate",
                                           "args": {"client_id": "C-0002", "death_date": "2027-03-01"}})
        self.assertEqual((st, b["error"]["code"]), (400, "forbidden_argument"))

    def test_bad_requests(self):
        st, b = self.call("tool", "POST", raw=b"{not json")
        self.assertEqual((st, b["error"]["code"]), (400, "invalid_json"))
        # 宣告超過上限的 Content-Length：伺服器應在讀取內容前就拒絕
        st, b = self.call("tool", "POST", raw=b"{}", headers={"Content-Length": str(svc.MAX_BODY_BYTES + 1)})
        self.assertEqual((st, b["error"]["code"]), (413, "payload_too_large"))
        st, b = self.call("tool", "POST", {"client_id": "C-0001", "name": "nope"})
        self.assertEqual((st, b["error"]["code"]), (400, "unknown_tool"))

    def test_token_when_configured(self):
        os.environ[svc.TOKEN_ENV] = "t0k-for-test"
        st, b = self.call("tool")
        self.assertEqual(st, 401)
        self.assertNotIn("t0k-for-test", json.dumps(b))
        st, b = self.call("tool", headers={svc.TOKEN_HEADER: "wrong"})
        self.assertEqual(st, 401)
        st, b = self.call("tool", headers={svc.TOKEN_HEADER: "t0k-for-test"})
        self.assertEqual((st, b["security"]), (200, "token_required"))
        st, _ = self.call("agent", "POST", {"message": "hi", "client_id": "C-0001"})
        self.assertEqual(st, 401)

    def test_agent_status_never_claims_connection(self):
        st, b = self.call("agent")
        self.assertEqual((st, b["configured"], b["connection_verified"]), (200, False, False))
        os.environ["BEDROCK_MODEL_ID"] = "dummy-model-for-test"
        st, b = self.call("agent")
        self.assertEqual((b["online"], b["configured"], b["connection_verified"]), (True, True, False))

    def test_agent_offline_and_validation_first(self):
        st, b = self.call("agent", "POST", {"message": "hi", "client_id": "C-0001"})
        self.assertEqual((st, b["offline"], b["connected"]), (503, True, False))
        st, b = self.call("agent", "POST", {"message": "hi"})
        self.assertEqual((st, b["error"]["code"]), (400, "client_invalid"))
        st, b = self.call("agent", "POST", {"message": "", "client_id": "C-0001"})
        self.assertEqual(st, 400)


# ---------------------------------------------------------------- MOCK Bedrock
class FakeBedrock:
    """MOCK：模擬 Bedrock Converse 回應，不連線、不需要 AWS 憑證。script(n, kwargs) 回傳第 n 次呼叫的回應。"""

    def __init__(self, script):
        self.script, self.calls = script, []

    def converse(self, **kw):
        self.calls.append(copy.deepcopy(kw))
        return copy.deepcopy(self.script(len(self.calls), kw))


def tool_use(name, inp, tid="t1"):
    return {"output": {"message": {"role": "assistant", "content": [{"toolUse": {"toolUseId": tid, "name": name, "input": inp}}]}},
            "stopReason": "tool_use"}


def final(text):
    return {"output": {"message": {"role": "assistant", "content": [{"text": text}]}}, "stopReason": "end_turn"}


def last_result(kw):
    block = kw["messages"][-1]["content"][0]["toolResult"]
    return block["content"][0]["json"], block["status"]


def amount(env, field):
    return next(a for a in env["amounts"] if a["field"] == field)


class MockBedrockTests(unittest.TestCase):
    def setUp(self):
        clean_env(self)

    def test_mock_detailed_answer_verified_and_same_as_api(self):
        _, api = svc.handle_tool_request({**Z, "name": "care_funding_pipeline"})

        def script(n, kw):
            if n == 1:
                return tool_use("care_funding_pipeline", {})
            a = amount(last_result(kw)[0], "funding_gap_twd")
            return final(f"照護資金缺口為 {a['value']:,} 元 [{a['ref']}]，以上需顧問人工審核。")
        fake = FakeBedrock(script)
        st, b = svc.handle_agent_request({"message": "照護資金缺口多少？", **Z}, bedrock=fake)
        self.assertEqual(st, 200, b)
        self.assertEqual((b["bedrock"], b["connected"]), ("mock", False))
        self.assertIn("answer", b)
        self.assertEqual(b["amount_check"]["status"], "passed")
        self.assertEqual(b["trace"][0]["result_id"], api["result_id"])
        led = next(e for e in b["amount_ledger"] if e["field"] == "funding_gap_twd")
        self.assertEqual(led["value"], api["data"]["funding_gap_twd"])
        sys_text = fake.calls[0]["system"][0]["text"]
        self.assertIn("zhang_handout_2026", sys_text)
        names = {t["toolSpec"]["name"] for t in fake.calls[0]["toolConfig"]["tools"]}
        self.assertIn("care_funding_pipeline", names)
        self.assertNotIn("plan_trust", names)

    def test_mock_fabricated_amount_is_not_returned_as_answer(self):
        fake = FakeBedrock(lambda n, kw: final("建議準備 12,345,678 元。"))
        st, b = svc.handle_agent_request({"message": "要準備多少？", **Z}, bedrock=fake)
        self.assertEqual(st, 200)
        self.assertNotIn("answer", b)
        self.assertIn("answer_unverified", b)
        self.assertEqual(b["amount_check"]["status"], "failed")

    def test_mock_model_cannot_override_client(self):
        def script(n, kw):
            if n == 1:
                return tool_use("estate_tax_estimate", {"client_id": "C-0002", "death_date": "2027-03-01"})
            if n == 2:
                return tool_use("estate_tax_estimate", {"death_date": "2027-03-01"}, "t2")
            a = amount(last_result(kw)[0], "estate_tax.gross_estate")
            return final(f"遺產總額 {a['value']:,} 元 [{a['ref']}]。")
        st, b = svc.handle_agent_request({"message": "遺產稅？", "client_id": "C-0001"}, bedrock=FakeBedrock(script))
        self.assertEqual(st, 200, b)
        self.assertEqual((b["trace"][0]["ok"], b["trace"][0]["error"]["code"]), (False, "forbidden_argument"))
        self.assertTrue(b["trace"][1]["ok"])
        self.assertEqual({e["client_id"] for e in b["amount_ledger"]}, {"C-0001"})
        gross = next(e for e in b["amount_ledger"] if e["field"] == "estate_tax.gross_estate")
        self.assertEqual(gross["value"], 205_000_000)
        self.assertEqual(b["amount_check"]["status"], "passed")

    def test_mock_switching_clients_starts_fresh(self):
        def make(msg_field="estate_tax.gross_estate"):
            def script(n, kw):
                if n == 1:
                    return tool_use("estate_tax_estimate", {"death_date": "2027-03-01"})
                a = amount(last_result(kw)[0], msg_field)
                return final(f"遺產總額 {a['value']:,} 元 [{a['ref']}]。")
            return FakeBedrock(script)
        f1, f2 = make(), make()
        svc.handle_agent_request({"message": "林董遺產稅", "client_id": "C-0001"}, bedrock=f1)
        st, b = svc.handle_agent_request({"message": "陳董遺產稅", "client_id": "C-0002"}, bedrock=f2)
        self.assertEqual(st, 200, b)
        self.assertEqual({e["client_id"] for e in b["amount_ledger"]}, {"C-0002"})
        self.assertEqual(next(e for e in b["amount_ledger"] if e["field"] == "estate_tax.gross_estate")["value"], 275_000_000)
        first = f2.calls[0]
        self.assertEqual(len(first["messages"]), 1)
        self.assertEqual(first["messages"][0]["content"][0]["text"], "陳董遺產稅")
        self.assertIn("C-0002", first["system"][0]["text"])
        self.assertNotIn("C-0001", first["system"][0]["text"])

    def test_mock_tool_failure_is_structured(self):
        def script(n, kw):
            if n == 1:
                return tool_use("trigger_verify", {"scenario": "activated"})
            env, status = last_result(kw)
            self.assertEqual((status, env["error"]["code"]), ("error", "missing_data"))
            return final("此客戶沒有觸發事件資料，請顧問補件後再評估。")
        st, b = svc.handle_agent_request({"message": "啟動了嗎？", "client_id": "C-0002"}, bedrock=FakeBedrock(script))
        self.assertEqual(st, 200)
        self.assertEqual(b["trace"][0]["error"]["code"], "missing_data")
        self.assertEqual(b["amount_check"]["status"], "passed")
        self.assertIn("answer", b)

    def test_mock_bedrock_exception_sanitized(self):
        def boom(n, kw):
            raise RuntimeError("AccessDenied arn:aws:iam::123456789012:role/secret")
        st, b = svc.handle_agent_request({"message": "hi", "client_id": "C-0001"}, bedrock=FakeBedrock(boom))
        text = json.dumps(b, ensure_ascii=False)
        self.assertEqual((st, b["error"]["code"]), (502, "bedrock_error"))
        self.assertNotIn("arn:aws", text)
        self.assertNotIn("123456789012", text)

    def test_mock_max_turns(self):
        fake = FakeBedrock(lambda n, kw: tool_use("get_client_profile", {}, f"t{n}"))
        st, b = svc.handle_agent_request({"message": "hi", "client_id": "C-0001"}, bedrock=fake)
        self.assertEqual((st, b["ok"], b["error"]["code"]), (200, False, "max_turns"))
        self.assertNotIn("answer", b)
        self.assertEqual(len(fake.calls), 8)

    def test_invalid_context_rejected_before_bedrock(self):
        fake = FakeBedrock(lambda n, kw: final("x"))
        st, b = svc.handle_agent_request({"message": "x", "client_id": "zhang_handout_2026"}, bedrock=fake)
        self.assertEqual((st, b["error"]["code"]), (400, "context_invalid"))
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
