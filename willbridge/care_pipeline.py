"""共同照護資金計算層（詳細模式，第一批）。

詳細模式唯一的照護資金結果是 CareFundingResult，由本模組依序串接既有模組產生：
    care_costs.estimate_monthly      各照護階段的毛費用（不在此扣任何給付）
    care_scenarios.get_scenario      照護情境知識與來源（只附說明；詳細模式不呼叫 care_budget，避免重複扣除）
    ltc_benefits.*                   長照服務抵減／住宿式補助，經 service_offset_entry／cash_subsidy_entry 轉成
                                     insurance_analysis 的 public_benefits，只扣一次
    insurance_analysis               保險理賠時點、三種情境與逐月淨現金需求（baseline 只計已核准、已確認者）
下游：
    product_sets.assess_needs / plan_product_sets(care_funding=...)   直接使用本結果，不再呼叫 STEP 3
    planning                        經 product_sets 重用 Mulberry32、simulate_trust、DEFAULT_ASSUMPTIONS；
                                     planning.plan 維持為快速模式（林董、陳董），不接受本結果
規則：
- 政府給付只能經 public_benefits 傳入；照護階段不得帶 confirmed_public_offset_monthly、care_cost_basis=net_of_public
  或 care_costs 的 confirmed_service_offset。
- 一次性支出放在逐月序列中，funding_gap_twd 已包含，不得另加進信託本金。
- 照護費成長率只套用在毛照護費，不套用在固定名目的保險與公共給付。
- 生活費沿用 product_sets：由退休與確定支出計算，照護階段的 living_monthly 不併入（避免重複）。
- 金額：輸入在模組邊界以 ROUND_HALF_UP 轉成整數元，一次；名目序列沿用 product_sets.care_path 的 round()，
  以確保兩者逐月相同。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import care_costs, care_scenarios, client_profile
from . import insurance_analysis as ins
from . import product_sets as ps
from .planning import DEFAULT_ASSUMPTIONS, care_fund_requirement

PIPELINE_VERSION = "care_pipeline/0.1 (2026-12-03)"
RESULT_TYPE = "CareFundingResult"
DEFAULT_CARE_COST_GROWTH = 0.02   # 張姓案例基準（模型假設）
DEFAULT_CARE_GROWTH_STRESS = 0.03  # 壓力測試（模型假設）
GROWTH_NOTE = "照護費年成長率為可調整的模型假設（張姓案例基準 2%、壓力測試 3%），不是官方統計。"
ROUNDING_RULE = ("金額單位為新臺幣元。非整數輸入在模組邊界以 ROUND_HALF_UP 四捨五入至整數元，每個數值只轉換一次；"
                 "名目序列沿用 product_sets 的 round()（.5 時取偶數），與 product_sets 逐月一致。")
CLIENT_ROLES = ("client", "client_spouse")
FORBIDDEN_PHASE_KEYS = ("confirmed_service_offset", "confirmed_monthly_insurance")
NOMINAL_FORMULA = "名目_m = 淨需求_m + 毛照護費_m × ((1 + g)^(m/12) − 1)，m 自 0 起算；保險與公共給付維持名目金額"


# ---------------------------------------------------------------- conversions
def to_twd(value, name: str = "amount") -> int:
    """Non-negative amount to integer TWD, ROUND_HALF_UP. Rejects bool, NaN, infinity and negatives."""
    if isinstance(value, bool):
        raise ValueError(f"{name}: 布林值不是金額")
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{name}: 無法轉成金額") from None
    if not d.is_finite() or d < 0:
        raise ValueError(f"{name}: 金額必須是有限的非負數")
    return int(d.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _rate(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 0.2:
        raise ValueError(f"{name} 必須是 0 到 0.2 之間的年成長率")
    return float(v)


def service_offset_entry(est: dict, *, benefit_id: str, approval_status: str,
                         start_month: int = 1, end_month: int | None = None) -> dict:
    """ltc_benefits.estimate_service result -> insurance_analysis public_benefits service_offset entry.
    approval_status must be stated explicitly; the LTC module status is carried as module_status so that
    insurance_analysis keeps unconfirmed estimates out of baseline."""
    if not isinstance(est, dict) or "estimated_offset_twd" not in est or "period" not in est:
        raise ValueError("est 必須是 ltc_benefits.estimate_service 的回傳結果")
    if est["period"] != "month":
        raise ValueError(f"長照類別 {est.get('category')} 的額度期間為 {est['period']}，不是每月服務抵減；"
                         "喘息與輔具請另以實際支出月份處理")
    if approval_status not in ("approved", "pending"):
        raise ValueError("approval_status 必須明確為 approved 或 pending")
    e = {"benefit_id": benefit_id, "kind": "service_offset", "source": "ltc_benefits.estimate_service",
         "approval_status": approval_status, "module_status": est.get("status"),
         "monthly_amount_twd": to_twd(est["estimated_offset_twd"], "estimated_offset_twd"),
         "start_month": start_month, "category": est.get("category")}
    if end_month is not None:
        e["end_month"] = end_month
    return e


def cash_subsidy_entry(receipts: list, *, benefit_id: str, approval_status: str) -> dict:
    """[{'result': ltc_benefits.residential_month(...), 'receipt_month': int}] -> cash_subsidy entry.
    The receipt month is the actual payment month (half-year review), never the service month."""
    if not isinstance(receipts, list) or not receipts:
        raise ValueError("receipts 必須是非空清單")
    if approval_status not in ("approved", "pending"):
        raise ValueError("approval_status 必須明確為 approved 或 pending")
    pays, statuses = [], set()
    for i, x in enumerate(receipts):
        r = x.get("result") if isinstance(x, dict) else None
        if not isinstance(r, dict) or "recognized_offset_twd" not in r:
            raise ValueError(f"receipts[{i}].result 必須是 ltc_benefits.residential_month 的回傳結果")
        mo = x.get("receipt_month")
        if type(mo) is not int or mo < 1:
            raise ValueError(f"receipts[{i}].receipt_month 必須是實際撥付月份（正整數）")
        pays.append({"month": mo, "amount_twd": to_twd(r["recognized_offset_twd"], "recognized_offset_twd")})
        statuses.add(r.get("status"))
    ms = "estimate_from_confirmed_inputs" if statuses == {"estimate_from_confirmed_inputs"} else "pending_confirmation"
    return {"benefit_id": benefit_id, "kind": "cash_subsidy", "source": "ltc_benefits.residential_month",
            "approval_status": approval_status, "module_status": ms, "payments": pays}


SERVICE_REQUIRED = ("category", "gross", "cms", "identity", "approved", "approved_remaining", "eligible_tariff",
                    "community", "category_conditions_confirmed")
SERVICE_CATEGORY_REQUIRED = {"care": ("restricted_care",), "transport": ("region",), "assistive": ("assistive_group",),
                             "respite": ()}
SERVICE_ALLOWED = set(SERVICE_REQUIRED) | {"restricted_care", "region", "assistive_group"}
RESIDENTIAL_REQUIRED = ("year", "month", "days", "gross", "approved_monthly", "standard_conditions_confirmed", "receipt_month")


def public_benefits_from_records(records: list, member_id: str, clients: list, member_ids: set):
    """Case public_benefit_records (approval data) -> public_benefits entries via ltc_benefits.

    record types
      ltc_service      {record_id, member, type, approval_status, approval_document, start_month, end_month,
                        inputs: {category, gross, cms, identity, approved, approved_remaining, eligible_tariff,
                                 community, category_conditions_confirmed, + restricted_care | region | assistive_group}}
      ltc_residential  {record_id, member, type, approval_status, approval_document,
                        receipts: [{year, month, days, gross, approved_monthly, standard_conditions_confirmed, receipt_month}]}
    Every input must be present (no module defaults are assumed); other members' records are excluded."""
    from . import ltc_benefits
    out, excluded, ids = [], [], set()
    for i, rec in enumerate(records):
        w = f"public_benefit_records[{i}]"
        if not isinstance(rec, dict):
            raise ValueError(f"{w} 必須是物件")
        rid = rec.get("record_id")
        if not isinstance(rid, str) or not rid or rid in ids:
            raise ValueError(f"{w}.record_id 必須是唯一字串")
        ids.add(rid)
        owner = rec.get("member")
        if owner is None:
            if len(clients) > 1:
                raise ValueError(f"{w} 未標示 member；家戶有多位客戶時無法判斷歸屬，不可混用")
            owner = clients[0]
        if owner not in member_ids:
            raise ValueError(f"{w}.member {owner} 不在家戶成員中")
        if owner != member_id:
            excluded.append(rid)
            continue
        t = rec.get("type")
        if t == "ltc_service":
            inp = rec.get("inputs")
            if not isinstance(inp, dict):
                raise ValueError(f"{w}.inputs 必須是物件（長照核定資料）")
            need = list(SERVICE_REQUIRED) + list(SERVICE_CATEGORY_REQUIRED.get(inp.get("category"), ()))
            missing = [k for k in need if k not in inp]
            if missing:
                raise ValueError(f"{w}.inputs 缺少 {missing}；核定資料不完整時不自動補值")
            extra = [k for k in inp if k not in SERVICE_ALLOWED]
            if extra:
                raise ValueError(f"{w}.inputs 含不支援欄位 {extra}")
            kw = {k: v for k, v in inp.items() if k not in ("category", "gross")}
            est = ltc_benefits.estimate_service(inp["category"], inp["gross"], **kw)
            e = service_offset_entry(est, benefit_id=rid, approval_status=rec.get("approval_status"),
                                     start_month=rec.get("start_month", 1), end_month=rec.get("end_month"))
        elif t == "ltc_residential":
            receipts = []
            for j, x in enumerate(rec.get("receipts") or []):
                if not isinstance(x, dict):
                    raise ValueError(f"{w}.receipts[{j}] 必須是物件")
                missing = [k for k in RESIDENTIAL_REQUIRED if k not in x]
                if missing:
                    raise ValueError(f"{w}.receipts[{j}] 缺少 {missing}；核定資料不完整時不自動補值")
                res = ltc_benefits.residential_month(x["year"], x["month"], x["days"], x["gross"],
                                                     approved_monthly=x["approved_monthly"],
                                                     standard_conditions_confirmed=x["standard_conditions_confirmed"])
                receipts.append({"result": res, "receipt_month": x["receipt_month"]})
            e = cash_subsidy_entry(receipts, benefit_id=rid, approval_status=rec.get("approval_status"))
        else:
            raise ValueError(f"{w}.type 必須是 ltc_service 或 ltc_residential")
        e["record_id"] = rid
        e["approval_document"] = rec.get("approval_document")
        e["input_source"] = "case.public_benefit_records"
        out.append(e)
    return out, excluded


