"""AI Agent：用 Amazon Bedrock Converse API 呼叫工具（第二批：明確客戶識別＋共同工具層）。

生成式 AI 負責訪談、整理與解釋；所有金額、稅額、狀態判斷都由本專案的確定性工具計算（willbridge/toolkit.py）。
客戶由後端依顧問選取設定（run 的 client_id／member_id／scenario_id），模型不能變更或查詢其他客戶。
每次 run 建立新的 ToolSession 與對話，不沿用上一位客戶的對話或計算結果。

執行方式（需 AWS 權限與 boto3）：
    set BEDROCK_MODEL_ID=<競賽環境提供的模型 ID>
    python -m willbridge.agent --client C-0001 "如果林先生明天中風昏迷，會發生什麼事？"
    python -m willbridge.agent --client zhang_handout_2026 --member mr --scenario sim_mr_dementia_at_70 "照護資金缺口多少？"

相容性：TOOL_SPECS（組員原本 8 個工具）、load_client()、planned_client()、scenario_events()、dispatch(name, args)
保留給離線腳本（demo.py、scripts/build_snapshot.py、scripts/parity_check.py）與既有測試使用；它們明確綁定林董示範資料，
/api/tool、/api/agent 與 run() 都不會呼叫。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import incapacity, toolkit
from .models import Approval, Client, TriggerEvent

DATA = Path(__file__).resolve().parent.parent / "data"

SYSTEM_PROMPT = """你是 WillBridge AI，華南銀行財富管理與信託顧問的方案設計助理。服務對象是企業主與高資產家庭。
你把每位客戶放在三個階段看：健康時（主場景，可做完整的基金與保險配置）、健康變化時、失能後。
快速模式客戶：依客戶目標呼叫 plan_trust 等工具試算，再呼叫 search_hua_nan_products 對應華南「現有」產品。
家戶詳細模式客戶：先呼叫 care_funding_pipeline 取得照護資金缺口（照護費用、長照核定給付、保險已各扣除一次），
需要時再呼叫 insurance_coverage_gap 說明保障缺口，最後呼叫 product_sets_plan 比較金融產品組合。
規則：
1. 所有金額、稅額、狀態一律呼叫工具取得，不可自行計算、加總、推算或猜測。
2. 回答中每一個金額後面都要緊接著標註工具結果 amounts 裡的 ref，格式為 [R3]，金額以「元」或「萬」表示且與引用值一致；
   沒有 ref 的金額不要寫。系統會逐一核對，對不上的回答會被標示為未驗證。
