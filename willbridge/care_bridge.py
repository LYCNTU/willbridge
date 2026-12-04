"""瀏覽器（public/huanan.html）→ Python 照護引擎的最小橋接層。

重用既有模組，不新增任何財務公式：
- care_costs.estimate_monthly   有來源的照護費用資料庫（data/care_costs_tw.json）→ 每月毛照護費
- care_pipeline.build_care_funding  逐月照護資金需求（CareFundingResult）
- ltc_benefits.load_benefits    法定給付上限與部分負擔（只當參考，不計算任何抵扣）

兩個動作
1. price_rates：把 V6.2 費用表中「有對應資料庫項目」的費率換成 Python 資料庫的金額（目前只有聘僱住家看護與住宿式機構）。
   瀏覽器把它放進 costOptions.costOverrides，所以 V6.2 的現金流、蒙地卡羅、信託試算都使用同一份費率，通膨只在瀏覽器套用一次。
2. run_pipeline：把瀏覽器「最終方案」的照護時間軸（今日幣值、每月毛照護費）交給 care_pipeline，取得缺口、限制與給付狀態。
   此時 Python 的名目序列使用瀏覽器目前的長照成本成長率，結果只作對照，不回填進現金流（避免重複計算通膨）。

範圍限制（也會回傳給前端顯示）
- 沒有「已核定」的政府給付資料與條款層級的保單資料，所以 public_benefits＝[]、policies＝[]：
  Python 端不抵扣任何給付或理賠；瀏覽器端的保險給付狀態（health.js claimState）是唯一的保險抵扣機制。
- 其餘費用項目（居家照護、輕度支持、重度照護、復健、重大疾病一次性支出）資料庫沒有對應的月費組合，維持瀏覽器的示範假設。
- 房型是使用者選擇，不是推論；機構與房價資料是臺北市公開價格。
- 這不是「已登錄案例」的結果：任意客戶的計算全部來自請求內容，不會套用張氏案例或任何固定案例的結果。
"""
from __future__ import annotations

import re

from . import care_costs
from . import care_pipeline as cp
from . import ltc_benefits

BRIDGE_VERSION = "care_bridge/0.1 (2026-12-05)"
CASE_ID = "browser-input"          # 合成案例的識別碼，不是任何已登錄客戶
MEMBER_ID = "client"
ROOMS = ("residential_triple", "residential_double", "residential_single",
         "nursing_shared", "nursing_triple", "nursing_double", "nursing_single")
DEFAULT_ROOM = "residential_double"
MAX_PHASES, MAX_MONTHS_TOTAL = 60, 300

# V6.2 費用表的 costId → 資料庫項目；沒列在這裡的 costId 一律維持瀏覽器示範假設
MAPPED = {
    "live_in_caregiver": {"label": "聘僱住家看護（外籍家庭看護工）", "items": ("migrant_wage_total", "migrant_employment_fee"),
                          "note": "薪資為勞動部 2025 年調查平均值，另加就業安定費；不含保險、膳宿與替代照護費"},
    "institution": {"label": "住宿式機構", "items": None,
                    "note": "臺北市公開價格；房型由使用者選擇；不含個人用品、特殊護理、門診復健與保證金"},
}


def _src(s):
    return {"title": s.get("title"), "url": s.get("url"), "note": s.get("note")}


def price_rates(room: str = DEFAULT_ROOM) -> dict:
    if room not in ROOMS:
        raise ValueError("房型不在照護費用資料庫中")
    db = care_costs.load_costs()
    rates = {}
    for cid, spec in MAPPED.items():
        ids = spec["items"] or (room,)
        est = care_costs.estimate_monthly([{"id": i, "quantity": 1} for i in ids])
        rates[cid] = {
            "monthly_twd": cp.to_twd(est["gross_care_monthly"], f"{cid}.monthly"), "label": spec["label"], "note": spec["note"],
            "items": [{"id": d["id"], "label": d.get("label"), "subtotal_twd": cp.to_twd(d["subtotal_twd"]), "kind": d.get("kind"),
                       "region": d.get("region"), "source": _src(d["source"])} for d in est["items"]],
            "warnings": est["warnings"]}
    return {"engine": BRIDGE_VERSION, "cost_database_version": db.get("version"), "value_basis": "today_value", "room": room,
            "rates": rates, "scope": db.get("scope"),
            "unmapped_note": "居家照護、輕度支持、重度照護、復健與一次性醫療支出：資料庫沒有對應的月費組合，維持瀏覽器示範假設",
            "not_applied": "未扣任何公共給付或保險；通膨只在瀏覽器依經濟情境套用一次"}


def describe() -> dict:
    return {"online": True, "engine": BRIDGE_VERSION, "actions": ["rates", "pipeline"], "rooms": list(ROOMS), "default_room": DEFAULT_ROOM,
            "mapped_cost_ids": {k: v["label"] for k, v in MAPPED.items()}, "pipeline_version": cp.PIPELINE_VERSION,
            "scope": "任意客戶的照護時間軸由請求提供；沒有已核定給付與條款層級保單資料時，不抵扣任何給付或理賠"}


