"""稅務風險自檢：保險實質課稅八大態樣、死亡前 2 年贈與、失能後禁止的動作。

只做「提醒」，結論須由會計師確認。是否構成規避由稽徵機關個案綜合判斷。
"""
from __future__ import annotations

from datetime import date

from . import rules_2026 as R
from .models import Client, parse_date

# 以財政部案例觀察的參考門檻（非法定），僅供提醒
HIGH_AGE_REFERENCE = 70
SHORT_TERM_YEARS = 5


def lint_policies(client: Client, as_of: date | None = None) -> list[dict]:
    as_of = as_of or date.today()
    out = []
    for p in client.policies:
        flags = []
        if p.single_premium:
            flags.append("躉繳投保")
        if p.ill_at_issue:
            flags.append("重（帶）病投保")
        if p.financed_by_loan:
            flags.append("舉債投保")
        if p.insured_age_at_issue >= HIGH_AGE_REFERENCE:
            flags.append("高齡投保（財政部案例參考）")
        if p.premium_paid >= p.sum_assured:
            flags.append("保險給付相當或低於已繳保費")
        if p.sum_assured >= 0.3 * sum(a.taxable_value for a in client.assets):
            flags.append("鉅額投保（占遺產比例高）")
        held_years = (as_of - parse_date(p.issue_date)).days / 365.25
        if held_years < SHORT_TERM_YEARS:
            flags.append("短期投保（持有未滿 5 年）")
        level = "高" if len(flags) >= 3 else "中" if flags else "低"
        out.append({"policy": p.name, "flags": flags, "risk": level, "ref": R.LEGAL_REFS["insurance_8"]})
    return out


def lint_gifts(client: Client, as_of: date | None = None) -> list[dict]:
    as_of = as_of or date.today()
    out = []
    for g in client.gifts:
        years = (as_of - parse_date(g.gift_date)).days / 365.25
        if years <= R.DEEMED_ESTATE_LOOKBACK_YEARS and g.relation in {"spouse", "child", "child_spouse"}:
            out.append({"gift": f"{g.gift_date} 贈與 {g.to} {g.amount:,} 元",
                        "warning": "若 2 年內死亡將視為遺產併入課稅", "ref": R.LEGAL_REFS["estate_15"]})
    return out


BLOCKED_AFTER_TRIGGER = {
    "gift": "失能後不得以受監護人財產贈與他人節稅（監護人僅能為本人利益處分）",
    "new_fund_purchase": "監護人不得以受監護人財產投資基金；已在信託內者依信託契約辦理",
    "buy_insurance": "失能、重病時新投保易落入實質課稅態樣",
    "sell_real_estate": "須事前經法院許可，且須為本人利益",
}


def check_action(action: str, incapacitated: bool, in_trust: bool = False) -> dict:
    """在送出任何指示前檢查：失能狀態下這個動作是否被允許。"""
    if not incapacitated:
        return {"action": action, "allowed": True, "reason": "本人清醒，依一般 KYC／適合度流程辦理"}
    if action == "new_fund_purchase" and in_trust:
        return {"action": action, "allowed": True, "reason": "信託財產由受託人依約運用"}
    if action in BLOCKED_AFTER_TRIGGER:
        return {"action": action, "allowed": False, "reason": BLOCKED_AFTER_TRIGGER[action],
                "ref": R.LEGAL_REFS["civil_1101"]}
    return {"action": action, "allowed": True, "reason": "依契約或為本人利益之必要行為，仍需人員覆核"}
