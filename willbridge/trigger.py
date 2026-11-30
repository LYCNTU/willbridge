"""觸發與驗證：不以年齡判斷，只看事件；行為訊號永遠不會直接啟動計畫。

狀態機：PLANNED → CARE_CHECK（只有行為訊號）→ VERIFYING（有文件，等確認）→ ACTIVATED
        ACTIVATED → SUSPENDED（本人恢復，可自行取消）→ PLANNED
        任何狀態 → DECEASED（死亡證明）→ 傳承交棒
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import TriggerEvent, Approval

DEFAULT_REQUIRED_ROLES = {"trust_supervisor": 1, "designated_contact": 1, "bank_trust_officer": 1}


@dataclass
class TriggerDecision:
    state: str
    reasons: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    notify: list = field(default_factory=list)


def evaluate(events: list[TriggerEvent], approvals: list[Approval],
             required_roles: dict[str, int] | None = None,
             all_contacts: list[str] | None = None) -> TriggerDecision:
    required_roles = required_roles or DEFAULT_REQUIRED_ROLES
    all_contacts = all_contacts or []

    if any(e.kind == "death" and e.document_verified for e in events):
        return TriggerDecision("DECEASED", ["已核對死亡證明"], [], all_contacts)

    docs = [e for e in events if e.kind in {"medical", "legal"} and e.document_verified]
    behavior = [e for e in events if e.kind == "behavior"]

    if not docs:
        if behavior:
            return TriggerDecision(
                "CARE_CHECK",
                [f"行為訊號：{e.detail}" for e in behavior] + ["行為訊號只啟動關懷確認，不會啟動計畫"],
                ["需醫療或法律文件"], all_contacts)
        return TriggerDecision("PLANNED", ["無觸發事件"])

    uploaders = {e.submitted_by for e in docs}
    reasons = [f"已核對文件：{e.detail}" for e in docs]
    missing = []
    for role, n in required_roles.items():
        valid = [a for a in approvals if a.role == role and a.approved and a.person not in uploaders]
        if len(valid) < n:
            missing.append(f"{role} 尚缺 {n - len(valid)} 位確認（上傳文件者不得自行確認）")
    if any(a.role == "client" and not a.approved for a in approvals):
        return TriggerDecision("SUSPENDED", ["本人表示反對或已恢復，計畫暫停"], [], all_contacts)
    if missing:
        return TriggerDecision("VERIFYING", reasons, missing, all_contacts)
    return TriggerDecision("ACTIVATED", reasons + ["多方確認完成"], [], all_contacts)
