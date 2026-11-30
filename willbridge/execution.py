"""依狀態產出「待人員審核」的執行清單。AI 不直接下單、不直接撥款。"""
from __future__ import annotations

from . import rules_2026 as R
from .models import Client


def execution_plan(client: Client, state: str) -> list[dict]:
    w = client.wishes
    if state == "ACTIVATED":
        items = [
            ("受託人", f"依信託契約每月撥付醫療照護與生活費 {w.monthly_care_budget:,} 元"),
            ("受託人", "信託內基金依契約約定的投資範圍繼續管理，不因委託人失能而贖回"),
            ("意定監護人", f"由 {w.voluntary_guardian or '（未指定，需法院選任）'} 聲請意定監護生效"),
            ("意定監護人", f"會同開具財產清冊陳報法院（{R.LEGAL_REFS['civil_1099']}）"),
            ("信託監察人", f"{w.trust_supervisor or '（未指定）'} 每月檢視撥付紀錄"),
            ("理專", "通知所有指定聯絡人目前狀態，並開放透明帳本"),
        ]
        if w.business_succession:
            items.append(("律師／會計師", f"依事前安排處理企業接班：{w.business_succession}"))
    elif state == "DECEASED":
        items = [
            ("繼承人", f"死亡之日起 {R.ESTATE_TAX_FILING_MONTHS} 個月內申報遺產稅"),
            ("理專", "整理財產清冊與申報所需文件清單，交會計師"),
            ("受託人", "依信託契約將信託財產交付受益人"),
            ("繼承人", "以預留的保險金繳納遺產稅，再辦理繼承登記"),
        ]
    elif state == "VERIFYING":
        items = [("信託專員", "核對醫療或法律文件真偽"),
                 ("理專", "請尚未確認的角色（非上傳文件者）完成確認；確認前不啟動任何撥付或處分")]
    elif state == "CARE_CHECK":
        items = [("行員", "臨櫃或電話關懷提問，確認交易是否為本人意願"),
                 ("理專", "依約通知所有指定聯絡人（不只一位）")]
    else:
        items = [("理專", "每年與客戶覆核一次意願與資產配置")]
    return [{"owner": o, "task": t, "requires_human_approval": True} for o, t in items]
