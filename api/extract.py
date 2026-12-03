"""Vercel Python 函式：POST /api/extract  {"name": "...", "mime": "...", "b64": "...", "slot": "will"}

用 Amazon Bedrock 讀取客戶上傳的文件、照片、錄音或錄影，強制以 record_document 工具回傳結構化資料，
格式與 public/agent.js 的 parseDoc 相同（含 fields），前端再用同一套規則逐份核對。

- 照片、PDF：BEDROCK_MODEL_ID（例如 Amazon Nova Lite / Pro）
- 錄音、錄影：BEDROCK_MEDIA_MODEL_ID，需支援聲音輸入的模型（例如 Amazon Nova 2 Omni）；未設定時沿用 BEDROCK_MODEL_ID。
  錄影同時送影像與聲音區塊；Nova 第一代不處理影片裡的聲音，所以錄影要讀出說話內容需用支援聲音的模型。
- Vercel 請求上限約 4.5 MB，所以單檔限 4 MB；正式版改為瀏覽器直傳 S3，再以 s3Location 交給 Bedrock。
未設定 BEDROCK_MODEL_ID 時回傳 503，前端提示改用文字檔或範例。
"""
import base64
import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from willbridge import bedrock  # noqa: E402  共用的 Bedrock 呼叫模組（mock/real、限流、錯誤處理）

MAX_BYTES = 4_000_000

IMAGE = {"image/png": "png", "image/jpeg": "jpeg", "image/jpg": "jpeg", "image/webp": "webp", "image/gif": "gif"}
VIDEO = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm", "video/x-matroska": "mkv", "video/3gpp": "three_gp"}
AUDIO = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/mp4": "m4a", "audio/x-m4a": "m4a", "audio/m4a": "m4a", "audio/wav": "wav",
         "audio/x-wav": "wav", "audio/wave": "wav", "audio/webm": "webm", "audio/ogg": "ogg", "audio/aac": "aac", "audio/flac": "flac"}
AUDIO_FROM_VIDEO = {"mp4": "mp4", "webm": "webm", "mkv": "mkv"}  # AudioBlock 也接受這些容器格式

TYPES = ["deposit", "fund", "bond", "policy", "tax", "id", "household", "assets_list", "trust", "will", "medical", "wish", "people", "unknown"]

SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": TYPES},
        "items": {"type": "array", "description": "只有存款、基金、債券填這裡；金額一律換算為新臺幣元",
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
        "taxable_real_estate": {"type": "number", "description": "只有稅單填：房屋評定現值加土地公告現值，新臺幣元"},
        "fields": {"type": "object", "description": "其他文件的欄位，日期一律 YYYY-MM-DD，親屬關係用「本人、配偶、長子、長女、次子、次女」",
                   "properties": {
                       "owner_name": {"type": "string", "description": "文件上的本人姓名（戶名、立遺囑人、委託人、病人）"},
                       "birth_date": {"type": "string"}, "second_id": {"type": "string", "description": "第二證件種類"},
                       "members": {"type": "array", "items": {"type": "object", "properties": {
                           "relation": {"type": "string"}, "name": {"type": "string"}}}},
                       "spouse": {"type": "boolean"}, "children": {"type": "number"}, "apply_date": {"type": "string"},
                       "real_estate": {"type": "number", "description": "財產歸屬資料清單上房屋與土地的價值合計"},
                       "equity": {"type": "array", "items": {"type": "object", "properties": {
                           "name": {"type": "string"}, "qty": {"type": "string"}, "face": {"type": "number"}}}},
                       "form": {"type": "string", "enum": ["自書", "公證", "密封", "代筆", "口授", ""]},
                       "date": {"type": "string", "description": "遺囑訂立日"},
                       "handwritten": {"type": "boolean", "description": "遺囑看起來是否全文手寫"},
                       "signed": {"type": "boolean"}, "witnesses": {"type": "number"},
                       "bequests": {"type": "array", "items": {"type": "string"}}, "heirs": {"type": "array", "items": {"type": "string"}},
                       "home_to": {"type": "string"},
                       "trustee": {"type": "string"}, "beneficiary": {"type": "string"}, "signed_date": {"type": "string"},
                       "kind": {"type": "string"}, "funded": {"type": "boolean"}, "assets_text": {"type": "string"},
                       "diagnosis": {"type": "string"}, "diagnosis_date": {"type": "string"}, "cdr": {"type": "string"},
                       "cognitive": {"type": "boolean"}, "capable": {"type": "boolean", "description": "醫囑是否寫明可理解並表達意思"},
                       "transcript": {"type": "string", "description": "錄音或錄影的逐字稿（繁體中文）"},
                       "recorded": {"type": "string"}, "present": {"type": "string", "description": "在場的人"},
                       "family_present": {"type": "boolean"}, "monthly": {"type": "number", "description": "客戶說的每月照顧花費，新臺幣元"},
                       "guardian": {"type": "string"}, "contacts": {"type": "array", "items": {"type": "string"}},
                       "keep_home": {"type": "boolean"},
                       "supervisor": {"type": "string"}, "supervisor_relation": {"type": "string"}, "agree": {"type": "string"}}},
        "checks": {"type": "array", "items": {"type": "string"}, "description": "你做過的核對，例如加總是否等於合計"},
        "warnings": {"type": "array", "items": {"type": "string"}, "description": "看不清楚、缺漏、前後矛盾或不符合形式要件之處"},
    },
    "required": ["type", "items", "policies", "fields", "checks", "warnings"],
}

