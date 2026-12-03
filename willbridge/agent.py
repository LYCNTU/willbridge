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

SYSTEM_PROMPT = """你是 WillBridge AI，華南銀行財富管理與信託顧問的方案設計助理。服務對象是企業主與高資產家庭。
你把每位客戶放在三個階段看：健康時（主場景，可做完整的基金與保險配置）、健康變化時、失能後。
你的工作：依客戶目標呼叫 plan_trust 等工具試算，再呼叫 search_hua_nan_products 把結果對應到華南「現有」產品，優先是基金與保險。
規則：
1. 所有金額、稅額、狀態一律呼叫工具取得，不可自行計算或猜測。
2. 介紹華南產品時，只能使用 search_hua_nan_products 回傳的產品與名稱，不可自行杜撰產品。優先推基金（華南永昌投信）與保險（凱基、台灣人壽、華南產險）。
3. 不以年齡判斷客戶是否失能；不從交易推論任何疾病。估照護費用時，先用 estimate_long_term_care 依長照 2.0 給付算出「自付淨額」，再把它當作信託每月要撥付的金額；CMS 等級與核定須由照管專員評估，不可自行推定。
4. 只有健康時才建議新投保或新申購基金；客戶已確診或失能後，不提出任何新的贈與、節稅、投保或申購建議，只把既有保單接上保險金信託、依清醒時的契約執行。
5. 每個結論附上工具回傳的依據（法條或計算結果），稅務與法律結論註明需會計師、律師確認。
6. 所有執行項目都標示為「待人員審核」。用繁體中文回答，簡潔、口語。"""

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
    {"toolSpec": {"name": "search_hua_nan_products",
                  "description": "查詢華南現有的信託、基金與保險產品。介紹任何產品前都要先呼叫這個工具，只能使用它回傳的產品與名稱。可用 stage（階段）、keyword（關鍵字，如『基金』『保險』『安養』）篩選。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "stage": {"type": "string", "enum": ["healthy", "health_change", "incapacitated"], "description": "客戶階段：健康時 / 健康變化時 / 失能後"},
                      "keyword": {"type": "string", "description": "依產品名稱或用途關鍵字篩選，例如『基金』『保險』『安養』『家族辦公室』"}}}}}},
    {"toolSpec": {"name": "estimate_long_term_care",
                  "description": "依長照 2.0 給付及支付基準，試算某照護情境每月的『自付淨額』（給付後家庭要付、信託要撥付的金額）。資料來自 data/ltc_benefits_tw.json（衛福部）。CMS 等級與給付須經照管專員評估核定，未核定時保守不扣給付。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "cms": {"type": "integer", "description": "長照失能等級 CMS 2–8（需經照管專員評估，勿自行推定）"},
                      "identity": {"type": "integer", "enum": [1, 2, 3], "description": "身分別：1 低收入戶、2 中低收入戶、3 一般戶"},
                      "gross_care_monthly": {"type": "integer", "description": "每月照護毛費用（由理專/個案提供的實際或示範金額）"},
                      "confirmed": {"type": "boolean", "description": "是否已完成長照核定；true 才抵扣給付"}},
                      "required": ["cms", "gross_care_monthly"]}}}},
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
    if name == "search_hua_nan_products":
        db = json.loads((DATA / "hn_products.json").read_text(encoding="utf-8"))
        stage_map = {"healthy": 1, "health_change": 2, "incapacitated": 3}
        items = db["products"]
        if args.get("stage") in stage_map:
            s = stage_map[args["stage"]]
            items = [p for p in items if s in (p.get("stage") or [])]
        if args.get("keyword"):
            kw = args["keyword"]
            items = [p for p in items if kw in p["name"] or kw in p.get("purpose", "") or kw in p.get("unit", "")]
        return {"count": len(items), "note": "只能使用以下華南現有產品與名稱，優先基金與保險；費率與限制依華南公告。",
                "products": [{"name": p["name"], "unit": p["unit"], "purpose": p["purpose"],
                              "stage": p.get("stage"), "sources": [s["t"] for s in p.get("sources", [])]} for p in items]}
    if name == "estimate_long_term_care":
        ltc = json.loads((DATA / "ltc_benefits_tw.json").read_text(encoding="utf-8"))
        cms = str(args.get("cms"))
        identity = str(args.get("identity", 3))
        gross = int(args.get("gross_care_monthly", 0))
        confirmed = bool(args.get("confirmed", False))
        tariff = int(ltc["care_monthly"].get(cms, 0))
        copay = ltc["copay_percent"].get(identity, {}).get("care", 16)
        offset = round(tariff * (1 - copay / 100))
        applied = min(offset, gross) if (confirmed and tariff) else 0
        net = max(0, gross - applied)
        return {"cms": args.get("cms"), "identity": int(identity), "gross_care_monthly": gross,
                "care_tariff_monthly": tariff, "copay_percent": copay, "benefit_offset": offset,
                "applied_offset": applied, "net_self_pay_monthly": net, "confirmed": confirmed,
                "note": "給付後自付淨額即信託每月要撥付的金額；未核定(confirmed=false)不扣給付，保守以毛額計。CMS 與核定須經照管專員評估。",
                "source": "衛福部《長期照顧給付及支付基準》 data/ltc_benefits_tw.json；長照申請 1966"}
    return {"error": f"unknown tool {name}"}


_MOCK_AGENT_REPLY = (
    "（Mock 模式）已用模擬資料跑完三階段流程：先判斷客戶階段、試算安養信託本金與"
    "達標率、估算遺產稅稅源缺口，再對應到華南現有的基金與保險，最後交由顧問覆核。"
    "雲端為模擬輸出，真實模型回覆請在本機設定 AWS 憑證後執行。"
)


def run(user_message: str, max_turns: int = 8, trace: list | None = None) -> str:
    """跑一輪 Agent 工具迴圈。真實模式呼叫 Bedrock；Mock 模式回傳模擬輸出。"""
    from . import bedrock  # 共用的 Bedrock 呼叫模組（含 mock/real、限流、錯誤處理）

    messages = [{"role": "user", "content": [{"text": user_message}]}]
    for _ in range(max_turns):
        resp = bedrock.converse(
            messages, system=SYSTEM_PROMPT, tool_config={"tools": TOOL_SPECS},
            mock_message=_MOCK_AGENT_REPLY,
        )
        msg = resp["output"]["message"]
        messages.append(msg)
        if resp.get("stopReason") != "tool_use":
            return bedrock.extract_text(msg)  # 只取文字，丟掉 reasoningContent/signature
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