def nominal_care_series(rows: list, rate: float) -> list:
    """Same formula as product_sets.assess_needs.care_path: growth on gross care only."""
    return [round(r["net_cash_need_twd"] + r["gross_care_twd"] * ((1 + rate) ** (m / 12) - 1))
            for m, r in enumerate(rows)]


# ---------------------------------------------------------------- main
def _members(case):
    ms = case.get("members") or []
    return {m.get("id"): m for m in ms}


def _build_phases(ov, notes):
    phases, info = [], []
    for i, raw in enumerate(copy.deepcopy(ov.get("care_phases") or [])):
        w = f"care_phases[{i}]"
        for k in FORBIDDEN_PHASE_KEYS:
            if k in raw:
                raise ValueError(f"{w}.{k}：詳細模式不在照護階段扣給付，政府給付只能經 public_benefits、保險只能經保單傳入")
        if raw.get("care_cost_basis", "gross") != "gross":
            raise ValueError(f"{w}：詳細模式只接受毛照護費（care_cost_basis=gross）")
        if raw.get("confirmed_public_offset_monthly"):
            raise ValueError(f"{w}.confirmed_public_offset_monthly：詳細模式不接受此欄位，政府給付只能經 public_benefits 傳入一次")
        raw.pop("confirmed_public_offset_monthly", None)
        items = raw.pop("care_cost_items", None)
        label = raw.pop("label", None)
        scen_id = raw.pop("care_scenario_id", None)
        pinfo = {"phase_id": raw.get("phase_id"), "months": raw.get("months"), "label": label,
                 "cost_items": [], "warnings": []}
        if items is not None:
            if "gross_care_monthly" in raw:
                raise ValueError(f"{w}：care_cost_items 與 gross_care_monthly 只能擇一")
            est = care_costs.estimate_monthly(items)  # confirmed_service_offset 固定為 0
            raw["gross_care_monthly"] = to_twd(est["gross_care_monthly"], f"{w}.gross_care_monthly")
            pinfo["cost_basis"] = "care_costs.estimate_monthly"
            pinfo["cost_items"] = [{"id": d["id"], "quantity": d["quantity"], "subtotal_twd": d["subtotal_twd"],
                                    "source": d["source"]} for d in est["items"]]
            pinfo["warnings"] = est["warnings"]
        elif "gross_care_monthly" in raw:
            raw["gross_care_monthly"] = to_twd(raw["gross_care_monthly"], f"{w}.gross_care_monthly")
            pinfo["cost_basis"] = "input_gross_care_monthly"
        else:
            raise ValueError(f"{w}：需要 care_cost_items 或 gross_care_monthly（確認無照護費時才填 0）")
        if scen_id is not None:
            sc = care_scenarios.get_scenario(scen_id)
            pinfo["care_scenario"] = {"id": scen_id, "label": sc["label"], "services_to_explore": sc["services_to_explore"],
                                      "sources": sc["source_details"]}
        living = raw.get("living_monthly", 0)
        if living:
            pinfo["living_monthly_excluded_twd"] = to_twd(living, f"{w}.living_monthly")
            notes.append(f"照護階段 {raw.get('phase_id')} 的生活費不併入照護需求（由退休與確定支出計算，避免重複）。")
        raw["living_monthly"] = 0
        pinfo["gross_care_monthly_twd"] = raw["gross_care_monthly"]
        phases.append(raw)
        info.append(pinfo)
    if not phases:
        raise ValueError("照護情境沒有任何階段")
    return phases, info