SLOT_HINT = {
    "id": "身分證與第二證件", "household": "戶籍謄本", "assets_list": "國稅局財產歸屬資料清單", "deposit": "存款對帳單或存摺",
    "fund": "基金庫存明細", "bond": "海外債券庫存", "policy": "保單明細", "tax": "房屋稅或地價稅繳款書", "trust": "信託契約",
    "will": "遺囑", "medical": "醫師診斷證明", "wish": "客戶說明照顧意願的錄音或錄影", "people": "信託監察人與指定聯絡人資料",
}

PROMPT = ("你是華南銀行的信託建檔助理。理專說這份應該是「{hint}」。請先判斷它實際上是哪一種文件填入 type，"
          "不是預期的種類也照實填。只記錄明確看到或聽到的內容，不要推測。外幣依文件上的匯率換算為新臺幣；"
          "沒有匯率就不要換算，並寫進 warnings。看不清楚、聽不清楚的地方寫進 warnings。"
          "遺囑請判斷形式與是否全文手寫；錄音錄影請先寫出逐字稿，再整理每月花費、監護人人選、要通知的人、是否保留自住房屋，"
          "並記下在場的人。用繁體中文。")


def build_block(mime: str, raw: bytes) -> list:
    if mime == "application/pdf":
        return [{"document": {"format": "pdf", "name": "upload", "source": {"bytes": raw}}}]
    if mime in IMAGE:
        return [{"image": {"format": IMAGE[mime], "source": {"bytes": raw}}}]
    if mime in AUDIO:
        return [{"audio": {"format": AUDIO[mime], "source": {"bytes": raw}}}]
    if mime in VIDEO:
        fmt = VIDEO[mime]
        blocks = [{"video": {"format": fmt, "source": {"bytes": raw}}}]
        if fmt in AUDIO_FROM_VIDEO:
            blocks.append({"audio": {"format": AUDIO_FROM_VIDEO[fmt], "source": {"bytes": raw}}})
        return blocks
    raise ValueError("只支援照片（PNG、JPEG、WEBP）、PDF、錄音（mp3、m4a、wav、webm）或錄影（mp4、mov、webm）")


class handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        # Mock 模式（雲端、無憑證）回 503，前端自動改用內建範例；真實擷取由本機設好 AWS 後執行。
        if bedrock.current_mode() == "mock":
            return self._send(503, {"offline": True,
                                    "error": "雲端目前為 Mock 模式，未串接真實 Bedrock；請改用文字檔／內建範例，或在本機設定 AWS 憑證後執行"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            raw = base64.b64decode(req.get("b64", ""))
            if not raw or len(raw) > MAX_BYTES:
                return self._send(400, {"error": "檔案是空的或超過 4 MB"})
            mime, name, slot = req.get("mime", ""), req.get("name", "document"), req.get("slot", "")
            try:
                blocks = build_block(mime, raw)
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            media = mime in AUDIO or mime in VIDEO
            # 錄音／錄影可用專屬媒體模型；未設定時交給共用模組用預設模型
            model = (os.getenv("BEDROCK_MEDIA_MODEL_ID") if media else None)
            resp = bedrock.get_session().converse(
                messages=[{"role": "user", "content": blocks + [{"text": PROMPT.format(hint=SLOT_HINT.get(slot, "客戶文件"))}]}],
                tool_config={"tools": [{"toolSpec": {"name": "record_document", "description": "記錄文件內容",
                                                     "inputSchema": {"json": SCHEMA}}}],
                             "toolChoice": {"tool": {"name": "record_document"}}},
                model_id=model,
            )
            out = next(b["toolUse"]["input"] for b in resp["output"]["message"]["content"] if "toolUse" in b)
            self._send(200, normalize(out, name, model or bedrock.get_session().model_id, media))
        except bedrock.BedrockError as e:
            # 憑證過期、逾時、節流、權限不足等，回傳乾淨訊息
            self._send(502, {"error": str(e)})
        except Exception as e:
            msg = str(e)
            if "audio" in msg.lower() or "video" in msg.lower():
                msg += "（這個模型可能不支援錄音或錄影，請設定 BEDROCK_MEDIA_MODEL_ID 為支援聲音輸入的模型，或改傳逐字稿）"
            self._send(500, {"error": msg})


def normalize(out: dict, name: str, model: str, media: bool) -> dict:
    for it in out.get("items", []):
        it["taxable_value"] = it["market_value"]
    for i, p in enumerate(out.get("policies", [])):
        p.setdefault("premium_paid", 0)
        p.setdefault("single_premium", False)
        p.setdefault("issue_date", "")
        p.setdefault("insured_age_at_issue", 0)
        p.setdefault("beneficiaries", [])
        p.update({"id": f"P{i + 1}", "ill_at_issue": False, "financed_by_loan": False})
    f = out.setdefault("fields", {})
    if "signed_date" in f:  # 信託契約的簽約日；JS 端沿用 parseDoc 的欄位名 signed
        date = f.pop("signed_date")
        if out.get("type") == "trust":
            f["signed"] = date
    if out.get("type") == "will" and f.get("form") == "自書" and f.get("handwritten") is False:
        out.setdefault("warnings", []).append("這份自書遺囑看起來不是全文親筆；自書遺囑必須全文親筆，打字或列印無效")
    out.setdefault("taxable_real_estate", 0)
    out["name"] = name
    out["info"] = ["錄音錄影不是法律上的遺囑；要指定財產給誰，需另立自書或公證遺囑"] if out.get("type") == "wish" else []
    out["checks"] = [f"由 Amazon Bedrock（{model}）{'聽寫並' if media else ''}讀取"] + out.get("checks", [])
    return out