3. 介紹華南產品時，只能使用 search_hua_nan_products 回傳的產品與名稱，不可自行杜撰產品。
4. 不以年齡判斷客戶是否失能；不從交易推論任何疾病。健康狀態未知時要說明是未知。
5. 只有健康且已確認時才建議新投保或新申購基金；客戶已確診、失能或意思能力有疑義時，不提出新的贈與、節稅、投保或申購建議。
6. 工具回傳 ok=false 時，說明失敗原因與缺少的資料，請顧問補件；不可改用其他客戶的資料，也不可自己估一個數字。
7. 說明尚未確認的條件與風險（pending_confirmation、missing_data、limitations、未核准的給付）。
8. 每個結論附上工具回傳的依據；稅務與法律結論註明需會計師、律師確認。銀行收益是假設費率的估計，不是客戶成本。
9. 所有執行項目都標示為「待顧問人工審核」；你不執行任何金融交易。用繁體中文回答，簡潔、口語。"""

# 組員原本的 8 個工具規格（相容保留；Agent 實際可用工具依客戶模式由 toolkit.agent_tool_specs 決定）
TOOL_SPECS = toolkit.LEGACY_TOOL_SPECS


# ---------------------------------------------------------------- legacy (offline scripts & existing tests only)
def load_client() -> Client:
    """林董示範資料（明確綁定 data/demo_client.json）。只供離線腳本與既有測試；API 與 Agent 不使用。"""
    return Client.from_json(DATA / "demo_client.json")


def planned_client(c: Client) -> Client:
    plan = json.loads((DATA / "demo_plan.json").read_text(encoding="utf-8"))
    return incapacity.apply_plan(c, plan["move_to_trust"])


def scenario_events(name: str) -> tuple[list[TriggerEvent], list[Approval]]:
    raw = json.loads((DATA / "demo_triggers.json").read_text(encoding="utf-8"))[name]
    return ([TriggerEvent(**e) for e in raw["events"]], [Approval(**a) for a in raw["approvals"]])


def dispatch(name: str, args: dict) -> dict:
    """相容介面：林董示範資料的原 8 個工具（離線腳本與既有測試）。新程式請用 toolkit.execute_tool。"""
    return toolkit.legacy_dispatch(name, args)


# ---------------------------------------------------------------- Bedrock agent
def _bedrock_client():
    import boto3  # 僅在呼叫 Bedrock 時需要
    return boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "us-east-1"))


def run(user_message: str, *, client_id: str, member_id: str | None = None, scenario_id: str | None = None,
        max_turns: int = 8, bedrock=None, model_id: str | None = None) -> dict:
    """One conversation for one advisor-selected client. bedrock: injected client (tests use a mock)."""
    ctx = toolkit.resolve_context(client_id, member_id, scenario_id)  # raises toolkit.ToolError
    session = toolkit.ToolSession(ctx)
    client = bedrock if bedrock is not None else _bedrock_client()
    mid = model_id or os.getenv("BEDROCK_MODEL_ID") or ("mock-model" if bedrock is not None else None)
    if not mid:
        raise RuntimeError("尚未設定 BEDROCK_MODEL_ID")
    system = [{"text": SYSTEM_PROMPT + "\n\n" + toolkit.context_prompt(ctx, session)}]
    tools = toolkit.agent_tool_specs(ctx["mode"])
    messages = [{"role": "user", "content": [{"text": user_message}]}]
    trace = []
    notes = {"pending_confirmation": [], "human_review_required": [toolkit.ALWAYS_REVIEW], "warnings": [], "limitations": []}

    def collect(out):
        for k in ("pending_confirmation", "human_review_required", "warnings"):
            for x in out.get(k) or []:
                if x not in notes[k]:
                    notes[k].append(x)
        data = out.get("data")
        for lim in (data.get("limitations") or []) if isinstance(data, dict) else []:
            if lim not in notes["limitations"]:
                notes["limitations"].append(lim)

    def done(**kw):
        return {"context": toolkit.public_context(ctx), "trace": trace, "amount_ledger": session.ledger,
                **{k: v[:40] for k, v in notes.items()}, **kw}

    for turn in range(max_turns):
        resp = client.converse(modelId=mid, system=system, messages=messages, toolConfig={"tools": tools})
        msg = resp["output"]["message"]
        messages.append(msg)
        if resp.get("stopReason") != "tool_use":
            answer = "".join(b.get("text", "") for b in msg.get("content", []))
            return done(answer=answer, amount_check=toolkit.verify_answer_amounts(answer, session.ledger),
                        turns=turn + 1, error=None)
        results = []
        for block in msg.get("content", []):
            if "toolUse" not in block:
                continue
            tu = block["toolUse"]
            inp = tu.get("input") or {}
            out = toolkit.execute_tool(tu.get("name"), inp, session, channel="agent")
            if out["ok"]:
                collect(out)
            trace.append({"tool": tu.get("name"), "input": inp, "ok": out["ok"], "result_id": out.get("result_id"),
                          "error": out.get("error")})
            results.append({"toolResult": {"toolUseId": tu.get("toolUseId"), "content": [{"json": out}],
                                           "status": "success" if out["ok"] else "error"}})
        messages.append({"role": "user", "content": results})
    return done(answer=None, amount_check={"status": "not_applicable", "checked": 0, "issues": []}, turns=max_turns,
                error={"code": "max_turns", "message": "已達最大回合數，未產生回答"})


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="WillBridge Bedrock Agent（需明確指定客戶）")
    ap.add_argument("--client", required=True)
    ap.add_argument("--member")
    ap.add_argument("--scenario")
    ap.add_argument("message", nargs="+")
    a = ap.parse_args(argv)
    r = run(" ".join(a.message), client_id=a.client, member_id=a.member, scenario_id=a.scenario)
    print(json.dumps({k: r[k] for k in ("context", "answer", "amount_check", "error")}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