def _select_policies(case, member_id, clients):
    used, excluded = [], []
    ids = set(_members(case))
    for p in case.get("existing_policies") or []:
        owner = p.get("insured_member")
        if owner is None:
            if len(clients) > 1:
                raise ValueError(f"保單 {p.get('policy_id')} 未標示 insured_member；家戶有多位客戶時無法判斷歸屬，不可混用")
            owner = clients[0]
        if owner not in ids:
            raise ValueError(f"保單 {p.get('policy_id')} 的 insured_member {owner} 不在家戶成員中")
        if owner == member_id:
            used.append(copy.deepcopy(p))
        else:
            excluded.append(p.get("policy_id"))
    return used, excluded


def build_care_funding(case: dict, *, client_id: str, member_id: str, scenario_id: str,
                       public_benefits: list | None = None, one_off_costs: list | None = None,
                       as_of: str | None = None, surplus_policy: str = "not_carried",
                       care_cost_growth: float = DEFAULT_CARE_COST_GROWTH,
                       care_growth_stress_rate: float = DEFAULT_CARE_GROWTH_STRESS) -> dict:
    """Detailed-mode CareFundingResult for one member of one household case and one care scenario."""
    if not isinstance(case, dict) or case.get("case_id") != client_id:
        raise ValueError(f"client_id {client_id} 與案例 case_id {case.get('case_id') if isinstance(case, dict) else None} 不一致")
    members = _members(case)
    clients = [k for k, m in members.items() if m.get("role") in CLIENT_ROLES]
    if member_id not in clients:
        raise ValueError(f"member_id {member_id} 不是此案例的客戶成員（{clients}）")
    ov = next((o for o in case.get("simulation_overlays") or [] if o.get("id") == scenario_id), None)
    if ov is None:
        raise ValueError(f"找不到照護情境 {scenario_id}")
    if ov.get("member") != member_id:
        raise ValueError(f"照護情境 {scenario_id} 屬於 {ov.get('member')}，不是 {member_id}，不可混用")
    g = _rate(care_cost_growth, "care_cost_growth")
    gs = _rate(care_growth_stress_rate, "care_growth_stress_rate")
    ins._enum(surplus_policy, ins.SURPLUS_POLICIES, "surplus_policy")

    notes = []
    phases, phase_info = _build_phases(ov, notes)
    in3, beyond, left = [], [], ins.MAX_MONTHS
    for p in phases:
        k = min(p["months"], left)
        if k:
            in3.append({**p, "months": k})
        beyond += [p] * (p["months"] - k)
        left -= k
    step3_months = sum(p["months"] for p in in3)

    one_offs = []
    for i, x in enumerate(one_off_costs or []):
        if not isinstance(x, dict):
            raise ValueError(f"one_off_costs[{i}] 必須是物件")
        mo = x.get("month")
        if type(mo) is not int or not 1 <= mo <= step3_months:
            raise ValueError(f"one_off_costs[{i}].month 必須在第 1 到 {step3_months} 個月之間")
        one_offs.append({"month": mo, "amount_twd": to_twd(x.get("amount_twd"), f"one_off_costs[{i}].amount_twd"),
                         "label": x.get("label")})

    policies, excluded = _select_policies(case, member_id, clients)
    records = case.get("public_benefit_records") or []
    records_excluded = []
    benefit_source = "argument" if public_benefits is not None else "none"
    if records:
        if public_benefits is not None:
            raise ValueError("政府給付只能有一個來源：案例的 public_benefit_records 或 public_benefits 參數，不可同時使用")
        public_benefits, records_excluded = public_benefits_from_records(records, member_id, clients, set(members))
        benefit_source = "case.public_benefit_records"
    as_of = as_of or case.get("as_of")
    gap = ins.analyze_coverage_gap(policies, in3, one_off_costs_twd=one_offs or 0,
                                   public_benefits=copy.deepcopy(public_benefits) if public_benefits is not None else None,
                                   as_of=as_of, surplus_policy=surplus_policy)
    base = gap["baseline"]

    monthly = []
    for r in base["monthly_cashflow"]:
        used = (r["net_need_before_insurance_twd"] + r["one_off_expense_twd"] - r["lump_and_annual_insurance_twd"]
                - r["public_cash_subsidy_twd"] - r["net_cash_need_twd"])
        monthly.append({"month": r["month"], "phase_id": r["phase_id"], "gross_care_twd": r["gross_care_twd"],
                        "public_service_offset_twd": r["public_service_offset_twd"],
                        "public_cash_subsidy_twd": r["public_cash_subsidy_twd"],
                        "recurring_insurance_twd": r["recurring_insurance_twd"],
                        "recurring_insurance_used_twd": used,
                        "lump_and_annual_insurance_twd": r["lump_and_annual_insurance_twd"],
                        "one_off_expense_twd": r["one_off_expense_twd"],
                        "net_cash_need_twd": r["net_cash_need_twd"], "beyond_step3": False})
    for p in beyond:
        gross = p["gross_care_monthly"]
        monthly.append({"month": len(monthly) + 1, "phase_id": p["phase_id"], "gross_care_twd": gross,
                        "public_service_offset_twd": 0, "public_cash_subsidy_twd": 0, "recurring_insurance_twd": 0,
                        "recurring_insurance_used_twd": 0, "lump_and_annual_insurance_twd": 0, "one_off_expense_twd": 0,
                        "net_cash_need_twd": gross, "beyond_step3": True})
    if beyond:
        notes.append(f"照護情境共 {len(monthly)} 個月，超過 STEP 3 的 {ins.MAX_MONTHS} 個月；第 {ins.MAX_MONTHS + 1} 個月起"
                     "以毛照護費計，不計保險與公共給付（保守，待確認）。")
    beyond_sum = sum(p["gross_care_monthly"] for p in beyond)
    limitations = _limitations(monthly, step3_months, beyond, public_benefits or [], policies)
    for lim in limitations:
        notes.append(lim["message"])
    series = [r["net_cash_need_twd"] for r in monthly]
    gap_twd = base["funding_gap_twd"] + beyond_sum
    if gap_twd < 0:
        raise ValueError("資金缺口不可為負數（內部錯誤）")
    cum = peak12 = 0
    for x in series[:12]:
        cum += x
        peak12 = max(peak12, cum)

    fe = gap["for_existing_engine"]
    blended = (DEFAULT_ASSUMPTIONS["fund_return"] + DEFAULT_ASSUMPTIONS["cash_return"]) / 2
    approx = {"label": "近似估算：固定月額自第 1 個月起支出（非詳細模式結果，不可與 funding_gap_twd 混用）",
              "constant_monthly_twd": fe["care_monthly"], "care_years": fe["care_years"],
              "one_off_reserve_twd": fe["one_off_reserve_twd"],
              "pv_constant_monthly_twd": care_fund_requirement(fe["care_monthly"], min(fe["care_years"], 25), g, blended),
              "pv_assumptions": {"growth": g, "discount_rate": blended, "source": "planning.care_fund_requirement"},
              "note": "固定月額取各階段 baseline 最高缺口月額，一次性費用另列；planning.care_fund_requirement 會讓整個月額成長，"
                      "包含固定名目給付，因此只作對照。詳細模式以逐月序列與 funding_gap_twd 為準。"}

    scen_meta = {k: v for k, v in ov.items() if k != "care_phases"}
    notes.append("照護情境為模擬假設，非講義原始資料。" if ov.get("not_in_handout") else "照護情境由使用者提供。")
    inputs = {"client_id": client_id, "member_id": member_id, "scenario_id": scenario_id, "phases": phases,
              "public_benefits": public_benefits or [], "one_off_costs": one_offs,
              "policy_ids": [p.get("policy_id") for p in policies], "as_of": as_of, "surplus_policy": surplus_policy,
              "care_cost_growth": g, "care_growth_stress_rate": gs, "pipeline_version": PIPELINE_VERSION,
              "insurance_module": gap["module_version"]}
    fp = hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16]
    item_sources = {}
    for pi in phase_info:
        for it in pi["cost_items"]:
            item_sources[it["id"]] = it["source"]

    out = {
        "result_type": RESULT_TYPE, "pipeline_version": PIPELINE_VERSION, "result_id": f"cf-{fp}",
        "input_fingerprint": fp, "client_id": client_id, "member_id": member_id, "scenario_id": scenario_id,
        "mode": "detailed", "currency": "TWD", "unit": "TWD_integer", "value_basis": "today_value",
        "rounding_rule": ROUNDING_RULE, "as_of": as_of, "surplus_policy": surplus_policy,
        "scenario": scen_meta,
        "assumptions": {"care_cost_growth": g, "care_growth_stress_rate": gs, "basis": "model_assumption",
                        "applies_to": "gross_care_only", "note": GROWTH_NOTE},
        "phases": phase_info,
        "public_benefits": gap["public_benefits"],
        "public_benefit_source": benefit_source,
        "public_benefit_records_excluded_other_member": records_excluded,
        "policies_used": [p.get("policy_id") for p in policies],
        "policies_excluded_other_member": excluded,
        "insurance_cases": {c: {k: gap[c][k] for k in ("funding_gap_twd", "total_need_twd", "recurring_insurance_twd",
                                                         "lump_sum_insurance_twd", "public_cash_subsidy_twd",
                                                         "one_off_costs_twd", "benefits_counted",
                                                         "benefits_dropped_by_policy_rules")}
                            for c in ins.CASES},
        "insurance_cases_note": f"insurance_cases 僅涵蓋 STEP 3 期間（前 {step3_months} 個月）；funding_gap_twd 另含之後月份。",
        "policies_analysis": gap["policies"],
        "limitations": limitations,
        "monthly": monthly,
        "monthly_net_cash_need_twd": series,
        "nominal": {"base_twd": nominal_care_series(monthly, g), "stress_twd": nominal_care_series(monthly, gs),
                    "base_rate": g, "stress_rate": gs, "formula": NOMINAL_FORMULA},
        "one_off": {"items": one_offs, "total_twd": sum(x["amount_twd"] for x in one_offs),
                    "included_in_monthly_series": True,
                    "note": "一次性支出已含於逐月序列與 funding_gap_twd，不得另加入信託本金。"},
        "funding_gap_twd": gap_twd,
        "funding_gap_expected_claims_twd": gap["expected_claims"]["funding_gap_twd"] + beyond_sum,
        "funding_gap_with_potential_twd": gap["with_potential"]["funding_gap_twd"] + beyond_sum,
        "funding_gap_note": "今日幣值、不含利息的累積淨需求最高點（baseline）；超過 STEP 3 期間的月份以毛照護費累加（保守）。",
        "months_total": len(monthly), "months_beyond_step3": len(beyond), "beyond_step3_gross_twd": beyond_sum,
        "first_12m_peak_twd": peak12, "first_12m_sum_twd": sum(series[:12]),
        "months_with_net_inflow": [r["month"] for r in monthly if r["net_cash_need_twd"] < 0],
        "deductions_applied": {"public_service_offset": True, "public_cash_subsidy": True, "insurance": True,
                               "insurance_case": "baseline", "one_off_in_series": True, "living_cost_included": False,
                               "consumers_must_not_deduct_again": True},
        "approximation": approx,
        "uncertainty": {**gap["uncertainty"], "months_beyond_step3": len(beyond)},
        "missing_data": gap["missing_data"],
        "human_review_required": gap["human_review_required"] + ["政府給付與保險理賠以核定文件為準，照護資金需求由理專人工審核"],
        "warnings": gap["warnings"] + notes + [GROWTH_NOTE],
        "sources": {"care_costs_items": item_sources, "insurance_rules": gap["sources"]},
        "module_versions": {"care_pipeline": PIPELINE_VERSION, "insurance_analysis": gap["module_version"],
                            "product_sets": ps.MODULE_VERSION},
    }
    json.dumps(out)  # guarantee JSON-serializable
    return out