def ltc_reference(cms):
    """法定照顧及專業服務每月給付上限與部分負擔（身分別 3）：只供對照瀏覽器端 care.js 的表格，不是抵扣金額。"""
    if cms is None:
        return None
    try:
        db = ltc_benefits.load_benefits()
        return {"cms": cms, "monthly_cap_twd": int(db["care_monthly"][str(cms)]), "copay_percent_identity_3": db["copay_percent"]["3"]["care"],
                "note": "法定額度上限與部分負擔率；實際抵扣需核定文件，本橋接層不計算任何抵扣"}
    except (KeyError, TypeError, ValueError, OSError):
        return None


def _num(v, name, lo, hi, integer=False):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        raise ValueError(f"{name} 需為 {lo} 到 {hi} 的數字")
    if integer and int(v) != v:
        raise ValueError(f"{name} 需為整數")
    return int(v) if integer else float(v)


def run_pipeline(req: dict) -> dict:
    sid = req.get("scenarioId")
    if not isinstance(sid, str) or not re.fullmatch(r"[A-H]", sid):
        raise ValueError("scenarioId 需為 A 到 H")
    growth = _num(req.get("careGrowth"), "careGrowth", 0, 0.2)
    sched = req.get("schedule")
    if not isinstance(sched, list) or not sched or len(sched) > MAX_PHASES:
        raise ValueError(f"schedule 需為 1 到 {MAX_PHASES} 段的清單")
    phases, total = [], 0
    for i, s in enumerate(sched):
        if not isinstance(s, dict):
            raise ValueError(f"schedule[{i}] 格式錯誤")
        months = _num(s.get("months"), f"schedule[{i}].months", 1, MAX_MONTHS_TOTAL, True)
        gross = _num(s.get("grossMonthly"), f"schedule[{i}].grossMonthly", 0, 2_000_000, True)
        total += months
        phases.append({"phase_id": f"p{i + 1}", "months": months, "gross_care_monthly": gross, "label": f"第 {i + 1} 段（瀏覽器照護時間軸）"})
    if total > MAX_MONTHS_TOTAL:
        raise ValueError(f"照護總月數超過 {MAX_MONTHS_TOTAL} 個月（25 年）")
    cms = req.get("cms")
    if cms is not None:
        cms = _num(cms, "cms", 2, 8, True)
    case = {"case_id": CASE_ID, "members": [{"id": MEMBER_ID, "role": "client", "label": "瀏覽器輸入客戶"}],
            "existing_policies": [], "public_benefit_records": [],
            "simulation_overlays": [{"id": sid, "member": MEMBER_ID, "label": f"情境 {sid}（瀏覽器照護時間軸）", "not_in_handout": True, "care_phases": phases}]}
    cf = cp.build_care_funding(case, client_id=CASE_ID, member_id=MEMBER_ID, scenario_id=sid, care_cost_growth=growth,
                               care_growth_stress_rate=min(0.2, growth + 0.01))
    rows, nb = cf["monthly"], cf["nominal"]["base_twd"]
    return {
        "engine": BRIDGE_VERSION, "pipeline_version": cf["pipeline_version"], "result_id": cf["result_id"], "value_basis": cf["value_basis"],
        "scenario_id": sid, "months_total": cf["months_total"],
        "gross_total_today_twd": sum(r["gross_care_twd"] for r in rows), "net_need_total_today_twd": sum(r["net_cash_need_twd"] for r in rows),
        "funding_gap_today_twd": cf["funding_gap_twd"], "first_12m_peak_today_twd": cf["first_12m_peak_twd"],
        "nominal": {"growth": cf["nominal"]["base_rate"], "total_twd": sum(nb), "applies_to": "毛照護費", "formula": cf["nominal"]["formula"],
                    "note": "名目＝今日幣值加照護費成長（逐月）；瀏覽器現金流是逐年套用，兩者計算時點不同，只作對照，不回填、不相加"},
        "phases": [{"phase_id": p["phase_id"], "months": p["months"], "gross_monthly_twd": p["gross_care_monthly"]} for p in phases],
        "public_benefit_status": {"code": "none_provided", "message": "沒有已核定的政府長照給付資料：本次未扣任何政府給付（不代表沒有資格）"},
        "insurance_status": {"code": "none_provided", "message": "沒有條款層級的保單資料：Python 端未扣任何理賠；保險給付只由瀏覽器端依狀態處理（已確認適用／已核准才抵扣）"},
        "deductions_applied": cf["deductions_applied"], "limitations": cf["limitations"], "missing_data": cf["missing_data"][:12],
        "warnings": cf["warnings"][:10], "human_review_required": cf["human_review_required"][:6],
        "ltc_reference": ltc_reference(cms),
        "scope_note": "此結果依請求中的照護時間軸計算，不是已登錄案例（例如張氏夫婦）的結果",
    }
