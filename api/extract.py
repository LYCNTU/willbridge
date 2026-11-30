"""Vercel Python 函式：POST /api/extract  {"name": "...", "mime": "image/png", "b64": "..."}

用 Amazon Bedrock 讀取圖片或 PDF（對帳單、庫存明細、保單、稅單），強制以 record_document 工具回傳結構化資料，
格式與 public/agent.js 的 parseDoc 相同。未設定 BEDROCK_MODEL_ID 時回傳 503，前端改請使用者上傳文字檔或範例文件。
"""
import base64
import json
import os
from http.server import BaseHTTPRequestHandler

MAX_BYTES = 4_000_000  # Vercel 請求上限約 4.5 MB

SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": ["deposit", "fund", "bond", "policy", "tax", "unknown"]},
        "items": {"type": "array", "description": "存款、基金、債券部位；金額一律換算為新臺幣元",
                  "items": {"type": "object", "properties": {
                      "name": {"type": "string"},
                      "kind": {"type": "string", "enum": ["deposit", "fund", "foreign_bond"]},
                      "market_value": {"type": "number"}}, "required": ["name", "kind", "market_value"]}},
        "policies": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "sum_assured": {"type": "number"}, "premium_paid": {"type": "number"},
            "single_premium": {"type": "boolean"}, "issue_date": {"type": "string", "description": "YYYY-MM-DD"},
            "insured_age_at_issue": {"type": "number"},
            "beneficiaries": {"type": "array", "items": {"type": "string"}}},
            "required": ["name", "sum_assured"]}},
        "taxable_real_estate": {"type": "number", "description": "房屋評定現值加土地公告現值，新臺幣元"},
        "checks": {"type": "array", "items": {"type": "string"}, "description": "你做過的核對，例如加總是否等於合計"},
        "warnings": {"type": "array", "items": {"type": "string"}, "description": "看不清楚、缺漏或前後矛盾之處"},
    },
    "required": ["type", "items", "policies", "checks", "warnings"],
}

PROMPT = ("你是華南銀行的建檔助理。請讀這份客戶文件，只記錄文件上明確寫出的數字，不要推測。"
          "外幣請依文件上的匯率換算為新臺幣；文件沒有匯率就不要換算，並在 warnings 說明。"
          "看不清楚的欄位寫進 warnings。用繁體中文。")


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if not os.getenv("BEDROCK_MODEL_ID"):
            return self._send(503, {"offline": True, "error": "尚未設定 BEDROCK_MODEL_ID"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            raw = base64.b64decode(req.get("b64", ""))
            if not raw or len(raw) > MAX_BYTES:
                return self._send(400, {"error": "檔案是空的或超過 4 MB"})
            mime, name = req.get("mime", ""), req.get("name", "document")
            if mime == "application/pdf":
                block = {"document": {"format": "pdf", "name": "upload", "source": {"bytes": raw}}}
            elif mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
                block = {"image": {"format": mime.split("/")[1].replace("jpg", "jpeg"), "source": {"bytes": raw}}}
            else:
                return self._send(400, {"error": "只支援 PNG、JPEG、WEBP、GIF 圖片或 PDF"})
            import boto3
            client = boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "us-east-1"))
            resp = client.converse(
                modelId=os.environ["BEDROCK_MODEL_ID"],
                messages=[{"role": "user", "content": [block, {"text": PROMPT}]}],
                toolConfig={"tools": [{"toolSpec": {"name": "record_document", "description": "記錄文件內容",
                                                    "inputSchema": {"json": SCHEMA}}}],
                            "toolChoice": {"tool": {"name": "record_document"}}},
            )
            out = next(b["toolUse"]["input"] for b in resp["output"]["message"]["content"] if "toolUse" in b)
            for it in out.get("items", []):
                it["taxable_value"] = it["market_value"]
            for i, p in enumerate(out.get("policies", [])):
                p.setdefault("premium_paid", 0)
                p.setdefault("single_premium", False)
                p.setdefault("issue_date", "")
                p.setdefault("insured_age_at_issue", 0)
                p.setdefault("beneficiaries", [])
                p.update({"id": f"P{i + 1}", "ill_at_issue": False, "financed_by_loan": False})
            out.setdefault("taxable_real_estate", 0)
            out["name"] = name
            out["checks"] = ["由 Amazon Bedrock 讀取"] + out.get("checks", [])
            self._send(200, out)
        except Exception as e:
            self._send(500, {"error": str(e)})