def _limitations(monthly, step3_months, beyond, public_benefits, policies):
    """Explicit limits instead of silently dropping or extending benefits outside the analysed horizon."""
    out = []
    total = len(monthly)
    late_cash = [{"benefit_id": pb.get("benefit_id"), "month": x.get("month"), "amount_twd": x.get("amount_twd")}
                 for pb in public_benefits if pb.get("kind") == "cash_subsidy"
                 for x in (pb.get("payments") or []) if isinstance(x, dict) and isinstance(x.get("month"), int)
                 and x["month"] > step3_months]
    if beyond:
        last = monthly[step3_months - 1]
        active = []
        if last["recurring_insurance_twd"]:
            active.append("保險定期給付")
        if last["public_service_offset_twd"]:
            active.append("公共長照服務抵減")
        extending = [pb.get("benefit_id") for pb in public_benefits if pb.get("kind") == "service_offset"
                     and (pb.get("end_month") is None or pb["end_month"] > step3_months)]
        out.append({"code": "beyond_step3_horizon", "from_month": step3_months + 1, "months": len(beyond),
                    "treatment": "以毛照護費計，不延長也不計入任何保險或公共給付",
                    "benefits_active_at_boundary": active, "public_benefits_extending_beyond": extending,
                    "policies_not_analysed_beyond": [p.get("policy_id") for p in policies],
                    "message": f"第 {step3_months + 1} 個月起（共 {len(beyond)} 個月）超出 STEP 3 已驗證期間：以毛照護費計，"
                               f"不延長任何給付。邊界月份仍有效的給付：{active or '無'}；可能延續的公共給付：{extending or '無'}；"
                               "需求可能高估，給付是否延續須人工以保單條款與核定期間確認。"})
    if late_cash:
        out.append({"code": "cash_subsidy_after_step3", "payments": late_cash,
                    "treatment": "未計入（超出 STEP 3 期間或情境結束）",
                    "message": f"有 {len(late_cash)} 筆公共現金補助的撥付月份超過第 {step3_months} 個月，未計入資金缺口（待確認）。"})
    if total > step3_months and not beyond:
        raise ValueError("內部錯誤：月份數不一致")
    return out


