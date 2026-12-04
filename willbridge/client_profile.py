"""客戶識別與資料載入（最小版本，第一批）。

規則：
- 每次載入都必須明確給 client_id；缺少或未知時拋出 ValueError，不會預設任何客戶（包括林董）。
- 每次呼叫都重新讀檔並回傳新物件，不同客戶、不同呼叫之間不共用可變資料。
- 林董以 data/demo_client.json 為主要資料來源；與 public/hncb.html 的差異列在 KNOWN_DISCREPANCIES，
  狀態為待組員確認，本模組不自行認定哪一邊正確。
- 檔案沒有的欄位標示為 unknown／None，不補 False 或 0。
所有客戶皆為虛構示範資料。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .models import Asset, Client, Family, Gift, Policy, Wishes

DATA = Path(__file__).resolve().parent.parent / "data"

# models.Wishes 中沒有預設值、但型別允許 None 的欄位：資料檔缺少時以 None 載入並列入 unknown_fields
OPTIONAL_UNKNOWN_WISHES = ("voluntary_guardian", "trust_supervisor")

REGISTRY = {
    "C-0001": {"label": "林先生（虛構）", "mode": "quick", "format": "models.Client", "file": "demo_client.json",
               # 林董專屬的示範資料；其他客戶沒有這些檔案時，工具回報缺資料，不改用林董的資料
               "extras": {"plan": "demo_plan.json", "triggers": "demo_triggers.json",
                          "transactions": "demo_transactions.json"}},
    "C-0002": {"label": "陳先生（虛構）", "mode": "quick", "format": "models.Client", "file": "demo_client_chen.json"},
    "zhang_handout_2026": {"label": "張氏夫婦（講義教學案例，虛構人物）", "mode": "detailed",
                           "format": "household_case", "file": "case_zhang_handout.json"},
}

# 與 public/hncb.html 內嵌 CLIENTS 的差異（2026-12-03 讀檔比對）。primary_value 必須與 data/ 檔案一致，
# tests/test_client_profile.py 會檢查；frontend_value 為 hncb.html 的值。未經組員確認前不得擅自採用任一邊。
KNOWN_DISCREPANCIES = {
    "C-0001": {
        "primary_source": "data/demo_client.json",
        "compared_with": "public/hncb.html CLIENTS.lin",
        "status": "pending_team_confirmation",
        "items": [
            {"field": "policies.P2.ill_at_issue", "primary_value": False, "frontend_value": True,
             "affects": ["tax_risk.lint_policies", "estate_tax_conservative"], "category": "tax"},
            {"field": "gifts", "primary_value": [{"to": "長子", "relation": "child", "amount": 2440000,
                                                  "gift_date": "2025-06-01"}],
             "frontend_value": [], "affects": ["estate.deemed_gifts", "tax_risk.lint_gifts"], "category": "tax"},
            {"field": "wishes.designated_contacts", "primary_value": ["配偶", "長子", "長女"],
             "frontend_value": ["配偶", "長子"], "affects": ["trigger.evaluate"], "category": "family"},
            {"field": "wishes.business_succession", "primary_value": "股權分 3 年交給長女，期間由專業經理人代管",
             "frontend_value": "長子接班", "affects": ["顯示文字", "接班規劃"], "category": "family"},
            {"field": "wishes.trust_supervisor", "primary_value": "會計師 王小姐（虛構）",
             "frontend_value": None, "affects": ["products.match supervisor 需求"], "category": "family"},
        ],
        "frontend_only_fields": {"age": 65, "health": "early_cognitive",
                                 "goals": {"care_monthly": 200000, "care_years": 15}},
        "note": "frontend_only_fields 不在主要資料檔中；Python 端視為未知，不採用前端值。",
    },
    "C-0002": {
        "primary_source": "data/demo_client_chen.json",
        "compared_with": "public/hncb.html CLIENTS.chen",
        "status": "pending_team_confirmation",
        "items": [],
        "frontend_only_fields": {"age": 55, "health": "healthy", "goals": {"care_monthly": 250000, "care_years": 20}},
        "data_issues": ["wishes.trust_supervisor 缺少：Client.from_json 會因必要欄位不足而失敗；load_quick_client 改以 None 載入並列入 "
                        "unknown_fields（表示未知，不是確定沒有監察人），涉及信託監察人的規劃待組員確認"],
        "note": "陳董主要欄位一致；前端多出的年齡、健康狀態與目標不在主要資料檔中，Python 端視為未知。",
    },
}


def require_client_id(client_id) -> str:
    """Return a stripped client_id or raise. Never falls back to a default client."""
    if not isinstance(client_id, str) or not client_id.strip():
        raise ValueError("缺少 client_id：每次計算都必須明確指定客戶，不會預設使用任何客戶")
    cid = client_id.strip()
    if cid not in REGISTRY:
        raise ValueError(f"未知的 client_id：{cid}")
    return cid


def list_clients() -> list:
    """Registered demo clients. Household cases also list their client members and care scenarios so a UI can
    build an explicit (client_id, member_id, scenario_id) context before calling any tool."""
    out = []
    for k, v in REGISTRY.items():
        item = {"client_id": k, "label": v["label"], "mode": v["mode"], "format": v["format"]}
        if v["format"] == "household_case":
            raw = json.loads((DATA / v["file"]).read_text(encoding="utf-8"))
            item["members"] = [{"id": m.get("id"), "label": m.get("label"), "role": m.get("role")}
                               for m in raw.get("members") or [] if m.get("role") in ("client", "client_spouse")]
            item["scenarios"] = [{"id": o.get("id"), "label": o.get("label"), "member": o.get("member")}
                                 for o in raw.get("simulation_overlays") or []]
        out.append(item)
    return out


def load_client_profile(client_id) -> dict:
    """Fresh copy of one client's data plus identity metadata."""
    cid = require_client_id(client_id)
    meta = REGISTRY[cid]
    raw = json.loads((DATA / meta["file"]).read_text(encoding="utf-8"))
    inner = raw.get("id") if meta["format"] == "models.Client" else raw.get("case_id")
    if inner != cid:
        raise ValueError(f"資料檔 {meta['file']} 內的識別碼 {inner} 與 client_id {cid} 不一致")
    profile = {"client_id": cid, "label": meta["label"], "mode": meta["mode"], "format": meta["format"],
               "source_file": f"data/{meta['file']}", "data": raw}
    if meta["format"] == "models.Client":
        # 主要資料檔沒有的欄位：標示未知，不補 False 或 0
        profile["health_status"] = raw.get("health", "unknown")
        profile["age"] = raw.get("age")
        w = raw.get("wishes") or {}
        profile["unknown_fields"] = [f"wishes.{k}" for k in OPTIONAL_UNKNOWN_WISHES if k not in w]
    else:
        profile["unknown_fields"] = []
    return profile


