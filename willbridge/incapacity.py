"""「如果明天就失能」壓力測試：比較有無事先規劃時，每項資產會遇到的限制。"""
from __future__ import annotations

from . import rules_2026 as R
from .models import Client

_NO_PLAN_EFFECT = {
    "deposit": ("受限", "本人無法下指示；監護人選定並開具財產清冊前，僅能為管理上必要之行為"),
    "fund": ("凍結成長", "監護人不得以受監護人財產再投資基金，只能維持或轉為法定允許標的"),
    "foreign_bond": ("凍結成長", "到期後不得再投資一般債券，只能轉為公債、可轉讓定存單等"),
    "real_estate": ("需法院許可", "代理處分或出租自住不動產須事前經法院許可"),
    "private_equity": ("接班停擺", "股東權須由監護人行使，原定接班安排無法由本人推動"),
}


def stress_test(client: Client) -> dict:
    rows, affected_value, total_value = [], 0, 0
    for a in client.assets:
        total_value += a.market_value
        if a.in_trust:
            status, why = "依約運作", "已放入信託，受託人依契約管理與撥付"
        elif a.kind in R.GUARDIAN_PERMITTED_INVESTMENTS:
            status, why = "可維持", "屬監護人可投資之法定標的"
        else:
            status, why = _NO_PLAN_EFFECT.get(a.kind, ("受限", "需監護人代理"))
        if status not in {"依約運作", "可維持"}:
            affected_value += a.market_value
        rows.append({"asset": a.name, "market_value": a.market_value, "status": status,
                     "reason": why, "ref": R.LEGAL_REFS["trust"] if a.in_trust else R.LEGAL_REFS["civil_1101"]})

    lo, hi = R.GUARDIANSHIP_MONTHS_RANGE
    monthly = client.wishes.monthly_care_budget
    trust_liquid = sum(a.market_value for a in client.assets if a.in_trust)
    care_covered = trust_liquid >= monthly * 12
    return {
        "assets": rows,
        "affected_value": affected_value,
        "total_value": total_value,
        "affected_share": round(affected_value / total_value, 3) if total_value else 0,
        "guardianship_wait_months": f"{lo}–{hi} 個月以上（實務常見，非法定）",
        "family_advance_needed": {"low": monthly * lo, "high": monthly * hi} if not care_covered else {"low": 0, "high": 0},
        "care_funded_by_trust": care_covered,
        "voluntary_guardian_set": bool(client.wishes.voluntary_guardian),
    }


def apply_plan(client: Client, move_to_trust: dict[str, int]) -> Client:
    """模擬清醒時把指定資產放入信託（id -> 金額），回傳新的 Client 物件。"""
    import copy
    from .models import Asset
    c = copy.deepcopy(client)
    new_assets = []
    for a in c.assets:
        amt = move_to_trust.get(a.id, 0)
        if amt <= 0 or a.in_trust:
            new_assets.append(a)
            continue
        amt = min(amt, a.market_value)
        ratio = amt / a.market_value
        new_assets.append(Asset(a.id + "-T", a.name + "（信託）", a.kind, amt,
                                round(a.taxable_value * ratio), a.institution, True, a.liquid))
        if amt < a.market_value:
            new_assets.append(Asset(a.id, a.name, a.kind, a.market_value - amt,
                                    a.taxable_value - round(a.taxable_value * ratio), a.institution, False, a.liquid))
    c.assets = new_assets
    return c