def build_care_funding_for_client(client_id: str, **kw) -> dict:
    """Load the client by explicit id; only detailed-mode household cases have care phases."""
    p = client_profile.load_client_profile(client_id)
    if p["mode"] != "detailed":
        raise ValueError(f"{p['client_id']} 為快速模式客戶，沒有照護階段與保單條款資料；不自動產生，請使用快速規劃")
    return build_care_funding(p["data"], client_id=p["client_id"], **kw)


def validate_for_case(cf: dict, case: dict) -> None:
    """Raise unless cf is a CareFundingResult for this exact case and one of its client members."""
    if not isinstance(cf, dict) or cf.get("result_type") != RESULT_TYPE or not cf.get("pipeline_version"):
        raise ValueError("care_funding 必須是 care_pipeline 產生的 CareFundingResult")
    if not isinstance(case, dict) or cf.get("client_id") != case.get("case_id"):
        raise ValueError(f"CareFundingResult 屬於 {cf.get('client_id')}，與案例 "
                         f"{case.get('case_id') if isinstance(case, dict) else None} 不一致，不可混用")
    m = _members(case).get(cf.get("member_id"))
    if not m or m.get("role") not in CLIENT_ROLES:
        raise ValueError(f"CareFundingResult 的 member_id {cf.get('member_id')} 不是此案例的客戶成員")


