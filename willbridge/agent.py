"""AI Agent：用 Amazon Bedrock Converse API 呼叫工具。

生成式 AI 負責訪談、整理與解釋；所有金額、稅額、狀態判斷都由本專案的確定性工具計算。
執行方式（需 AWS 權限與 boto3）：
    export BEDROCK_MODEL_ID=<競賽環境提供的模型 ID>
    python -m willbridge.agent "如果林先生明天中風昏迷，會發生什麼事？"
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

from . import estate, incapacity, tax_risk, trigger, execution, behavior
from .models import Client, TriggerEvent, Approval

DATA = Path(__file__).resolve().parent.parent / "data"

SYSTEM_PROMPT = """你是 WillBridge AI，華南銀行理專的信託方案設計助理。客戶多為確診認知退化初期、仍有意思能力的高資產長者。
你的工作：依客戶目標呼叫 plan_trust 等工具，試算信託本金、現金流、稅源與失能風險，並把結果對應到華南現有產品（安養信託、好好安養信託、保險金信託、以租養老信託、指定聯絡人）。
規則：
1. 所有金額、稅額、狀態一律呼叫工具取得，不可自行計算或猜測。
2. 不以年齡判斷客戶是否失能；不從交易推論任何疾病。
3. 客戶失能後，不提出任何新的贈與、節稅或投保建議；只依清醒時的契約執行。
4. 每個結論附上工具回傳的依據（法條或計算結果），稅務與法律結論註明需會計師、律師確認。
5. 所有執行項目都標示為「待人員審核」。用繁體中文回答，簡潔、口語。"""

TOOL_SPECS = [
    {"toolSpec": {"name": "plan_trust",
                  "description": "目標導向規劃：依每月照護費、年數與達成機率，反覆試算信託本金與配置，產出華南產品組合、稅源與銀行收益。回傳 trace 為每一步試算紀錄。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "care_monthly": {"type": "number", "description": "失能後每月照護與生活費（元，今日幣值）"},
                      "care_years": {"type": "number", "description": "希望撐的年數"},
                      "success_target": {"type": "number", "description": "希望達成的機率，例如 0.9"},
                      "keep_home": {"type": "boolean"},
                      "health": {"type": "string", "enum": ["healthy", "early_cognitive", "unknown"]}}}}}},
    {"toolSpec": {"name": "incapacity_stress_test",
                  "description": "模擬客戶明天失能：每項資產受到的限制、受影響比例、等待監護期間家屬須墊付的費用。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "with_plan": {"type": "boolean", "description": "是否套用清醒時的信託規劃"},
                      "move_to_trust": {"type": "object", "description": "自訂放入信託的金額，資產 id -> 元，例如 {\"A2\": 40000000}"}}}}}},
    {"toolSpec": {"name": "estate_tax_estimate",
                  "description": "依 2026 年稅率估算遺產稅，並檢查保險金是否足以預留稅源。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "death_date": {"type": "string", "description": "假設死亡日 YYYY-MM-DD"}}}}}},
    {"toolSpec": {"name": "tax_risk_lint",
                  "description": "檢查保單的實質課稅八大態樣與死亡前 2 年贈與風險。",
                  "inputSchema": {"json": {"type": "object", "properties": {}}}}},
    {"toolSpec": {"name": "check_action",
                  "description": "送出指示前檢查：在目前狀態下這個動作是否被允許。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "action": {"type": "string", "enum": ["gift", "new_fund_purchase", "buy_insurance", "sell_real_estate", "monthly_payout"]},
                      "incapacitated": {"type": "boolean"},
                      "in_trust": {"type": "boolean"}}, "required": ["action", "incapacitated"]}}}},
    {"toolSpec": {"name": "trigger_verify",
                  "description": "依觸發事件與多方確認，判斷計畫狀態並產出待審核的執行清單。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "scenario": {"type": "string", "enum": ["none", "behavior_only", "docs_pending", "activated", "deceased"]}},
                      "required": ["scenario"]}}}},
    {"toolSpec": {"name": "behavior_scan",
                  "description": "比較近期交易與本人過去習慣，找出需要關懷確認的交易。",
                  "inputSchema": {"json": {"type": "object", "properties": {}}}}},
]


def load_client() -> Client:
    return Client.from_json(DATA / "demo_client.json")


def planned_client(c: Client) -> Client:
    plan = json.loads((DATA / "demo_plan.json").read_text(encoding="utf-8"))
    return incapacity.apply_plan(c, plan["move_to_trust"])


def scenario_events(name: str) -> tuple[list[TriggerEvent], list[Approval]]:
    raw = json.loads((DATA / "demo_triggers.json").read_text(encoding="utf-8"))[name]
    return ([TriggerEvent(**e) for e in raw["events"]], [Approval(**a) for a in raw["approvals"]])


def dispatch(name: str, args: dict) -> dict:
    c = load_client()
    if name == "plan_trust":
        from .planning import plan
        goals = {k: args[k] for k in ("care_monthly", "care_years", "success_target", "keep_home") if k in args}
        r = plan(c, goals=goals, health=args.get("health", "early_cognitive"), assumptions={"sims": 500})
        r["simulation"] = {k: v for k, v in r["simulation"].items() if k != "bands"}
        return r
    if name == "incapacity_stress_test":
        if args.get("move_to_trust"):
            moves = {k: int(v) for k, v in args["move_to_trust"].items()}
            return incapacity.stress_test(incapacity.apply_plan(c, moves))
        return incapacity.stress_test(planned_client(c) if args.get("with_plan") else c)
    if name == "estate_tax_estimate":
        d = date.fromisoformat(args["death_date"]) if args.get("death_date") else date.today()
        r = estate.estimate_estate_tax(c, d)
        risky = tuple(p.id for p, l in zip(c.policies, tax_risk.lint_policies(c, d)) if l["risk"] == "高")
        cons = estate.estimate_estate_tax(c, d, include_policies=risky)
        return {"estate_tax": r.to_dict(), "liquidity": estate.liquidity_check(c, r.tax),
                "conservative": {"if_taxed_policies": risky, "tax": cons.tax, "extra_tax": cons.tax - r.tax}}
    if name == "tax_risk_lint":
        return {"policies": tax_risk.lint_policies(c), "gifts": tax_risk.lint_gifts(c)}
    if name == "check_action":
        if args["action"] == "monthly_payout":
            return {"action": "monthly_payout", "allowed": True, "reason": "依信託契約約定撥付，仍需受託人覆核"}
        return tax_risk.check_action(args["action"], args["incapacitated"], args.get("in_trust", False))
    if name == "trigger_verify":
        ev, ap = scenario_events(args["scenario"])
        d = trigger.evaluate(ev, ap, all_contacts=c.wishes.designated_contacts)
        return {"decision": d.__dict__, "execution_plan": execution.execution_plan(c, d.state)}
    if name == "behavior_scan":
        tx = json.loads((DATA / "demo_transactions.json").read_text(encoding="utf-8"))
        return {"signals": behavior.scan(tx["history"], tx["recent"])}
    return {"error": f"unknown tool {name}"}


def run(user_message: str, max_turns: int = 8, trace: list | None = None) -> str:
    import boto3  # 僅在呼叫 Bedrock 時需要
    client = boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "us-east-1"))
    model_id = os.environ["BEDROCK_MODEL_ID"]
    messages = [{"role": "user", "content": [{"text": user_message}]}]
    for _ in range(max_turns):
        resp = client.converse(modelId=model_id, system=[{"text": SYSTEM_PROMPT}],
                               messages=messages, toolConfig={"tools": TOOL_SPECS})
        msg = resp["output"]["message"]
        messages.append(msg)
        if resp["stopReason"] != "tool_use":
            return "".join(b.get("text", "") for b in msg["content"])
        results = []
        for block in msg["content"]:
            if "toolUse" in block:
                tu = block["toolUse"]
                out = dispatch(tu["name"], tu.get("input", {}))
                if trace is not None:
                    trace.append({"tool": tu["name"], "input": tu.get("input", {})})
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "content": [{"json": out}]}})
        messages.append({"role": "user", "content": results})
    return "（已達最大回合數）"


if __name__ == "__main__":
    print(run(" ".join(sys.argv[1:]) or "請幫林先生做失能壓力測試，並說明清醒時該先完成哪些規劃。"))