def load_quick_client(client_id) -> Client:
    """models.Client for a quick-mode client. Missing optional wishes fields are loaded as None (unknown) and listed
    in load_client_profile(...)['unknown_fields']; required numeric or structural fields are never filled."""
    p = load_client_profile(client_id)
    if p["format"] != "models.Client":
        raise ValueError(f"{p['client_id']} 是家戶案例，不是快速模式的 models.Client")
    raw = p["data"]
    w = dict(raw.get("wishes") or {})
    for k in OPTIONAL_UNKNOWN_WISHES:
        w.setdefault(k, None)
    try:
        return Client(id=raw["id"], name=raw["name"], family=Family(**raw["family"]),
                      assets=[Asset(**a) for a in raw["assets"]], liabilities=raw["liabilities"],
                      policies=[Policy(**x) for x in raw["policies"]], gifts=[Gift(**g) for g in raw.get("gifts", [])],
                      wishes=Wishes(**w))
    except (TypeError, KeyError) as e:
        raise ValueError(f"{p['client_id']} 的資料檔缺少 models.Client 必要欄位（{e}）；不自動補值，需組員確認") from None


def client_extras(client_id) -> dict:
    """Paths of client-specific demo files (plan, triggers, transactions). Empty when the client has none."""
    cid = require_client_id(client_id)
    return {k: DATA / f for k, f in (REGISTRY[cid].get("extras") or {}).items()}


def load_household_case(client_id) -> dict:
    p = load_client_profile(client_id)
    if p["format"] != "household_case":
        raise ValueError(f"{p['client_id']} 不是家戶案例")
    return p["data"]


def known_discrepancies(client_id):
    cid = require_client_id(client_id)
    d = KNOWN_DISCREPANCIES.get(cid)
    return copy.deepcopy(d) if d else None
