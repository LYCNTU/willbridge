"""資料模型：客戶、資產、保單、意願、觸發事件。全部為模擬資料，不連接真實帳戶。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import date
from pathlib import Path
from typing import Optional


@dataclass
class Asset:
    id: str
    name: str
    kind: str                 # deposit | fund | foreign_bond | real_estate | private_equity | ncd ...
    market_value: int         # 市價（元）
    taxable_value: int        # 課稅價值（不動產用公告現值等，元）
    institution: str = "華南銀行"
    in_trust: bool = False    # 是否已放入信託
    liquid: bool = False      # 是否可在短期內變現


@dataclass
class Policy:
    id: str
    name: str
    sum_assured: int
    premium_paid: int
    single_premium: bool       # 躉繳
    issue_date: str            # YYYY-MM-DD
    insured_age_at_issue: int  # 財政部態樣之一以投保年齡判斷，僅用於稅務自檢
    ill_at_issue: bool         # 投保時已知罹患重大疾病
    financed_by_loan: bool     # 舉債投保
    beneficiaries: list[str] = field(default_factory=list)
    has_insurance_trust: bool = False


@dataclass
class Gift:
    to: str
    relation: str              # spouse | child | child_spouse | other
    amount: int
    gift_date: str


@dataclass
class Wishes:
    monthly_care_budget: int               # 失能後每月醫療照護與生活支出
    voluntary_guardian: Optional[str]      # 意定監護人
    trust_supervisor: Optional[str]        # 信託監察人
    designated_contacts: list[str] = field(default_factory=list)
    business_succession: str = ""
    notes: str = ""


@dataclass
class Family:
    spouse: bool
    children: int
    parents: int = 0
    disabled_dependents: int = 0


@dataclass
class Client:
    id: str
    name: str
    family: Family
    assets: list[Asset]
    liabilities: int
    policies: list[Policy]
    gifts: list[Gift]
    wishes: Wishes

    @staticmethod
    def from_json(path: str | Path) -> "Client":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return Client(
            id=raw["id"],
            name=raw["name"],
            family=Family(**raw["family"]),
            assets=[Asset(**a) for a in raw["assets"]],
            liabilities=raw["liabilities"],
            policies=[Policy(**p) for p in raw["policies"]],
            gifts=[Gift(**g) for g in raw.get("gifts", [])],
            wishes=Wishes(**raw["wishes"]),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TriggerEvent:
    id: str
    kind: str                  # medical | legal | behavior
    detail: str                # 例如 "醫師診斷證明：持續昏迷"
    submitted_by: str
    event_date: str
    document_verified: bool = False


@dataclass
class Approval:
    role: str                  # trust_supervisor | designated_contact | bank_trust_officer
    person: str
    approved: bool
    approval_date: str


def parse_date(s: str) -> date:
    return date.fromisoformat(s)