def plan_with_care_funding(case: dict, cf: dict, *, directions=ps.DIRECTIONS, params: dict | None = None) -> dict:
    """product_sets planning that consumes the CareFundingResult instead of running STEP 3 again."""
    validate_for_case(cf, case)
    return ps.plan_product_sets(case, scenario_id=cf["scenario_id"], directions=tuple(directions),
                                params=params, care_funding=cf)


def cite(cf: dict, path: str) -> dict:
    """Trace one numeric field to client, member, scenario, unit, value basis and versions."""
    if not isinstance(cf, dict) or cf.get("result_type") != RESULT_TYPE:
        raise ValueError("只能引用 CareFundingResult")
    if not isinstance(path, str) or not path:
        raise ValueError("path 必須是欄位路徑，例如 funding_gap_twd")
    cur = cf
    for part in path.split("."):
        if isinstance(cur, list):
            if not part.isdigit() or int(part) >= len(cur):
                raise ValueError(f"欄位 {path} 不存在")
            cur = cur[int(part)]
        elif isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise ValueError(f"欄位 {path} 不存在")
    if isinstance(cur, bool) or not isinstance(cur, (int, float)):
        raise ValueError(f"欄位 {path} 不是數值")
    top = path.split(".")[0]
    basis = {"nominal": "nominal_with_care_cost_growth", "approximation": "approximation_not_detailed"}.get(top, cf["value_basis"])
    return {"value": cur, "field": path, "unit": "TWD" if "_twd" in path else "number", "value_basis": basis,
            "client_id": cf["client_id"], "member_id": cf["member_id"], "scenario_id": cf["scenario_id"],
            "result_id": cf["result_id"], "pipeline_version": cf["pipeline_version"],
            "assumptions": cf["assumptions"] if top == "nominal" else None}
