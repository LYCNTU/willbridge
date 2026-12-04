"""STEP 4 (v1.2): Financial Product Set generation, constraint checking, comparison and replanning.

A Financial Product Set has four layers that must not be double counted:
    asset_allocation    underlying holdings after the plan (the only place money is counted)
    insurance_coverage  existing policies (STEP 3 status) and new-policy proposals
    trust_structure     legal wrappers that point at holdings (never extra wealth)
    estate_planning     estate-tax estimates and the liquidity sources earmarked for them

Five candidate directions (A baseline / B liquidity / C care / D preservation / E legacy) are
generated from the client's members, goals, ownership and preferences, checked against hard and
soft constraints, re-planned when a fixable hard constraint fails, and compared on objectives.
Set A (no new products) is judged like every other set: it can be the only feasible set.

Cash flow (v1.1): one month-by-month series over the whole planning horizon (Zhang: age 60 to
90 = 360 months) built from separate components
    committed   pre-retirement expenses not covered by non-asset income (certain)
    retirement  retirement-goal spending net of continuing income, from the retirement month
    education   each education goal, while it lasts
    care        STEP 3 baseline monthly net cash need (insurance and public benefits already
                netted there; living cost set to 0 so it is not counted twice with retirement)
    premiums    new policies, only when counted (quoted and underwritten)
    client_costs  confirmed client fee quotes only (v1.2); fees embedded in fund NAV are not deducted
                again; bank revenue (planning fund_fee_rate) is reported separately, never as a client cost
v1.2: holdings enter the cash flow only from their available_month (early redemption only at a stated
cost); care scenarios shorter than the horizon are flagged and, by default, the last phase's gross cost
is carried; care-cost growth applies to gross care cost only, never to fixed nominal benefits.
Asset returns are modelled only in the simulation; asset-derived income (interest, dividends)
is not also counted as income.  Two simulations are reported and labelled separately:
    plan_success_prob          monthly-cash-flow Monte Carlo (this module, same RNG / return /
                               volatility / seed assumptions as planning.simulate_trust)
    fixed_stress_success_prob  planning.simulate_trust with a constant monthly amount
                               (retirement + highest care month, from today): a stress test only

Reuses (does not modify): planning (Mulberry32, simulate_trust, care_fund_requirement,
DEFAULT_ASSUMPTIONS), estate, tax_risk, care_costs, insurance_analysis (STEP 3 v1.2).
All amounts are integer TWD. Rules of thumb from the training handout are soft and adjustable.
"""
from __future__ import annotations

import copy
import json
import math
from datetime import date
from pathlib import Path

from . import care_costs, estate, tax_risk
from . import insurance_analysis as ins
from .models import Asset, Client, Family, Policy, Wishes
from .planning import DEFAULT_ASSUMPTIONS, Mulberry32, care_fund_requirement, simulate_trust

ROOT = Path(__file__).resolve().parent.parent / "data"
RULES = ROOT / "product_set_rules.json"
CATALOG = ROOT / "hn_products.json"
CASES = {"zhang_handout_2026": ROOT / "case_zhang_handout.json"}
MODULE_VERSION = "product_sets/1.2 (2026-12-02)"
DIRECTIONS = ("A", "B", "C", "D", "E")
RISKY_ORDER = ("stock", "equity_etf", "equity_fund", "balanced_fund")  # sold first when de-risking
LOW_RISK_ORDER = ("demand_deposit", "time_deposit", "fx_deposit", "government_bond", "bond", "bond_fund")
FROZEN_STATUSES = ("questioned", "incapacitated")      # legally blocked: never generate new instructions
CAPACITY_STATUSES = ("capable", "questioned", "incapacitated", "unknown")
TRUST_WILLINGNESS = ("yes", "interested", "unknown", "no")
INSURANCE_WILLINGNESS = ("yes", "unknown", "no")
ELIGIBILITY = ("unknown", "preliminary", "underwritten", "declined")
GOAL_TYPES = ("retirement_income", "education", "care_reserve", "asset_protection", "estate_tax_liquidity",
              "compliance_question", "other")
ASSET_DERIVED_INCOME = ("interest", "capital_gains_dividends", "dividends", "coupon")
ACTIVE_TRUST = ("proposal", "pending_client_consent")  # trusts that would be set up if the plan is accepted
COST_KINDS_EMBEDDED = ("fund_expense_ratio", "etf_expense_ratio")  # already inside NAV / net return
COST_KINDS = COST_KINDS_EMBEDDED + ("trust_management_fee", "subscription_fee", "custody_fee", "other_annual_fee")
UNDEFINED_CARE_POLICIES = ("carry_last_phase_gross", "zero_for_comparison")
BUCKETS = (("y1", 0, 1), ("y2_5", 1, 5), ("y6_20", 5, 20), ("y21_plus", 20, 100))  # handout P.16 horizons


# ---------------------------------------------------------------- loading
def load_rules() -> dict:
    return json.loads(RULES.read_text(encoding="utf-8"))


def load_case(case_id_or_path: str) -> dict:
    p = CASES.get(case_id_or_path, Path(case_id_or_path))
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _catalog_names() -> list:
    try:
        return [p["name"] for p in json.loads(CATALOG.read_text(encoding="utf-8"))["products"]]
    except (OSError, ValueError, KeyError):
        return []


def _catalog(keyword: str):
    """Return the first catalogue product whose name contains keyword, else None (never invented)."""
    return next((n for n in _catalog_names() if keyword in n), None)


# ---------------------------------------------------------------- small accessors
def _int(v, name, minimum=0, allow_none=False):
    if v is None and allow_none:
        return None
    if type(v) is not int or v < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return v


def _member(case, mid):
    return next((m for m in case["members"] if m["id"] == mid), None)


def _age(case, mid):
    m = _member(case, mid)
    return m.get("age") if m else None


def _label(case, mid):
    m = _member(case, mid)
    return (m or {}).get("label", mid)


def _clients(case):
    return [m["id"] for m in case["members"] if m.get("role") in ("client", "client_spouse")]


def _goals(case, gtype):
    return [g for g in case.get("goals", []) if g.get("type") == gtype]


def _heirs(case):
    return [m["id"] for m in case["members"] if m.get("role") == "heir" or m.get("heir_by_representation")]


def _capacity(case, mid):
    return ((case.get("capacity") or {}).get(mid) or {}).get("status", "unknown")


def _trust_pref(case):
    return (case.get("preferences") or {}).get("trust_willingness") or "unknown"


def _eligibility(case, mid):
    s = ((case.get("insurance_eligibility") or {}).get(mid) or {}).get("status") or "unknown"
    return "underwritten" if s == "confirmed" else s  # v1.0 alias


# ---------------------------------------------------------------- validation & data issues
def validate_case(case: dict) -> None:
    if not isinstance(case, dict):
        raise ValueError("case must be an object")
    classes = load_rules()["asset_classes"]
    mids = [m.get("id") for m in case.get("members", [])]
    if len(set(mids)) != len(mids) or not all(mids):
        raise ValueError("members[].id must be unique")
    if not _clients(case):
        raise ValueError("at least one member with role client is required")
    ids = set()
    for i, a in enumerate(case.get("assets") or []):
        if a.get("id") in ids or not a.get("id"):
            raise ValueError(f"assets[{i}].id must be unique")
        ids.add(a["id"])
        if a.get("class") not in classes:
            raise ValueError(f"assets[{i}].class unknown: {a.get('class')}")
        if a.get("owner") not in mids:
            raise ValueError(f"assets[{i}].owner must be a member id")
        _int(a.get("amount_twd"), f"assets[{i}].amount_twd")
        _int(a.get("available_month"), f"assets[{i}].available_month", minimum=1, allow_none=True)
        er = a.get("early_redemption")
        if er is not None:
            if er.get("allowed") not in (True, False, "unknown"):
                raise ValueError(f"assets[{i}].early_redemption.allowed must be true, false or unknown")
            cr = er.get("cost_rate")
            if cr is not None and (not isinstance(cr, (int, float)) or isinstance(cr, bool) or not 0 <= cr < 1):
                raise ValueError(f"assets[{i}].early_redemption.cost_rate must be in [0, 1)")
        if a.get("amount_ccy") is not None and a.get("fx_to_twd") is not None:
            if round(a["amount_ccy"] * a["fx_to_twd"]) != a["amount_twd"]:
                raise ValueError(f"assets[{i}]: amount_ccy × fx_to_twd ≠ amount_twd")
    exp_ids = set()
    for key in ("income_annual", "expenses_annual"):
        for i, x in enumerate(case.get(key) or []):
            if key == "expenses_annual":
                exp_ids.add(x.get("id"))
            if "reported_values" in x:
                if not x["reported_values"]:
                    raise ValueError(f"{key}[{i}].reported_values empty")
                for r in x["reported_values"]:
                    _int(r.get("amount_twd"), f"{key}[{i}].reported_values.amount_twd")
            else:
                _int(x.get("amount_twd"), f"{key}[{i}].amount_twd")
    gids = set()
    for i, g in enumerate(case.get("goals") or []):
        if not g.get("id") or g["id"] in gids:
            raise ValueError(f"goals[{i}].id must be unique")
        gids.add(g["id"])
        if g.get("type") not in GOAL_TYPES:
            raise ValueError(f"goals[{i}].type must be one of {list(GOAL_TYPES)}")
        if g["type"] == "retirement_income":
            _int(g.get("annual_twd"), f"goals[{i}].annual_twd")
            _int(g.get("start_age"), f"goals[{i}].start_age")
            _int(g.get("years"), f"goals[{i}].years", minimum=1)
        if g["type"] in ("education", "asset_protection") and g.get("beneficiary") not in mids:
            raise ValueError(f"goals[{i}].beneficiary must be a member id")
        if g["type"] == "education":
            if g.get("annual_twd") is None and g.get("annual_from_expense") not in exp_ids:
                raise ValueError(f"goals[{i}] needs annual_twd or an existing annual_from_expense")
            if _age(case, g["beneficiary"]) is None and g.get("years") is None:
                raise ValueError(f"goals[{i}] needs the beneficiary's age or years")
        if g.get("flexibility", "soft") not in ("hard", "soft"):
            raise ValueError(f"goals[{i}].flexibility must be hard or soft")
    rp = case.get("risk_profile") or {}
    t = rp.get("tolerance")
    if t is not None and (type(t) is not int or not 1 <= t <= 5):
        raise ValueError("risk_profile.tolerance must be 1-5 or null")
    for m, c in (case.get("capacity") or {}).items():
        if c.get("status") not in CAPACITY_STATUSES:
            raise ValueError(f"capacity.{m}.status invalid")
    pref = case.get("preferences") or {}
    if pref.get("trust_willingness") not in TRUST_WILLINGNESS + (None,):
        raise ValueError(f"preferences.trust_willingness must be one of {list(TRUST_WILLINGNESS)}")
    if pref.get("insurance_willingness") not in INSURANCE_WILLINGNESS + (None,):
        raise ValueError(f"preferences.insurance_willingness must be one of {list(INSURANCE_WILLINGNESS)}")
    for m in (case.get("insurance_eligibility") or {}):
        if _eligibility(case, m) not in ELIGIBILITY:
            raise ValueError(f"insurance_eligibility.{m}.status must be one of {list(ELIGIBILITY)}")
    for i, q in enumerate(case.get("insurance_quotes") or []):
        if q.get("insured") not in mids:
            raise ValueError(f"insurance_quotes[{i}].insured must be a member id")
        for k in ("sum_assured_twd", "premium_annual_twd", "premium_years"):
            _int(q.get(k), f"insurance_quotes[{i}].{k}", minimum=1, allow_none=True)
    for i, q in enumerate(case.get("client_cost_quotes") or []):
        if q.get("kind") not in COST_KINDS:
            raise ValueError(f"client_cost_quotes[{i}].kind must be one of {list(COST_KINDS)}")
        if q.get("applies_to") != "trust" and q.get("applies_to") not in classes:
            raise ValueError(f"client_cost_quotes[{i}].applies_to must be 'trust' or an asset class")
        rates = [q.get(k) for k in ("annual_rate", "one_time_rate") if q.get(k) is not None]
        if len(rates) != 1 or not all(isinstance(r, (int, float)) and not isinstance(r, bool) and 0 <= r < 1 for r in rates):
            raise ValueError(f"client_cost_quotes[{i}] needs exactly one of annual_rate / one_time_rate in [0, 1)")
        if q.get("status") not in ("confirmed", "indicative"):
            raise ValueError(f"client_cost_quotes[{i}].status must be confirmed or indicative")


def _expense_value(e: dict) -> int:
    """Conservative planning value: the highest reported value when sources disagree."""
    if "reported_values" in e:
        return max(r["amount_twd"] for r in e["reported_values"])
    return e["amount_twd"]


def detect_data_issues(case: dict) -> list:
    """Agent tool: contradictions, single-source figures and missing inputs needing confirmation."""
    validate_case(case)
    issues = []
    for key in ("income_annual", "expenses_annual"):
        for x in case.get(key) or []:
            vals = {r["amount_twd"] for r in x.get("reported_values", [])}
            if len(vals) > 1:
                issues.append({"code": "conflicting_values", "severity": "requires_confirmation", "field": f"{key}.{x['id']}",
                               "detail": f"{x.get('label', x['id'])}：不同來源數字不一致 " +
                                         "、".join(f"{r['amount_twd']:,}（{r['source']}）" for r in x["reported_values"]),
                               "planning_value_twd": _expense_value(x), "action": "請理專向客戶確認；確認前以較高值保守試算"})
            if x.get("single_source"):
                issues.append({"code": "single_source", "severity": "info", "field": f"{key}.{x['id']}",
                               "detail": f"{x.get('label', x['id'])} 只出現在 {x.get('source')}", "action": "建議核對"})
            if x.get("asset_derived"):
                issues.append({"code": "asset_derived_income", "severity": "info", "field": f"{key}.{x['id']}",
                               "detail": f"{x['id']} 來自既有資產的報酬，不另計為收入（資產報酬已在模擬中計算）",
                               "action": "無"})
    rt = case.get("reported_totals") or {}
    calc = {"assets_twd": sum(a["amount_twd"] for a in case.get("assets", [])),
            "income_twd": sum(x["amount_twd"] for x in case.get("income_annual", [])),
            "expenses_twd": sum(_expense_value(x) for x in case.get("expenses_annual", []))}
    for k, v in calc.items():
        if k in rt and rt[k] != v:
            alt = ""
            if k == "expenses_twd":
                low = sum(min(r["amount_twd"] for r in x["reported_values"]) if "reported_values" in x else x["amount_twd"]
                          for x in case.get("expenses_annual", []))
                alt = f"（若採較低值則為 {low:,}{'，與報表一致' if low == rt[k] else ''}）"
            issues.append({"code": "total_mismatch", "severity": "requires_confirmation", "field": k,
                           "detail": f"明細加總 {v:,} 與報表合計 {rt[k]:,}（{rt.get('source')}）不一致{alt}",
                           "action": "請確認哪一個數字正確"})
    rp = case.get("risk_profile") or {}
    if not rp.get("kyc_verified") or rp.get("tolerance") is None:
        issues.append({"code": "kyc_missing", "severity": "blocks_new_investment_products", "field": "risk_profile",
                       "detail": "未提供已確認的 KYC 風險承受度", "action": "完成 KYC 前只能使用存款類工具"})
    for a in case.get("assets", []):
        if a["class"] in ("time_deposit", "fx_deposit", "bond", "government_bond") and a.get("available_month") is None:
            issues.append({"code": "maturity_unknown", "severity": "requires_verification", "field": f"assets.{a['id']}",
                           "detail": f"{a.get('label', a['id'])} 未提供到期或可贖回月份；12 個月流動性以提前解約／賣出折減估算",
                           "action": "確認到期日、解約條件與匯兌需求"})
        er = a.get("early_redemption") or {}
        if (a.get("available_month") or 1) > 1 and (er.get("allowed") == "unknown"
                                                    or (er.get("allowed") is True and er.get("cost_rate") is None)):
            issues.append({"code": "early_redemption_terms_unknown", "severity": "requires_verification",
                           "field": f"assets.{a['id']}.early_redemption",
                           "detail": f"{a.get('label', a['id'])} 第 {a['available_month']} 個月才可動用；提前解約條件或成本未提供，"
                                     "到期前不計入可動用資金", "action": "確認可否提前解約及其成本（利息損失、違約金）"})
    if not case.get("existing_policies"):
        issues.append({"code": "policy_details_missing", "severity": "requires_confirmation", "field": "existing_policies",
                       "detail": case.get("existing_policies_note", "未提供既有保單明細"),
                       "action": "取得保單條款後以 STEP 3 分析；目前不計任何保險給付"})
    for m in _clients(case):
        e = _eligibility(case, m)
        if e != "underwritten":
            issues.append({"code": "insurability_unknown", "severity": "blocks_counting_new_insurance",
                           "field": f"insurance_eligibility.{m}",
                           "detail": f"{m} 新投保狀態：{e}（未取得正式核保結果）", "action": "新保單只能列為待核保、待報價選項"})
    if (case.get("preferences") or {}).get("insurance_willingness") != "yes":
        issues.append({"code": "insurance_willingness_unconfirmed", "severity": "requires_confirmation", "field": "preferences",
                       "detail": "客戶投保意願未確認", "action": "確認意願後才可把新保單列入方案"})
    tp = _trust_pref(case)
    if tp != "yes":
        issues.append({"code": "trust_willingness", "severity": "requires_confirmation" if tp != "no" else "constraint",
                       "field": "preferences.trust_willingness",
                       "detail": {"no": "客戶明確拒絕信託：不生成新信託，改以專款管理",
                                  "interested": "客戶有意了解信託，尚未同意或簽約",
                                  "unknown": "客戶信託意願未知"}[tp],
                       "action": "信託方案只列為待客戶同意之選項" if tp != "no" else "尊重客戶決定"})
    if (case.get("preferences") or {}).get("keep_home") is None:
        issues.append({"code": "keep_home_unknown", "severity": "info", "field": "preferences.keep_home",
                       "detail": "未確認是否保留自用住宅；本模組不動用自用住宅", "action": "確認客戶意願"})
    if case.get("real_estate_taxable_value") == "unknown":
        issues.append({"code": "taxable_value_unknown", "severity": "requires_verification", "field": "assets.real_estate",
                       "detail": "不動產課稅價值（公告現值／評定現值）未提供，遺產稅以市價保守估算", "action": "會計師核算"})
    for m in _clients(case):
        c = (case.get("capacity") or {}).get(m) or {}
        if c.get("status", "unknown") == "unknown":
            issues.append({"code": "capacity_unknown", "severity": "blocks_new_instructions", "field": f"capacity.{m}",
                           "detail": f"{m} 意思能力狀態未知", "action": "確認前不可執行新交易、新信託或新投保"})
        elif c.get("basis") == "not_stated_assumed":
            issues.append({"code": "capacity_assumed", "severity": "requires_confirmation", "field": f"capacity.{m}",
                           "detail": f"{m} 的健康與意思能力資料未載明，模型假設為清醒", "action": "理專確認"})
    for g in case.get("goals", []):
        if g.get("type") == "compliance_question":
            issues.append({"code": "compliance_question", "severity": "human_review", "field": f"goals.{g['id']}",
                           "detail": g["label"], "action": "交由法遵／稅務人員評估，本模組不提供結論"})
        if g.get("type") == "asset_protection" and g.get("amount_twd") is None:
            issues.append({"code": "goal_amount_missing", "severity": "requires_client_input", "field": f"goals.{g['id']}",
                           "detail": f"{g.get('label', g['id'])} 未提供金額", "action": "請客戶決定金額"})
    return issues


# ---------------------------------------------------------------- needs & monthly cash flow
def _horizon_months(case, care_months):
    ages = [a for a in (_age(case, m) for m in _clients(case)) if a is not None]
    base = min(ages) if ages else None
    ends = [care_months]
    for g in _goals(case, "retirement_income"):
        age = _age(case, g.get("member")) if g.get("member") else base
        if age is not None:
            ends.append((g["start_age"] + g["years"] - age) * 12)
    for g in _goals(case, "education"):
        ends.append(_edu_years(case, g) * 12)
    return max(max(ends), 12)


def _edu_years(case, g):
    if g.get("years") is not None:
        return g["years"]
    return max(g.get("until_age", 22) - _age(case, g["beneficiary"]), 0)


def _edu_annual(case, g):
    if g.get("annual_twd") is not None:
        return g["annual_twd"], False
    e = next(x for x in case["expenses_annual"] if x["id"] == g["annual_from_expense"])
    return _expense_value(e), "reported_values" in e


def _prepare_phases(phases, notes):
    """Fill gross_care_monthly from care_costs.estimate_monthly items; drop living cost (no double count)."""
    out = []
    for p in copy.deepcopy(phases):
        items = p.pop("care_cost_items", None)
        p.pop("label", None)
        if items is not None:
            p["gross_care_monthly"] = int(round(care_costs.estimate_monthly(items)["gross_care_monthly"]))
        if p.get("living_monthly"):
            notes.append(f"照護階段 {p['phase_id']} 的生活費 {p['living_monthly']:,} 不併入（退休生活費已涵蓋，避免重複計算）。")
        p["living_monthly"] = 0
        out.append(p)
    return out


def _apply_care_funding(case, cf, scenario_id, params, P):
    """Validate a care_pipeline.CareFundingResult for this case and take its growth assumptions.
    Lazy import: care_pipeline imports this module."""
    from .care_pipeline import validate_for_case
    validate_for_case(cf, case)
    if scenario_id is not None and scenario_id != cf["scenario_id"]:
        raise ValueError(f"scenario_id {scenario_id} 與 CareFundingResult 的 {cf['scenario_id']} 不一致")
    for k in ("care_cost_growth", "care_growth_stress_rate"):
        v = cf["assumptions"][k]
        if params and k in params and params[k] != v:
            raise ValueError(f"params.{k}={params[k]} 與 CareFundingResult 的 {v} 不一致；詳細模式的照護成長率由 care_pipeline 設定")
        P[k] = v
    return cf["scenario_id"]


def _care_from_funding(cf, notes):
    """Care block and (gross, net) rows taken from a CareFundingResult; STEP 3 is not run again."""
    rows = cf["monthly"]
    sc = cf.get("scenario") or {}
    care = {"scenario_id": cf["scenario_id"], "label": sc.get("label"), "not_in_handout": sc.get("not_in_handout", False),
            "member": cf["member_id"], "capacity_now": sc.get("capacity_now", "capable"), "cost_basis": sc.get("cost_basis"),
            "phases_gross_twd": {p["phase_id"]: p["gross_care_monthly_twd"] for p in cf["phases"]},
            "reserve_twd": cf["funding_gap_twd"], "months_beyond_step3": cf["months_beyond_step3"],
            "reserve_with_potential_twd": cf["funding_gap_with_potential_twd"],
            "first_12m_peak_twd": cf["first_12m_peak_twd"], "first_12m_sum_twd": cf["first_12m_sum_twd"],
            "monthly_engine_input_twd": cf["approximation"]["constant_monthly_twd"],
            "monthly_net_cash_need_twd": [r["net_cash_need_twd"] for r in rows],
            "step3_module": cf["module_versions"]["insurance_analysis"],
            "care_source": "care_pipeline", "care_funding_id": cf["result_id"],
            "note": "照護需求取自 care_pipeline 的 CareFundingResult（政府給付與保險已在其中各扣除一次），本模組不再重新計算或扣除。"
                    "成長率只作用於毛照護費。"}
    if cf["months_beyond_step3"]:
        notes.append(f"照護情境共 {len(rows)} 個月，第 {ins.MAX_MONTHS + 1} 個月起以毛照護費計，不計保險與公共給付（保守，待確認）。")
    notes.append("照護情境為模擬假設，非講義原始資料。" if care["not_in_handout"] else "照護情境由使用者提供。")
    return care, [(r["gross_care_twd"], r["net_cash_need_twd"]) for r in rows]


def assess_needs(case: dict, *, scenario_id: str | None = None, params: dict | None = None,
                 care_funding: dict | None = None) -> dict:
    """Deterministic needs with separate components and one month-by-month series over the horizon.

    care_funding: optional care_pipeline.CareFundingResult. When given, the care series comes only from it
    (STEP 3 is not called again here) and its growth assumptions set care_cost_growth / care_growth_stress_rate.
    When omitted, behaviour is unchanged (v1.2)."""
    rules = load_rules()
    P = {k: v["default"] for k, v in rules["parameters"].items()}
    P.update(params or {})
    if care_funding is not None:
        scenario_id = _apply_care_funding(case, care_funding, scenario_id, params, P)
    A = case.get("assumptions") or {}
    infl = A.get("inflation", DEFAULT_ASSUMPTIONS["care_inflation"])
    g = (1 + infl) ** (1 / 12) - 1
    rate = (DEFAULT_ASSUMPTIONS["fund_return"] + DEFAULT_ASSUMPTIONS["cash_return"]) / 2  # same blend as planning.plan
    notes = []
    clients = _clients(case)
    ages = [a for a in (_age(case, m) for m in clients) if a is not None]
    base_age = min(ages) if ages else None

    # --- care (STEP 3 v1.2 monthly cash flow) first: it can extend the horizon
    care = {"scenario_id": None, "reserve_twd": 0, "first_12m_peak_twd": 0, "monthly_engine_input_twd": 0,
            "monthly_net_cash_need_twd": [], "member": None}
    if care_funding is not None:
        care, care_rows = _care_from_funding(care_funding, notes)
    elif scenario_id:
        ov = next((o for o in case.get("simulation_overlays", []) if o["id"] == scenario_id), None)
        if ov is None:
            raise ValueError(f"unknown scenario {scenario_id}")
        phases = _prepare_phases(ov["care_phases"], notes)
        # STEP 3 v1.2 analyses at most ins.MAX_MONTHS (25 years); later months use gross care cost with no
        # insurance or public benefit (conservative) and are flagged, instead of being dropped
        in3, beyond, left = [], [], ins.MAX_MONTHS
        for p in phases:
            k = min(p["months"], left)
            if k:
                in3.append({**p, "months": k})
            beyond += [p["gross_care_monthly"]] * (p["months"] - k)
            left -= k
        gap = ins.analyze_coverage_gap(case.get("existing_policies") or [], in3)
        base = gap["baseline"]
        series = [r["net_cash_need_twd"] for r in base["monthly_cashflow"]] + beyond
        care_rows = [(r["gross_care_twd"], r["net_cash_need_twd"]) for r in base["monthly_cashflow"]] + \
                    [(g_, g_) for g_ in beyond]
        if beyond:
            notes.append(f"照護情境共 {len(series)} 個月，超過 STEP 3 的 {ins.MAX_MONTHS} 個月分析期間；第 {ins.MAX_MONTHS + 1} "
                         "個月起以 gross 照護費計，不計保險與公共給付（保守，待確認）。")
        cum, peak12 = 0, 0
        for x in series[:12]:
            cum += x
            peak12 = max(peak12, cum)
        care = {"scenario_id": scenario_id, "label": ov["label"], "not_in_handout": ov.get("not_in_handout", False),
                "member": ov.get("member"), "capacity_now": ov.get("capacity_now", "capable"),
                "cost_basis": ov.get("cost_basis"), "phases_gross_twd": {p["phase_id"]: p["gross_care_monthly"] for p in phases},
                "reserve_twd": base["funding_gap_twd"] + sum(beyond),
                "months_beyond_step3": len(beyond),
                "reserve_with_potential_twd": gap["with_potential"]["funding_gap_twd"] + sum(beyond),
                "first_12m_peak_twd": peak12, "first_12m_sum_twd": sum(series[:12]),
                "monthly_engine_input_twd": gap["for_existing_engine"]["care_monthly"],
                "monthly_net_cash_need_twd": series, "step3_module": gap["module_version"],
                "note": "STEP 3 baseline：保險與公共給付已在 STEP 3 扣除，本模組不再重複計入。照護費以今日價格為基礎，"
                        "成長率由 care_cost_growth 參數控制（只作用於照護費，不作用於固定名目保險與公共給付）。"}
        notes.append("照護情境為模擬假設，非講義原始資料。" if ov.get("not_in_handout") else "照護情境由使用者提供。")
    else:
        notes.append("未指定照護模擬情境，照護需求為 0；長照目標無法量化。")
    H = _horizon_months(case, len(care["monthly_net_cash_need_twd"]))
    if P.get("plan_end_age") and base_age is not None:
        H = max((P["plan_end_age"] - base_age) * 12, 12)
    if scenario_id:
        policy = P["undefined_care_policy"]
        if policy not in UNDEFINED_CARE_POLICIES:
            raise ValueError(f"undefined_care_policy must be one of {list(UNDEFINED_CARE_POLICIES)}")
        defined = len(care_rows)
        undefined = max(H - defined, 0)
        fill = care_rows[-1][0] if (care_rows and policy == "carry_last_phase_gross") else 0
        care["coverage"] = {
            "defined_months": defined, "horizon_months": H, "undefined_months": undefined,
            "status": "complete" if not undefined else "incomplete_requires_confirmation",
            "undefined_care_policy": policy, "filled_monthly_gross_twd": fill if undefined else 0,
            "note": ("照護情境涵蓋整個規劃期間。" if not undefined else
                     f"照護情境只定義 {defined} 個月，規劃期間 {H} 個月，其餘 {undefined} 個月未定義（待確認）。" +
                     (f"可行性試算以最後階段照護費 {fill:,} 元／月延續（不扣保險與公共給付，保守假設）。"
                      if policy == "carry_last_phase_gross" else "此設定以 0 計，只供與原情境比較，不代表沒有照護需求。"))}
        if undefined:
            notes.append(care["coverage"]["note"])

        def care_path(rate):
            out = []
            for m in range(H):
                gross, net = care_rows[m] if m < defined else (fill, fill)
                out.append(round(net + gross * ((1 + rate) ** (m / 12) - 1)))
            return out
        care["growth_rate"] = P["care_cost_growth"]
        care_series = care_path(P["care_cost_growth"])
        care_stress = care_path(P["care_growth_stress_rate"])
    else:
        care_series, care_stress = [0] * H, [0] * H

    # --- income & expenses (asset-derived income excluded: asset returns are simulated)
    goal_exp = {gl.get("annual_from_expense") for gl in _goals(case, "education")}
    ret_goals = _goals(case, "retirement_income")
    ret_start = None
    if base_age is not None and ret_goals:
        ret_start = max(min((gl["start_age"] - (_age(case, gl.get("member")) if gl.get("member") else base_age)) * 12
                            for gl in ret_goals), 0)
    work_end = ret_start if ret_start is not None else H
    committed, retirement, education = [0] * H, [0.0] * H, [0] * H
    income_used = [x for x in case.get("income_annual", []) if x.get("reliable") and not x.get("asset_derived")
                   and x.get("type") not in ASSET_DERIVED_INCOME]
    inc = sum(x["amount_twd"] for x in income_used)
    for m in range(min(work_end, H)):
        y = m // 12
        exp = sum(_expense_value(e) for e in case.get("expenses_annual", [])
                  if e["id"] not in goal_exp and (e.get("ends_after_years") is None or y < e["ends_after_years"]))
        committed[m] = max(round((exp - inc) / 12 * (1 + g) ** m), 0)
    continuing = sum(x["amount_twd"] for x in income_used if x.get("continues_after_retirement"))
    ret_info = []
    for gl in ret_goals:
        age = _age(case, gl.get("member")) if gl.get("member") else base_age
        s = max((gl["start_age"] - age) * 12, 0)
        e = s + gl["years"] * 12
        for m in range(s, min(e, H)):
            retirement[m] += gl["annual_twd"] / 12 * (1 + g) ** m  # today's value inflated
        yrs_to = s // 12
        ret_info.append({"goal_id": gl["id"], "annual_goal_twd": gl["annual_twd"], "start_month": s + 1,
                         "end_month": e, "years": gl["years"], "value_basis": gl.get("value_basis", "unspecified"),
                         "basis_note": gl.get("basis_note"), "source": gl.get("source"), "years_to_retirement": yrs_to,
                         "pv_today_twd": round(care_fund_requirement(
                             max(gl["annual_twd"] - continuing, 0) / 12 * (1 + infl) ** yrs_to, gl["years"], infl, rate)
                             / (1 + rate) ** yrs_to)})
    retirement = [max(round(x - continuing / 12), 0) if x else 0 for x in retirement]
    if ret_goals:
        notes.append("退休目標金額視為今日幣值並以通膨調整；退休後持續收入（如租金）不加通膨並扣抵（需確認）。")
    edu_info = []
    for gl in _goals(case, "education"):
        annual, conflict = _edu_annual(case, gl)
        yrs = _edu_years(case, gl)
        for m in range(min(yrs * 12, H)):
            education[m] += round(annual / 12 * (1 + g) ** m)
        edu_info.append({"goal_id": gl["id"], "beneficiary": gl["beneficiary"], "annual_twd": annual, "years": yrs,
                         "conflict": conflict, "flexibility": gl.get("flexibility", "soft"),
                         "pv_today_twd": care_fund_requirement(annual / 12, yrs, infl, rate), "source": gl.get("source")})
    total = [committed[m] + retirement[m] + education[m] + care_series[m] for m in range(H)]
    cum, peak12 = 0, 0
    for x in total[:12]:
        cum += x
        peak12 = max(peak12, cum)
    expenses = sum(_expense_value(e) for e in case.get("expenses_annual", []))
    out = {"annual_expense_twd": expenses, "monthly_expense_twd": expenses // 12,
           "reliable_non_asset_income_twd": inc,
           "parameters": P, "assumption_notes": notes, "horizon_months": H,
           "horizon_note": f"規劃自今日起 {H // 12} 年（{H} 個月）" + (f"，至 {base_age + H // 12} 歲" if base_age else ""),
           "emergency_reserve_twd": P["emergency_months"] * (expenses // 12),
           "retirement": ret_info, "education": edu_info, "care": care,
           "hard_liquidity_twd": peak12,
           "hard_liquidity_note": "未來 12 個月累積淨現金需求的最高點（含確定支出、教育、STEP 3 照護）；後期給付不回補前期不足",
           "monthly": {"committed": committed, "retirement": retirement, "education": education, "care": care_series,
                       "total": total,
                       "labels": {"committed": "確定支出：退休前未被非資產收入涵蓋之支出",
                                  "retirement": "退休目標支出（扣除持續收入）",
                                  "education": "教育目標", "care": "未來情境支出：STEP 3 照護淨需求"}}}
    out["timeline"] = _timeline(out["monthly"], H)
    out["care_growth_stress"] = {
        "rate": P["care_growth_stress_rate"] if scenario_id else None, "care": care_stress,
        "total": [total[m] - care_series[m] + care_stress[m] for m in range(H)],
        "note": "照護費成長率壓力測試：只放大照護費（gross），保險與公共給付維持固定名目金額。"}
    return out


def _timeline(monthly, H):
    rows = []
    for y in range(math.ceil(H / 12)):
        sl = slice(12 * y, 12 * y + 12)
        r = {"year": y + 1, **{f"{k}_twd": sum(monthly[k][sl]) for k in ("committed", "retirement", "education", "care")}}
        r["total_twd"] = sum(monthly["total"][sl])
        rows.append(r)
    buckets = {k: sum(x["total_twd"] for x in rows[a:b]) for k, a, b in BUCKETS}
    return {"years": rows, "buckets": buckets,
            "note": "名目金額；退休、教育與確定支出以通膨調整，照護取自 STEP 3 並依 care_cost_growth 調整。"}


# ---------------------------------------------------------------- simulation (monthly cash flow)
class _Locked:
    """Holdings that become usable only from a later month (maturity / lock-up).  An item with
    early_net may be broken early, at its stated cost, only when cash and funds cannot pay a month."""

    def __init__(self, releases):
        self.items = [dict(r, done=False) for r in (releases or [])]

    def release(self, m, c, f):
        for r in self.items:
            if not r["done"] and r["month"] <= m:
                r["done"] = True
                if r["bucket"] == "cash":
                    c += r["amount"]
                else:
                    f += r["amount"]
        return c, f

    def break_early(self, need, c):
        for r in self.items:
            if need <= 0:
                break
            if not r["done"] and r.get("early_net") is not None:
                r["done"] = True
                r["broken"] = True
                c += r["early_net"]
                need -= r["early_net"]
        return c

    def broken(self):
        return [r["holding_id"] for r in self.items if r.get("broken")]


def simulate_cashflow(cash: float, fund: float, outflows: list, a: dict, releases: list | None = None) -> dict:
    """Monthly-cash-flow Monte Carlo compatible with planning.simulate_trust: same Mulberry32 RNG, seed,
    lognormal fund returns, cash return and annual cash refill; the outflow is the given nominal series.
    releases: holdings usable only from a later month (0-based month index); they are not spent before."""
    rng = Mulberry32(a["seed"])
    mu, sd = a["fund_return"], a["fund_vol"]
    m_mu, m_sd = (mu - sd * sd / 2) / 12, sd / math.sqrt(12)
    c_r = (1 + a["cash_return"]) ** (1 / 12) - 1
    n, sims = len(outflows), a["sims"]
    lasted, terminal, broke = [], [], 0
    for _ in range(sims):
        c, f = float(cash), float(fund)
        locked = _Locked(releases)
        depleted = None
        for m in range(n):
            c, f = locked.release(m, c, f)
            if m % 12 == 0:
                need = sum(outflows[m:m + 12])
                if c < need and f > 0:
                    move = min(need - c, f)
                    c += move
                    f -= move
            f *= math.exp(m_mu + m_sd * rng.normal())
            c *= 1 + c_r
            pay = outflows[m]
            if c + f < pay:
                c = locked.break_early(pay - c - f, c)
            if c + f < pay and depleted is None:
                depleted = m
            take = min(pay, c)
            c -= take
            if take < pay:
                f -= min(pay - take, f)
        broke += bool(locked.broken())
        lasted.append(n if depleted is None else depleted)
        terminal.append(max(c + f, 0.0))

    def pct(vals, p):
        v = sorted(vals)
        k = (len(v) - 1) * p
        lo, hi = math.floor(k), math.ceil(k)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)
    return {"success_prob": round(sum(1 for x in lasted if x >= n) / sims, 3), "months": n,
            "p10_months_lasted": round(pct(lasted, 0.1)), "median_months_lasted": round(pct(lasted, 0.5)),
            "terminal_p10_twd": round(pct(terminal, 0.1)), "terminal_p50_twd": round(pct(terminal, 0.5)),
            "terminal_p90_twd": round(pct(terminal, 0.9)),
            "early_redemption_used_share": round(broke / sims, 3)}


def deterministic_projection(cash: float, fund: float, components: dict, a: dict, releases: list | None = None) -> dict:
    """Expected-return (no volatility) month-by-month projection, summarised per year."""
    n = len(components["total"])
    fr = (1 + a["fund_return"]) ** (1 / 12) - 1
    cr = (1 + a["cash_return"]) ** (1 / 12) - 1
    c, f, depleted, rows = float(cash), float(fund), None, []
    locked = _Locked(releases)
    for y in range(math.ceil(n / 12)):
        start, ret, rel = c + f, 0.0, 0.0
        for m in range(12 * y, min(12 * y + 12, n)):
            before = c + f
            c, f = locked.release(m, c, f)
            rel += c + f - before
            if m % 12 == 0:
                need = sum(components["total"][m:m + 12])
                if c < need and f > 0:
                    mv = min(need - c, f)
                    c, f = c + mv, f - mv
            ret += c * cr + f * fr
            c, f = c * (1 + cr), f * (1 + fr)
            pay = components["total"][m]
            if c + f < pay:
                before = c
                c = locked.break_early(pay - c - f, c)
                rel += c - before
            if c + f < pay and depleted is None:
                depleted = m + 1
            take = min(pay, c)
            c -= take
            f -= min(pay - take, f)
        sl = slice(12 * y, 12 * y + 12)
        rows.append({"year": y + 1, "start_twd": round(start),
                     **{f"{k}_twd": round(sum(components[k][sl])) for k in components if k != "total"},
                     "outflow_twd": round(sum(components["total"][sl])), "asset_return_twd": round(ret),
                     "released_locked_twd": round(rel), "end_twd": round(max(c + f, 0))})
    return {"years": rows, "depleted_month": depleted, "early_redeemed": locked.broken(), "fund_return": a["fund_return"], "cash_return": a["cash_return"],
            "note": "以期望報酬、無波動之確定性試算；支出（確定、情境）與資產報酬分欄列示；"
                    "start_twd 不含尚未到期的資產，到期時列於 released_locked_twd。"}


# ---------------------------------------------------------------- estate
_KIND = {"demand_deposit": "deposit", "time_deposit": "deposit", "fx_deposit": "deposit", "bond": "foreign_bond",
         "government_bond": "government_bond", "bond_fund": "fund", "balanced_fund": "fund", "equity_fund": "fund",
         "equity_etf": "fund", "stock": "stock", "real_estate_invest": "real_estate", "real_estate_self": "real_estate"}


def estate_snapshot(case: dict, holdings: list, new_policies: list) -> list:
    """Per client, estimated estate tax (existing engine) assuming death on as_of."""
    as_of = date.fromisoformat(case["as_of"])
    clients = _clients(case)
    heirs = len(_heirs(case))
    out = []
    for m in clients:
        assets = [Asset(h["holding_id"], h["label"], _KIND.get(h["class"], h["class"]), h["amount_twd"], h["amount_twd"])
                  for h in holdings if h["owner"] == m]
        pols = [Policy(p["proposal_id"], p["label"], p["sum_assured_twd"], 0, False, case["as_of"], _age(case, m) or 0,
                       False, False, ["heirs"]) for p in new_policies
                if p["insured"] == m and p["counted"] and p["purpose"] == "estate_tax" and p["sum_assured_twd"]]
        c = Client(m, m, Family(spouse=len(clients) > 1, children=heirs), assets, 0, pols, [], Wishes(0, None, None))
        r = estate.estimate_estate_tax(c, as_of)
        liq = estate.liquidity_check(c, r.tax)
        lint = tax_risk.lint_policies(c, as_of) if pols else []
        out.append({"member": m, "gross_estate_twd": r.gross_estate, "estimated_tax_twd": r.tax,
                    "insurance_to_heirs_twd": liq["insurance_cash_to_heirs"], "gap_after_insurance_twd": liq["gap"],
                    "new_policy_tax_flags": lint, "notes": r.notes + [
                        "不動產以市價估算（課稅價值未提供時），稅額為保守上限。",
                        "直系血親卑親屬扣除額人數依 members 的 heir／heir_by_representation 計算，需確認。",
                        "自益信託財產於死亡時仍屬遺產，不減少遺產稅。"]})
    return out


# ---------------------------------------------------------------- set construction
def _holdings(case):
    cl = load_rules()["asset_classes"]
    return [{"holding_id": a["id"], "source_asset_id": a["id"], "owner": a["owner"], "class": a["class"],
             "label": a.get("label", cl[a["class"]]["label"]), "currency": a.get("currency"),
             "available_month": a.get("available_month"), "early_redemption": a.get("early_redemption"),
             "amount_twd": a["amount_twd"], "new": False}
            for a in case["assets"]]


class _Builder:
    def __init__(self, case, ctx, direction, opts):
        self.case, self.ctx, self.dir, self.opts = case, ctx, direction, opts
        self.rules = ctx["rules"]
        self.cl = self.rules["asset_classes"]
        self.h = _holdings(case)
        self.moves, self.earmarks, self.trusts, self.new_policies, self.actions, self.notes = [], [], [], [], [], []
        self.pref = _trust_pref(case)

    def frozen(self, owner):
        return owner in self.ctx["frozen_owners"]

    def dest_class(self):
        if self.opts["allow_kyc_products"] and self.ctx["kyc_ok"] and self.ctx["tolerance"] >= 2:
            return "bond_fund"
        return "time_deposit"

    def _dest(self, owner, cls):
        hid = f"new:{owner}:{cls}"
        h = next((x for x in self.h if x["holding_id"] == hid), None)
        if h is None:
            h = {"holding_id": hid, "source_asset_id": None, "owner": owner, "class": cls,
                 "label": f"新配置：{self.cl[cls]['label']}", "currency": "TWD", "available_month": None,
                 "amount_twd": 0, "new": True}
            self.h.append(h)
        return h

    def shift(self, amount, owners, to_class, reason):
        """Sell risky holdings (highest risk first) into to_class, keeping the same owner."""
        left = amount
        for cls in RISKY_ORDER:
            for h in sorted([x for x in self.h if x["class"] == cls and x["owner"] in owners
                             and not self.frozen(x["owner"]) and x["amount_twd"] > 0
                             and (x.get("available_month") or 1) <= 1], key=lambda x: -x["amount_twd"]):
                if left <= 0:
                    return 0
                take = min(left, h["amount_twd"] - self.earmarked(h["holding_id"]))
                if take <= 0:
                    continue
                h["amount_twd"] -= take
                self._dest(h["owner"], to_class)["amount_twd"] += take
                self.moves.append({"from": h["holding_id"], "from_class": h["class"], "to_class": to_class,
                                   "owner": h["owner"], "amount_twd": take, "reason": reason})
                left -= take
        return max(left, 0)

    def earmarked(self, hid):
        return sum(f["amount_twd"] for e in self.earmarks for f in e["funded_by"] if f["holding_id"] == hid)

    def low_risk_free(self, owners=None):
        return sum(h["amount_twd"] - self.earmarked(h["holding_id"]) for h in self.h
                   if h["class"] in LOW_RISK_ORDER and (owners is None or h["owner"] in owners))

    def earmark(self, goal_id, purpose, amount, vehicle, owners, *, shift_if_short=True, trust=None):
        """Reserve low-risk holdings for a goal; shift risky assets first if needed and allowed.
        A trust is created only when the client has not refused trusts."""
        if amount <= 0:
            return None
        short = amount - self.low_risk_free(owners)
        if short > 0 and shift_if_short:
            self.shift(short, owners, "time_deposit", f"為 {goal_id} 指定低風險資金來源")
        need, funded = amount, []
        for cls in LOW_RISK_ORDER:
            for h in [x for x in self.h if x["class"] == cls and x["owner"] in owners]:
                free = h["amount_twd"] - self.earmarked(h["holding_id"])
                take = min(free, need)
                if take > 0:
                    funded.append({"holding_id": h["holding_id"], "amount_twd": take})
                    need -= take
        if trust and self.pref == "no":
            vehicle = f"{vehicle}（客戶拒絕信託：以專款管理，無信託隔離與監察）"
            self.notes.append(f"{goal_id}：客戶明確拒絕信託，改以專款／存款管理；無法達到信託的財產隔離、"
                              "專款專用與信託監察人把關效果。")
            trust = None
        e = {"goal_id": goal_id, "purpose": purpose, "required_twd": amount, "amount_twd": amount - need,
             "vehicle": vehicle, "funded_by": funded, "fully_funded": need == 0}
        self.earmarks.append(e)
        if trust:
            settlors = sorted({self.owner_of(f["holding_id"]) for f in funded}) or list(owners)
            self.add_trust({"trust_id": f"T-{goal_id}", "goal_id": goal_id, "purpose": purpose, "type": trust["type"],
                            "settlor": settlors, "beneficiary": trust["beneficiary"], "amount_twd": e["amount_twd"],
                            "funded_from": funded, "catalog_match": trust.get("catalog"), "payout": trust.get("payout")})
        return e

    def add_trust(self, t):
        """Trust status from capacity and the client's stated willingness (never assumes consent)."""
        if self.pref == "no":
            return None
        frozen = [s for s in t["settlor"] if self.frozen(s)]
        unknown = [s for s in t["settlor"] if _capacity(self.case, s) == "unknown"]
        if t.get("status") is None:
            t["status"] = ("cannot_be_signed_by_settlor" if frozen else
                           "requires_capacity_confirmation" if unknown else
                           "proposal" if self.pref == "yes" else "pending_client_consent")
        t.setdefault("supervisor_recommended", True)
        note = t.get("note") or "信託為管理與給付架構，金額已含在 asset_allocation，不另計資產。"
        if set(t["beneficiary"]) - set(t["settlor"]):
            note += "受益人非委託人（他益），成立時可能視為贈與（遺產及贈與稅法第5條之1，requires_verification），需會計師試算贈與稅。"
        t["note"] = note
        t["consent"] = {"yes": "客戶表示願意，待理專審核", "interested": "客戶有意了解，尚未同意或簽約",
                        "unknown": "客戶意願未知，僅為待確認選項"}[self.pref]
        self.trusts.append(t)
        return t

    def owner_of(self, hid):
        return next(h["owner"] for h in self.h if h["holding_id"] == hid)

    def propose_policy(self, insured, purpose, need_twd, label):
        """Stages: willingness, eligibility (preliminary / underwritten), quote (sum assured, premium,
        premium years). Counted only when all are confirmed; then premiums enter the cash flow."""
        elig = _eligibility(self.case, insured)
        will = (self.case.get("preferences") or {}).get("insurance_willingness") or "unknown"
        quote = next((q for q in self.case.get("insurance_quotes") or []
                      if q.get("insured") == insured and q.get("purpose") == purpose), None)
        quoted = bool(quote and quote.get("sum_assured_twd") and quote.get("premium_annual_twd")
                      and quote.get("premium_years"))
        cap_ok = not self.frozen(insured) and _capacity(self.case, insured) != "unknown"
        counted = bool(self.opts["allow_new_insurance"] and will == "yes" and elig == "underwritten" and quoted and cap_ok)
        stages = {"willingness": will, "eligibility": elig, "underwritten": elig == "underwritten",
                  "quote": "quoted" if quoted else "requires_quote", "in_force": False}
        self.new_policies.append({
            "proposal_id": f"NP-{insured}-{purpose}", "insured": insured, "owner": insured, "purpose": purpose,
            "label": quote.get("label", label) if quote else label,
            "need_twd": need_twd, "sum_assured_twd": quote["sum_assured_twd"] if quoted else None,
            "premium_annual_twd": quote["premium_annual_twd"] if quoted else None,
            "premium_years": quote["premium_years"] if quoted else None,
            "clause_ref": quote.get("clause_ref") if quote else None,
            "premium_status": "quoted" if quoted else "requires_quote", "stages": stages,
            "eligibility": elig, "willingness": will, "counted": counted,
            "status": "counted_with_premium" if counted else "pending_quote_or_underwriting",
            "note": "計入時保費同步列入現金流；未計入時不增加保障、稅源或可行性。"})
        return counted


def _generate(case, ctx, direction, opts):
    b = _Builder(case, ctx, direction, opts)
    needs = ctx["needs"]
    clients = _clients(case)
    active = [m for m in clients if not b.frozen(m)] or clients
    care_goal = next(iter(_goals(case, "care_reserve")), None)
    care = needs["care"]["reserve_twd"] if care_goal else 0
    member = needs["care"].get("member")
    care_owner = [member] if member in clients else active
    if member in clients and b.frozen(member):
        care_owner = [member] + [m for m in active if m != member]
        b.notes.append(f"{member} 意思能力有疑義：照護準備金先用其既有低風險資金（需監護／輔助宣告程序），"
                       "不足部分由配偶資金支應（需配偶同意）；不替其簽立新信託或新指示。")
    edu = {e["goal_id"]: e for e in needs["education"]}
    edu_goals = _goals(case, "education")

    if direction == "A":
        b.notes.append("基準方案：不移動資產、不新增商品；只以既有低風險資產指定用途（不足時不買賣）。")
        if care_goal and care:
            household = care_owner + [m for m in active if m not in care_owner]
            e = b.earmark(care_goal["id"], "care", care, "既有存款指定為照護準備金", household, shift_if_short=False)
            if e and {b.owner_of(f["holding_id"]) for f in e["funded_by"]} - set(care_owner):
                b.notes.append("照護準備金部分使用配偶名下存款（不買賣、需配偶同意）。")
        for gl in edu_goals:
            b.earmark(gl["id"], "education", edu[gl["id"]]["pv_today_twd"], "既有存款指定為教育金", active,
                      shift_if_short=False)
        return _assemble(b)

    if opts["extra_liquidity"] > 0:  # added by replanning after a liquidity failure
        left = b.shift(opts["extra_liquidity"], active, "time_deposit", "重新規劃：補足未來 12 個月累積需求所需流動性")
        b.notes.append(f"重新規劃：增加低風險資金 {opts['extra_liquidity'] - left:,} 元以滿足 12 個月流動性。")
    care_trust = {"type": "安養信託（自益）", "beneficiary": [member] if member else care_owner,
                  "catalog": _catalog("安養信託"),
                  "payout": "依約定支付照護機構、看護與醫療費用；信託監察人同意特別支出（講義 P.33–35、P.65）"}
    if care_goal and not care and direction in ("C", "D"):
        b.add_trust({"trust_id": f"T-{care_goal['id']}", "goal_id": care_goal["id"], "purpose": "care",
                     "type": "安養信託（自益）", "settlor": active, "beneficiary": active, "amount_twd": None,
                     "funded_from": [], "catalog_match": _catalog("安養信託"), "payout": "金額待照護情境試算",
                     "status": "requires_care_scenario",
                     "note": "未選擇照護情境，無法量化；講義 P.65 費用區間僅供參考，不代入。"})

    def edu_trust(gl, label, catalog=None):
        return {"type": label, "beneficiary": [gl["beneficiary"]], "catalog": catalog,
                "payout": f"定期支付{_label(case, gl['beneficiary'])}的教育費用至目標結束"}

    if direction == "B":
        ret = needs["monthly"]["retirement"]
        first_ret = next((i for i, x in enumerate(ret) if x), None)
        ret24 = sum(ret[first_ret:first_ret + ctx["P"]["liquidity_first_retirement_months"]]) if first_ret is not None else 0
        edu_total = sum(e["pv_today_twd"] for e in needs["education"])
        target = needs["hard_liquidity_twd"] + needs["emergency_reserve_twd"] + ret24 + care + edu_total
        short = target - b.low_risk_free(active)
        if short > 0:
            b.shift(short, active, "time_deposit", "流動性優先：提高存款部位（講義 P.16 緊急預備金與短期目標以存款為主）")
        if care_goal and care:
            b.earmark(care_goal["id"], "care", care, "照護準備金專款（未設信託）", care_owner)
        for gl in edu_goals:
            b.earmark(gl["id"], "education", edu[gl["id"]]["pv_today_twd"], "教育金專款（未設信託）", active)
    elif direction == "C":
        if care_goal and care:
            b.earmark(care_goal["id"], "care", care, "安養信託", care_owner, trust=care_trust)
        for gl in edu_goals:
            b.earmark(gl["id"], "education", edu[gl["id"]]["pv_today_twd"], f"{_label(case, gl['beneficiary'])} 教育專款", active,
                      trust=edu_trust(gl, "他益信託（教育金，講義 P.63 選項之一）"))
        if care_goal:
            for h in [x for x in b.h if x["class"] == "real_estate_invest" and not b.frozen(x["owner"])]:
                b.add_trust({"trust_id": f"T-re-{h['holding_id']}", "goal_id": care_goal["id"], "purpose": "rental_to_care",
                             "type": "不動產信託（租金撥入安養信託）", "settlor": [h["owner"]], "beneficiary": [h["owner"]],
                             "amount_twd": h["amount_twd"],
                             "funded_from": [{"holding_id": h["holding_id"], "amount_twd": h["amount_twd"]}],
                             "catalog_match": _catalog("以租養老"), "payout": "租金收入撥入安養信託",
                             "note": "不動產仍是同一筆資產，信託只改變管理方式（講義 P.65）。"})
            if member in clients:
                b.propose_policy(member, "ltc", None, "長期照顧保險（保額、保費待核保報價）")
        if not case.get("existing_policies"):
            b.notes.append("既有保單明細未提供；若有身故或失能給付，可評估保險金信託（講義 P.46–50）。")
    elif direction == "D":
        cap = ctx["P"]["preservation_max_risk"]
        risk, total = _weighted_risk(b.h, b.cl)
        if risk is not None and risk > cap:
            dest = b.dest_class()
            drop = b.cl["stock"]["risk"] - b.cl[dest]["risk"]
            need = math.ceil((risk - cap) * total / drop)
            left = b.shift(need, active, dest, f"資產保全：加權模型風險由 {risk:.2f} 降至 {cap} 以下")
            if left > 0:
                b.notes.append(f"資產保全目標未完全達成：尚有 {left:,} 元風險資產無法調整"
                               "（持有人意思能力有疑義或無可調整部位）。")
        if care_goal and care:
            b.earmark(care_goal["id"], "care", care, "安養信託（防詐、專款專用）", care_owner, trust=care_trust)
        for gl in edu_goals:
            b.earmark(gl["id"], "education", edu[gl["id"]]["pv_today_twd"], f"{_label(case, gl['beneficiary'])} 教育專款", active)
        name = _catalog("大額交易指定聯絡人")
        if name:
            b.actions.append({"action": name, "type": "service", "note": "未放入信託的帳戶設定大額交易通知"})
    elif direction == "E":
        if care_goal and care:
            b.earmark(care_goal["id"], "care", care, "照護準備金專款", care_owner)
        for gl in edu_goals:
            b.earmark(gl["id"], "education", edu[gl["id"]]["pv_today_twd"], "教育金：保險金信託或他益信託", active,
                      trust=edu_trust(gl, "他益信託或保險金信託（講義 P.63）", _catalog("保險金信託")))
        for gl in _goals(case, "estate_tax_liquidity"):
            for s in estate_snapshot(case, b.h, []):
                if s["gap_after_insurance_twd"] <= 0:
                    continue
                survivors = [m for m in clients if m != s["member"]]
                counted = False
                if opts["allow_new_insurance"]:
                    counted = b.propose_policy(s["member"], "estate_tax", s["gap_after_insurance_twd"],
                                               "終身壽險（稅源，保額與保費待核保報價；講義 P.66）")
                if counted:
                    continue
                if not survivors:
                    b.notes.append(f"{s['member']} 無配偶：被繼承人名下存款在繳稅前多半無法動用，稅源只能由已計入的保險"
                                   "或繼承人自有資金支應；本方案無法預先指定。")
                    continue
                sv = [m for m in survivors if not b.frozen(m)]
                if not sv:
                    b.notes.append(f"{s['member']} 先身故時，生存配偶意思能力有疑義，無法預先指定稅源；須由法定程序處理。")
                    continue
                b.earmark(f"{gl['id']}:{s['member']}", "estate_tax", s["gap_after_insurance_twd"],
                          f"稅源預留：由生存配偶自有資金支應 {s['member']} 之遺產稅（需確認）", sv)
        heirs = _heirs(case)
        if heirs and active:
            b.actions.append({"action": "逐年於贈與稅免稅額內贈與（講義 P.66）", "type": "estate_action",
                              "beneficiaries": heirs,
                              "requires": ["本人意思能力", "會計師確認", "死亡前2年內贈與視為遺產（遺產及贈與稅法第15條）"],
                              "counted": False})
    if direction in ("C", "E"):
        for gl in _goals(case, "asset_protection"):
            amt = gl.get("amount_twd")
            if amt:
                b.earmark(gl["id"], "asset_protection", amt, f"{_label(case, gl['beneficiary'])} 資產保護專款", active,
                          trust={"type": "資產保護信託（他益＋信託監察人，講義 P.64）", "beneficiary": [gl["beneficiary"]],
                                 "catalog": _catalog("傳承信託"), "payout": "依約定給付"})
            else:
                b.add_trust({"trust_id": f"T-{gl['id']}", "goal_id": gl["id"], "purpose": "asset_protection",
                             "type": "資產保護信託（他益＋信託監察人，講義 P.64）", "settlor": active,
                             "beneficiary": [gl["beneficiary"]], "amount_twd": None, "funded_from": [],
                             "catalog_match": _catalog("傳承信託"), "payout": "依約定給付；金額待客戶決定",
                             "status": "requires_client_input", "note": "目標未提供金額；不計入資產配置。"})
    return _assemble(b)


def _assemble(b):
    total = sum(h["amount_twd"] for h in b.h)
    return {"direction": b.dir, "label": b.rules["directions"][b.dir]["label"], "is_baseline": b.dir == "A",
            "asset_allocation": {"holdings": [h for h in b.h if h["amount_twd"] > 0 or not h["new"]],
                                 "moves": b.moves, "earmarks": b.earmarks, "total_assets_twd": total},
            "insurance_coverage": {"existing": b.case.get("existing_policies") or [],
                                   "existing_note": b.case.get("existing_policies_note"),
                                   "new_proposals": b.new_policies},
            "trust_structure": {"trusts": b.trusts, "client_willingness": b.pref,
                                "note": "信託是財產管理與給付的法律架構，金額指向 asset_allocation 中的底層資產，不另增加資產。"},
            "estate_planning": {"actions": b.actions},
            "notes": b.notes, "options_used": copy.deepcopy(b.opts)}


# ---------------------------------------------------------------- metrics & checks
def _weighted_risk(holdings, cl):
    fin = [(h["amount_twd"], cl[h["class"]]["risk"]) for h in holdings
           if cl[h["class"]]["mc_bucket"] is not None and h["amount_twd"] > 0]
    total = sum(a for a, _ in fin)
    return (sum(a * r for a, r in fin) / total if total else None), total


def _early_cost(h):
    """Stated early-redemption cost rate, or None when early use is not allowed or its terms are unknown."""
    er = h.get("early_redemption") or {}
    return er.get("cost_rate") if er.get("allowed") is True else None


def _avail_at(h, cl, P, month):
    """Amount of a low-risk holding usable for TWD spending by `month` (1-based), after market / redemption /
    FX haircuts.  Before its available month it counts only if early redemption is allowed at a stated cost."""
    if h["class"] not in LOW_RISK_ORDER:
        return 0
    hc = (cl[h["class"]].get("haircut_12m") or 0) + (P["fx_haircut"] if h.get("currency") not in (None, "TWD") else 0)
    am = h.get("available_month") or 1
    if month >= am:
        return h["amount_twd"] - round(h["amount_twd"] * hc)
    cost = _early_cost(h)
    return h["amount_twd"] - round(h["amount_twd"] * (hc + cost)) if cost is not None else 0


def _available_12m(h, cl, P):
    """Amount of a low-risk holding realisable within 12 months, and why (kept for the 12-month summary)."""
    if h["class"] not in LOW_RISK_ORDER:
        return 0, None
    am = h.get("available_month")
    cost = _early_cost(h)
    notes = []
    if am is not None and am > 1:
        if cost is not None:
            notes.append(f"{h['holding_id']} 第 {am} 個月到期；可提前解約，成本 {cost:.1%}（客戶資料）")
        elif am > 12:
            notes.append(f"{h['holding_id']} 第 {am} 個月才到期，不計入 12 個月流動性")
        else:
            notes.append(f"{h['holding_id']} 第 {am} 個月才可動用，之前不計入")
    if am is None and not h["new"] and h["class"] in ("time_deposit", "fx_deposit", "bond", "government_bond"):
        notes.append(f"{h['holding_id']} 到期日未知，假設可提前解約或賣出（待確認）")
    hc = cl[h["class"]].get("haircut_12m") or 0
    fx = P["fx_haircut"] if h.get("currency") not in (None, "TWD") else 0
    if hc or fx:
        notes.append(f"{h['holding_id']} 折減 {hc + fx:.0%}（市價／贖回／匯率，模型假設）")
    return _avail_at(h, cl, P, 12), "；".join(notes) or None


def _releases(hs, cl, reserved_of):
    """Starting cash / fund (usable in month 1) and later releases for the monthly simulation."""
    cash = fund = 0
    rel = []
    for h in hs:
        b = cl[h["class"]]["mc_bucket"]
        if b not in ("cash", "fund"):
            continue
        amt = h["amount_twd"] - reserved_of(h)
        if amt <= 0:
            continue
        am = h.get("available_month") or 1
        if am <= 1:
            if b == "cash":
                cash += amt
            else:
                fund += amt
            continue
        cost = _early_cost(h)
        rel.append({"holding_id": h["holding_id"], "month": am - 1, "bucket": b, "amount": amt,
                    "early_net": amt - round(amt * cost) if cost is not None else None})
    return cash, fund, rel


def _client_costs(s, case, hs, H):
    """Client costs split from bank revenue.  Only confirmed quotes enter the cash flow; fees embedded in
    fund / ETF NAV are treated as already inside the net return and are never deducted again."""
    quotes = [q for q in case.get("client_cost_quotes") or []]
    act = [t for t in s["trust_structure"]["trusts"] if t["status"] in ACTIVE_TRUST and t["amount_twd"]]
    fin_trusts = sum(t["amount_twd"] for t in act if t["purpose"] != "rental_to_care")
    by_class, new_by_class = {}, {}
    for h in hs:
        by_class[h["class"]] = by_class.get(h["class"], 0) + h["amount_twd"]
        if h["new"]:
            new_by_class[h["class"]] = new_by_class.get(h["class"], 0) + h["amount_twd"]
    series, items, unknown = [0] * H, [], []

    def find(kind, target):
        return next((q for q in quotes if q["kind"] == kind and q["applies_to"] == target), None)
    # trust management fee
    if fin_trusts:
        q = find("trust_management_fee", "trust")
        if q and q["status"] == "confirmed":
            annual = round(fin_trusts * q["annual_rate"])
            for m in range(H):
                series[m] += round(annual / 12)
            items.append({"kind": "trust_management_fee", "base_twd": fin_trusts, "rate": q["annual_rate"],
                          "annual_twd": annual, "status": "confirmed", "in_cashflow": True, "source": q.get("source")})
        else:
            ind = round(fin_trusts * DEFAULT_ASSUMPTIONS["trust_fee_rate"])
            items.append({"kind": "trust_management_fee", "base_twd": fin_trusts, "annual_twd": None,
                          "indicative_twd": ind, "status": "requires_quote", "in_cashflow": False,
                          "source": "planning.DEFAULT_ASSUMPTIONS['trust_fee_rate']（引擎假設，非華南費率）"})
            unknown.append("信託管理費待報價")
    # per asset class: embedded, annual and one-time fees
    for cls, amt in by_class.items():
        if amt <= 0:
            continue
        for q in [q for q in quotes if q["applies_to"] == cls]:
            if q["kind"] in COST_KINDS_EMBEDDED:
                items.append({"kind": q["kind"], "class": cls, "rate": q.get("annual_rate"), "status": q["status"],
                              "in_cashflow": False, "source": q.get("source"),
                              "note": "已反映於基金淨值與 fund_return 淨報酬假設，不另扣（避免重複扣除）"})
            elif q["status"] != "confirmed":
                items.append({"kind": q["kind"], "class": cls, "status": "indicative_not_counted", "in_cashflow": False,
                              "source": q.get("source")})
            elif q.get("annual_rate") is not None:
                annual = round(amt * q["annual_rate"])
                for m in range(H):
                    series[m] += round(annual / 12)
                items.append({"kind": q["kind"], "class": cls, "base_twd": amt, "rate": q["annual_rate"],
                              "annual_twd": annual, "status": "confirmed", "in_cashflow": True, "source": q.get("source")})
            elif cls in new_by_class:
                one = round(new_by_class[cls] * q["one_time_rate"])
                series[0] += one
                items.append({"kind": q["kind"], "class": cls, "base_twd": new_by_class[cls], "rate": q["one_time_rate"],
                              "one_time_twd": one, "status": "confirmed", "in_cashflow": True, "source": q.get("source")})
        if cls in ("equity_fund", "balanced_fund", "bond_fund", "equity_etf") and not any(
                q["applies_to"] == cls and q["kind"] in COST_KINDS_EMBEDDED for q in quotes):
            unknown.append(f"{cls} 內扣費率待揭露（假設已反映於淨報酬，不另扣）")
        if cls in new_by_class and not any(q["applies_to"] == cls and q["kind"] == "subscription_fee"
                                           and q["status"] == "confirmed" for q in quotes):
            if cls not in ("time_deposit", "demand_deposit"):
                unknown.append(f"新申購 {cls} 手續費待確認")
    return series, items, unknown


def _premium_series(s, H):
    arr = [0] * H
    for p in s["insurance_coverage"]["new_proposals"]:
        if p["counted"]:
            for m in range(min(p["premium_years"] * 12, H)):
                arr[m] += round(p["premium_annual_twd"] / 12)
    return arr


def evaluate_set(s: dict, case: dict, ctx: dict) -> dict:
    cl, P, needs = ctx["rules"]["asset_classes"], ctx["P"], ctx["needs"]
    hs = s["asset_allocation"]["holdings"]
    ems = s["asset_allocation"]["earmarks"]
    em = {}
    for e in ems:
        for f in e["funded_by"]:
            em.setdefault(f["holding_id"], []).append((e["purpose"], f["amount_twd"]))

    def reserved(h, purposes):
        return sum(a for p, a in em.get(h["holding_id"], []) if p in purposes)
    # estate-tax and asset-protection reserves are not available for living, care or education
    cash, fund, rel = _releases(hs, cl, lambda h: reserved(h, ("estate_tax", "asset_protection")))
    H = needs["horizon_months"]
    prem = _premium_series(s, H)
    cost_series, cost_items, cost_unknown = _client_costs(s, case, hs, H)
    comps = {k: needs["monthly"][k] for k in ("committed", "retirement", "education", "care")}
    comps["premiums"] = prem
    comps["client_costs"] = cost_series
    comps["total"] = [needs["monthly"]["total"][m] + prem[m] + cost_series[m] for m in range(H)]
    a = {**DEFAULT_ASSUMPTIONS, "care_inflation": (case.get("assumptions") or {}).get("inflation", 0.02), "sims": P["mc_sims"]}
    mc = simulate_cashflow(cash, fund, comps["total"], a, rel)
    det = deterministic_projection(cash, fund, comps, a, rel)
    cg = needs["care_growth_stress"]
    if cg["rate"] is not None:
        cg_total = [cg["total"][m] + prem[m] + cost_series[m] for m in range(H)]
        cg_mc = simulate_cashflow(cash, fund, cg_total, a, rel)
    else:
        cg_mc = {"success_prob": mc["success_prob"]}
    first_ret = next((x for x in needs["monthly"]["retirement"] if x), 0)
    stress_monthly = first_ret + needs["care"]["monthly_engine_input_twd"]
    stress_years = min(math.ceil(H / 12), a["horizon_years"])
    stress = simulate_trust(cash, fund, stress_monthly, a, stress_years) if stress_monthly else {"success_prob": 1.0}
    # liquidity (12 months, maturity / redemption / FX aware)
    avail, restrictions = {}, []
    for h in hs:
        v, note = _available_12m(h, cl, P)
        avail[h["holding_id"]] = v
        if note:
            restrictions.append(note)
    free_avail = sum(max(avail[h["holding_id"]] - sum(x for _, x in em.get(h["holding_id"], [])), 0) for h in hs)
    # month-by-month: what is usable by month m versus the cumulative need to month m
    liq_rows, cum, gcum = [], 0, 0
    for mo in range(1, min(12, H) + 1):
        cum += comps["total"][mo - 1]
        gcum += needs["monthly"]["care"][mo - 1] + needs["monthly"]["education"][mo - 1]
        free = goal = 0
        for h in hs:
            v = _avail_at(h, cl, P, mo)
            alloc = em.get(h["holding_id"], [])
            free += max(v - sum(x for _, x in alloc), 0)
            goal += min(v, sum(x for p_, x in alloc if p_ in ("care", "education")))
        usable = free + min(goal, gcum)
        liq_rows.append({"month": mo, "usable_twd": usable, "cumulative_need_twd": cum,
                         "shortfall_twd": max(cum - usable, 0)})
    risk, fin_total = _weighted_risk(hs, cl)
    equity = sum(h["amount_twd"] for h in hs if cl[h["class"]]["mc_bucket"] == "fund")
    by_class = {}
    for h in hs:
        if cl[h["class"]]["mc_bucket"] is not None:
            by_class[h["class"]] = by_class.get(h["class"], 0) + h["amount_twd"]
    # costs: known vs unknown (unknown is never treated as zero)
    act = [t for t in s["trust_structure"]["trusts"] if t["status"] in ACTIVE_TRUST]
    fin_trusts = sum(t["amount_twd"] or 0 for t in act if t["purpose"] != "rental_to_care")
    funds = sum(h["amount_twd"] for h in hs if h["class"].endswith("_fund") or h["class"] == "equity_etf")
    premiums = sum(p["premium_annual_twd"] for p in s["insurance_coverage"]["new_proposals"] if p["counted"])
    confirmed_annual = sum(i.get("annual_twd") or 0 for i in cost_items if i["status"] == "confirmed" and i["in_cashflow"])
    known = confirmed_annual + premiums
    unknown = list(cost_unknown)
    if any(p["premium_annual_twd"] is None for p in s["insurance_coverage"]["new_proposals"]):
        unknown.append("新保單保費待報價")
    if any(t["purpose"] == "rental_to_care" for t in act):
        unknown.append("不動產信託與包租代管費用")
    if s["asset_allocation"]["moves"]:
        unknown.append("買賣手續費、提前解約利息損失與稅負")
    if mc.get("early_redemption_used_share"):
        unknown.append("提前解約已依客戶提供成本計入；實際成本以銀行條件為準")
    goal_req = sum(e["required_twd"] for e in ems if e["purpose"] in ("care", "education", "asset_protection"))
    prot = sum(t["amount_twd"] or 0 for t in act if t["purpose"] in ("care", "education", "asset_protection"))
    prot_yes = sum(t["amount_twd"] or 0 for t in act if t["purpose"] in ("care", "education", "asset_protection")
                   and t["status"] == "proposal")
    snap = estate_snapshot(case, hs, s["insurance_coverage"]["new_proposals"])
    cover = []
    for x in snap:
        reserved_tax = sum(e["amount_twd"] for e in ems if e["purpose"] == "estate_tax" and e["goal_id"].endswith(f":{x['member']}"))
        cover.append(1.0 if x["estimated_tax_twd"] == 0 else min((x["insurance_to_heirs_twd"] + reserved_tax)
                                                                 / x["estimated_tax_twd"], 1.0))
    return {"plan_success_prob": mc["success_prob"], "fixed_stress_success_prob": stress["success_prob"],
            "monthly_simulation": {**mc, "mode": "monthly_cashflow",
                                   "note": "逐月現金流蒙地卡羅：沿用 planning 的 Mulberry32、種子、報酬、波動假設；"
                                           f"共 {H} 個月。"},
            "fixed_monthly_stress": {"success_prob": stress["success_prob"], "monthly_twd": stress_monthly,
                                     "years": stress_years, "mode": "fixed_monthly_stress_test",
                                     "note": "planning.simulate_trust 固定月額壓力測試：退休月需求＋照護最高月額自今日起，"
                                             "不是逐月情境模擬。"},
            "deterministic": det,
            "care_growth_stress_success_prob": cg_mc["success_prob"],
            "care_growth_stress": {"rate": cg["rate"], "success_prob": cg_mc["success_prob"], "note": cg["note"]},
            "mc_inputs": {"cash_twd": cash, "fund_twd": fund, "horizon_months": H, "premiums_total_twd": sum(prem),
                          "client_costs_total_twd": sum(cost_series),
                          "locked_releases": [{k: r[k] for k in ("holding_id", "bucket", "amount", "early_net")}
                                              | {"available_month": r["month"] + 1} for r in rel],
                          "cash_note": "cash_twd / fund_twd 只含第 1 個月即可動用的資產；未到期資產於到期月份才加入",
                          "assumptions": {k: a[k] for k in ("fund_return", "fund_vol", "cash_return", "sims", "seed")},
                          "excluded": "稅源與資產保護專款、不動產（租金已列收入）"},
            "goal_protection": round(prot / goal_req, 3) if goal_req else 0.0,
            "goal_protection_consented": round(prot_yes / goal_req, 3) if goal_req else 0.0,
            "available_12m_twd": sum(avail.values()), "unearmarked_available_12m_twd": free_avail,
            "liquidity_by_month": liq_rows,
            "liquidity_restrictions": restrictions,
            "liquidity_months": round(free_avail / needs["monthly_expense_twd"], 1) if needs["monthly_expense_twd"] else None,
            "estate_tax_liquidity_coverage": round(min(cover), 3) if cover else None,
            "estate": snap,
            "weighted_risk": round(risk, 2) if risk is not None else None,
            "weighted_risk_note": "模型風險分數（1–5），不是商品正式 RR 等級",
            "equity_share": round(equity / fin_total, 3) if fin_total else None,
            "class_shares": {k: round(v / fin_total, 3) for k, v in by_class.items()} if fin_total else {},
            "annual_cost_known_twd": known, "cost_complete": not unknown, "cost_unknown_items": unknown,
            "client_costs": {"items": cost_items, "confirmed_annual_twd": confirmed_annual, "premiums_annual_twd": premiums,
                             "one_time_confirmed_twd": sum(i.get("one_time_twd") or 0 for i in cost_items
                                                           if i["status"] == "confirmed"),
                             "note": "只有客戶已確認的報價計入逐月現金流；基金／ETF 內扣費用已反映於淨報酬，不重複扣除。"},
            "annual_cost_note": "已知年成本＝已確認的客戶費用＋已報價並計入的保費；不含銀行收益。",
            "bank_revenue_estimate": {
                "fund_distribution_twd": round(funds * DEFAULT_ASSUMPTIONS["fund_fee_rate"]),
                "trust_fee_twd": round(fin_trusts * DEFAULT_ASSUMPTIONS["trust_fee_rate"]),
                "assumptions": {"fund_fee_rate": DEFAULT_ASSUMPTIONS["fund_fee_rate"],
                                "trust_fee_rate": DEFAULT_ASSUMPTIONS["trust_fee_rate"]},
                "note": "銀行收益或分潤估計（planning 引擎假設費率，非華南實際費率）；不是客戶成本，"
                        "不進入客戶現金流，也不是最佳化目標。信託管理費同時是客戶成本，客戶端以報價為準。"},
            "turnover_twd": sum(m["amount_twd"] for m in s["asset_allocation"]["moves"])}


def check_set(s: dict, case: dict, ctx: dict, metrics: dict) -> list:
    rules, cl, P, needs = ctx["rules"], ctx["rules"]["asset_classes"], ctx["P"], ctx["needs"]
    out = []

    def add(code, kind, ok, detail, **kw):
        out.append({"code": code, "type": kind, "ok": bool(ok), "detail": detail, **kw})

    hs = s["asset_allocation"]["holdings"]
    hmap = {h["holding_id"]: h for h in hs}
    ems = s["asset_allocation"]["earmarks"]
    trusts = s["trust_structure"]["trusts"]
    before = sum(a["amount_twd"] for a in case["assets"])
    after = sum(h["amount_twd"] for h in hs)
    trust_over = [t["trust_id"] for t in trusts if t["amount_twd"] is not None
                  and t["amount_twd"] > sum(f["amount_twd"] for f in t["funded_from"])]
    add("conservation", "hard", before == after and not trust_over,
        f"配置前 {before:,}、配置後 {after:,}；信託金額超過其底層資產：{trust_over or '無'}")
    reuse = []
    for hid, h in hmap.items():
        e_sum = sum(f["amount_twd"] for e in ems for f in e["funded_by"] if f["holding_id"] == hid)
        t_sum = sum(f["amount_twd"] for t in trusts if t["status"] in ACTIVE_TRUST for f in t["funded_from"]
                    if f["holding_id"] == hid)
        if e_sum > h["amount_twd"]:
            reuse.append(f"{hid} 被多個目標指定 {e_sum:,} > {h['amount_twd']:,}")
        if t_sum > h["amount_twd"]:
            reuse.append(f"{hid} 被多個信託指定 {t_sum:,} > {h['amount_twd']:,}")
    missing_ref = [f["holding_id"] for e in ems for f in e["funded_by"] if f["holding_id"] not in hmap] + \
                  [f["holding_id"] for t in trusts for f in t["funded_from"] if f["holding_id"] not in hmap]
    add("cross_goal_reuse", "hard", not reuse and not missing_ref,
        f"重複指定：{reuse or '無'}；指向不存在的資產：{missing_ref or '無'}")
    bad_owner = [t["trust_id"] for t in trusts for f in t["funded_from"]
                 if f["holding_id"] in hmap and hmap[f["holding_id"]]["owner"] not in t["settlor"]]
    add("ownership", "hard", not bad_owner, f"委託人不是資產所有權人的信託：{bad_owner or '無'}")
    tax_res = sum(e["amount_twd"] for e in ems if e["purpose"] in ("estate_tax", "asset_protection"))
    # month by month for 12 months: usable-by-month (maturity aware) >= cumulative need to that month;
    # money earmarked for care / education may pay only those goals' own needs
    rows = metrics["liquidity_by_month"]
    worst = max(rows, key=lambda r: r["shortfall_twd"]) if rows else {"month": None, "shortfall_twd": 0,
                                                                       "usable_twd": 0, "cumulative_need_twd": 0}
    add("liquidity_committed_12m", "hard", worst["shortfall_twd"] == 0,
        f"逐月檢核前 12 個月：各月可動用、未指定其他用途的低風險資產（依到期月份、折減；照護與教育專款只付其本身需求）"
        f"須 ≥ 該月累積淨需求。" + (f"最緊的是第 {worst['month']} 個月：可動用 {worst['usable_twd']:,}，"
                                 f"累積需求 {worst['cumulative_need_twd']:,}。" if worst["shortfall_twd"] else
                                 f"12 個月累積需求最高點 {needs['hard_liquidity_twd']:,}，各月皆足夠。"),
        shortfall_twd=worst["shortfall_twd"], restrictions=metrics["liquidity_restrictions"])
    bad = [h["holding_id"] for h in hs if h["new"] and cl[h["class"]]["kyc_required"]
           and not (ctx["kyc_ok"] and cl[h["class"]]["risk"] <= ctx["tolerance"])]
    add("suitability_kyc", "hard", not bad, f"未通過適合度的新申購：{bad or '無'}")
    blocked = []
    for m in _clients(case):
        status = "frozen" if m in ctx["frozen_owners"] else _capacity(case, m)
        if status not in ("frozen", "unknown"):
            continue
        why = (tax_risk.check_action("new_fund_purchase", True)["reason"] if status == "frozen"
               else "意思能力狀態未知，確認前不可執行")
        for mv in s["asset_allocation"]["moves"]:
            if mv["owner"] == m:
                blocked.append(f"{mv['from']}→{mv['to_class']}（{why}）")
        for p in s["insurance_coverage"]["new_proposals"]:
            if p["insured"] == m and p["counted"]:
                blocked.append(f"{p['proposal_id']}（{why}）")
        for t in trusts:
            if m in t["settlor"] and t["status"] in ACTIVE_TRUST + ("requires_capacity_confirmation",):
                blocked.append(f"{t['trust_id']}（{why}）")
    add("capacity", "hard", not blocked, f"意思能力有疑義或未知者的新指示：{blocked or '無'}")
    pref = _trust_pref(case)
    new_trusts = [t["trust_id"] for t in trusts if t["status"] != "cannot_be_signed_by_settlor"]
    add("trust_preference", "hard", not (pref == "no" and new_trusts),
        f"客戶信託意願 {pref}；需新成立的信託：{new_trusts or '無'}")
    bad_ins = [p["proposal_id"] for p in s["insurance_coverage"]["new_proposals"]
               if p["counted"] and not (p["eligibility"] == "underwritten" and p["willingness"] == "yes"
                                        and p["premium_annual_twd"] and p["sum_assured_twd"] and p["premium_years"])]
    add("insurance_eligibility", "hard", not bad_ins, f"未完成核保、報價或意願確認卻計入的新保單：{bad_ins or '無'}")
    keep = (case.get("preferences") or {}).get("keep_home")
    moved_home = [m["from"] for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"]
    add("keep_home", "hard", not (keep and moved_home), f"動用自用住宅：{moved_home or '無'}")
    names = _catalog_names()
    fake = [x for x in [t.get("catalog_match") for t in trusts] +
            [a["action"] for a in s["estate_planning"]["actions"] if a["type"] == "service"] if x and x not in names]
    add("catalog_only", "hard", not fake, f"不在華南產品清單中的具名商品：{fake or '無'}")
    missing = []
    for gl in case.get("goals", []):
        if gl.get("flexibility") != "hard":
            continue
        if gl["type"] == "care_reserve":
            need = needs["care"]["reserve_twd"]
        elif gl["type"] == "education":
            need = next(e["pv_today_twd"] for e in needs["education"] if e["goal_id"] == gl["id"])
        elif gl["type"] == "asset_protection":
            need = gl.get("amount_twd") or 0
        else:
            continue
        got = sum(e["amount_twd"] for e in ems if e["goal_id"] == gl["id"])
        if need > 0 and got < need:
            missing.append(f"{gl.get('label', gl['id'])}：需 {need:,}，已指定 {got:,}")
    if metrics["plan_success_prob"] < P["min_plan_success"]:
        dm = metrics["deterministic"]["depleted_month"]
        missing.append(f"逐月現金流蒙地卡羅成功率僅 {metrics['plan_success_prob']:.0%}"
                       + (f"；確定性試算於第 {dm} 個月耗盡" if dm else ""))
    add("hard_goals_funded", "hard", not missing, "；".join(missing) or "硬性目標皆已指定資金來源")
    fin = sum(h["amount_twd"] for h in hs if cl[h["class"]]["mc_bucket"] is not None)
    req = sum(e["required_twd"] for e in ems)
    add("resources_sufficient", "hard", req <= fin, f"指定需求合計 {req:,}；金融資產 {fin:,}",
        shortfall_twd=max(req - fin, 0))
    # soft
    em_months = P["emergency_months"]
    add("emergency_months", "soft", (metrics["liquidity_months"] or 0) >= em_months,
        f"未指定用途、12 個月內可變現的低風險資金可支應 {metrics['liquidity_months']} 個月（參考 {em_months} 個月，講義 P.14、P.16）")
    b = needs["timeline"]["buckets"]
    low_all = sum(h["amount_twd"] for h in hs if h["class"] in LOW_RISK_ORDER) - tax_res
    near = b["y1"] + b["y2_5"]
    add("horizon_matching_5y", "soft", low_all >= near,
        f"低風險資產（扣除稅源與資產保護專款）{low_all:,}；未來 5 年確定支出、退休、教育與照護需求 {near:,}（講義 P.16）")
    ages = [_age(case, m) for m in _clients(case) if _age(case, m) is not None]
    if rules["parameters"]["equity_share_rule"]["enabled"] and ages and metrics["equity_share"] is not None:
        guide = max(100 - max(ages), 0) / 100
        add("equity_share_guide", "soft", abs(metrics["equity_share"] - guide) <= 0.15,
            f"股票類比重 {metrics['equity_share']:.0%}；100－年齡參考 {guide:.0%}（講義 P.15，僅供參考）")
    top = max(metrics["class_shares"].items(), key=lambda kv: kv[1], default=(None, 0))
    add("concentration", "soft", top[1] <= P["max_class_concentration"],
        f"最大類別 {top[0]} 占 {top[1]:.0%}（模型假設上限 {P['max_class_concentration']:.0%}）")
    add("success_target", "soft", metrics["plan_success_prob"] >= P["success_target"],
        f"逐月現金流成功率 {metrics['plan_success_prob']:.0%}（目標 {P['success_target']:.0%}）")
    add("fixed_monthly_stress", "soft", metrics["fixed_stress_success_prob"] >= P["success_target"],
        f"固定月額壓力測試成功率 {metrics['fixed_stress_success_prob']:.0%}（非逐月情境）")
    unk = []
    if [t for t in trusts if t["status"] == "pending_client_consent"]:
        unk.append(f"信託意願（{pref}）")
    if s["insurance_coverage"]["new_proposals"] and (case.get("preferences") or {}).get("insurance_willingness") != "yes":
        unk.append("投保意願")
    add("willingness_unknown", "soft", not unk, f"待確認：{unk or '無'}")
    assumed = [m for m in _clients(case) if m not in ctx["frozen_owners"]
               and ((case.get("capacity") or {}).get(m) or {}).get("basis") == "not_stated_assumed"]
    add("capacity_unconfirmed", "soft", not assumed, f"意思能力為假設：{assumed or '無'}")
    unprotected = [gl["id"] for gl in _goals(case, "asset_protection") + _goals(case, "education")
                   if not any(t.get("goal_id") == gl["id"] and t["status"] in ACTIVE_TRUST for t in trusts)]
    add("asset_protection_unmet", "soft", not (s["direction"] in ("C", "E") and unprotected),
        f"未以信託保護的目標：{unprotected or '無'}" + ("（客戶拒絕信託）" if pref == "no" else ""))
    add("cost_incomplete", "soft", metrics["cost_complete"], f"未知成本：{metrics['cost_unknown_items'] or '無'}")
    cov = needs["care"].get("coverage")
    if cov:
        add("care_scenario_complete", "soft", cov["status"] == "complete", cov["note"])
    cg = metrics["care_growth_stress"]
    if cg["rate"] is not None:
        add("care_growth_stress", "soft", cg["success_prob"] >= P["success_target"],
            f"照護費年成長 {cg['rate']:.1%} 壓力測試成功率 {cg['success_prob']:.0%}（保險與公共給付不加成長）")
    return out


# ---------------------------------------------------------------- orchestration
def _context(case, scenario_id, params, care_funding=None):
    rules = load_rules()
    P = {k: v["default"] for k, v in rules["parameters"].items()}
    P.update(params or {})
    if care_funding is not None:
        scenario_id = _apply_care_funding(case, care_funding, scenario_id, params, P)
    needs = assess_needs(case, scenario_id=scenario_id, params=P, care_funding=care_funding)
    rp = case.get("risk_profile") or {}
    frozen = {m for m, c in (case.get("capacity") or {}).items() if c.get("status") in FROZEN_STATUSES}
    if needs["care"].get("capacity_now") in FROZEN_STATUSES and needs["care"].get("member"):
        frozen.add(needs["care"]["member"])
    return {"rules": rules, "P": P, "needs": needs, "kyc_ok": bool(rp.get("kyc_verified") and rp.get("tolerance")),
            "tolerance": rp.get("tolerance") or 0, "frozen_owners": sorted(frozen)}


FIXES = {
    "liquidity_committed_12m": lambda o, c: o.update(extra_liquidity=o["extra_liquidity"] + c.get("shortfall_twd", 0)),
    "suitability_kyc": lambda o, c: o.update(allow_kyc_products=False),
    "insurance_eligibility": lambda o, c: o.update(allow_new_insurance=False),
}


def plan_product_sets(case: dict, *, scenario_id: str | None = None, directions=DIRECTIONS,
                      params: dict | None = None, care_funding: dict | None = None) -> dict:
    """Agent tool: generate candidate sets, check constraints, replan, compare and explain.
    care_funding: optional care_pipeline.CareFundingResult (detailed mode); omitted = unchanged behaviour."""
    validate_case(case)
    issues = detect_data_issues(case)
    ctx = _context(case, scenario_id, params, care_funding)
    results = []
    for d in directions:
        if d not in DIRECTIONS:
            raise ValueError(f"unknown direction {d}")
        opts = {"allow_kyc_products": True, "allow_new_insurance": True, "extra_liquidity": 0}
        history = []
        for attempt in range(ctx["P"]["max_replans"] + 1):
            s = _generate(case, ctx, d, opts)
            m = evaluate_set(s, case, ctx)
            chk = check_set(s, case, ctx, m)
            fails = [c for c in chk if c["type"] == "hard" and not c["ok"]]
            history.append({"attempt": attempt + 1, "hard_failures": [c["code"] for c in fails], "options": dict(opts)})
            fixable = [c for c in fails if c["code"] in FIXES]
            if d == "A" or not fails or not fixable:  # Set A never trades, so there is nothing to re-plan
                break
            for c in fixable:
                FIXES[c["code"]](opts, c)
        s.update(metrics=m, checks=chk, replanning=history, status="feasible" if not fails else "infeasible",
                 conflicts=[{"code": c["code"], "detail": c["detail"]} for c in fails])
        s["set_id"] = d
        results.append(s)
    comparison = compare_sets(results, ctx)
    base = next((s for s in results if s["set_id"] == "A"), None)
    for s in results:
        s["explanation"] = _explain(s, base)
    feasible = [s["set_id"] for s in results if s["status"] == "feasible"]
    out = {"module_version": MODULE_VERSION, "case_id": case.get("case_id"),
           "scenario": {k: v for k, v in ctx["needs"]["care"].items() if k != "monthly_net_cash_need_twd"},
           "data_issues": issues, "needs": ctx["needs"], "frozen_owners": ctx["frozen_owners"],
           "sets": results, "comparison": comparison, "feasible_sets": feasible,
           "candidates": [r["set_id"] for r in comparison["table"] if r["status"] == "feasible" and not r["dominated_by"]],
           "outcome": "feasible_sets_available" if feasible else "no_feasible_set",
           "no_solution_reason": None if feasible else _conflict_summary(results),
           "human_review_required": ctx["rules"]["constraints"]["human_review"] +
                                    [i["detail"] for i in issues if i["severity"] in ("requires_confirmation", "human_review")],
           "warnings": ["本結果為規劃比較，不是商品推薦；最終方案由理專人工審核。",
                        "Set A–E 是方向，實際組合依客戶資料生成；銀行收益不是最佳化目標。",
                        "plan_success_prob 為逐月現金流蒙地卡羅；fixed_stress_success_prob 為固定月額壓力測試，兩者不可混用。",
                        "weighted_risk 為模型風險分數，不是商品 RR 等級。",
                        "講義為教學資料；稅務與信託案例不可直接視為通用規則。"] +
                       (["照護情境為模擬假設，非講義原始資料。"] if ctx["needs"]["care"].get("not_in_handout") else []) +
                       ([ctx["needs"]["care"]["coverage"]["note"]]
                        if (ctx["needs"]["care"].get("coverage") or {}).get("status") == "incomplete_requires_confirmation"
                        else []),
           "care_scenario_status": (ctx["needs"]["care"].get("coverage") or {}).get("status", "no_scenario"),
           "sources": ctx["rules"]["sources"]}
    json.dumps(out)
    return out


def compare_sets(sets: list, ctx: dict) -> dict:
    keys = ctx["rules"]["constraints"]["objectives"]
    table = [{"set_id": s["set_id"], "label": s["label"], "status": s["status"], "is_baseline": s["is_baseline"],
              **{k: s["metrics"].get(k) for k in keys}, "cost_complete": s["metrics"]["cost_complete"],
              "hard_failures": [c["code"] for c in s["checks"] if c["type"] == "hard" and not c["ok"]],
              "soft_warnings": [c["code"] for c in s["checks"] if c["type"] == "soft" and not c["ok"]]} for s in sets]
    cand = [r for r in table if r["status"] == "feasible"]
    better = {"plan_success_prob": 1, "fixed_stress_success_prob": 1, "care_growth_stress_success_prob": 1, "liquidity_months": 1, "goal_protection": 1,
              "estate_tax_liquidity_coverage": 1, "weighted_risk": -1, "annual_cost_known_twd": -1, "turnover_twd": -1}

    def dominates(a, b):
        if not (a["cost_complete"] and b["cost_complete"]):  # unknown cost: dominance cannot be claimed
            return False
        ge = all((a[k] or 0) * better[k] >= (b[k] or 0) * better[k] for k in keys)
        gt = any((a[k] or 0) * better[k] > (b[k] or 0) * better[k] for k in keys)
        return ge and gt
    for r in table:
        r["dominated_by"] = [o["set_id"] for o in cand if o is not r and r["status"] == "feasible" and dominates(o, r)]
    rng = {k: (min((r[k] or 0) for r in table), max((r[k] or 0) for r in table)) for k in keys}
    for r, s in zip(table, sets):
        w = ctx["rules"]["directions"][s["set_id"]]["weights"]
        sc = 0.0
        for k, wt in w.items():
            lo, hi = rng[k]
            sc += wt * (0.5 if hi == lo else ((r[k] or 0) - lo) / (hi - lo))
        r["direction_score"] = round(sc, 3) if w else None
    return {"table": table, "objectives": keys,
            "note": "Set A 與其他方案一樣判斷可行性，可以是唯一可行方案。dominated_by 只在可行方案之間比較；"
                    "任一方成本不完整時不宣稱支配。direction_score 只在該方向自己的權重下有意義，不跨方向排名。"}


def _explain(s, base):
    m = s["metrics"]
    lines = []
    for mv in s["asset_allocation"]["moves"][:6]:
        lines.append(f"{mv['from']} 移轉 {mv['amount_twd']:,} 元至 {mv['to_class']}：{mv['reason']}")
    for e in s["asset_allocation"]["earmarks"]:
        lines.append(f"{e['goal_id']} 指定 {e['amount_twd']:,} / 需求 {e['required_twd']:,}（{e['vehicle']}）")
    for t in s["trust_structure"]["trusts"]:
        lines.append(f"{t['trust_id']}：{t['type']}，狀態 {t['status']}")
    if base and s is not base:
        b = base["metrics"]
        for k, lab in (("plan_success_prob", "逐月現金流成功率"), ("liquidity_months", "可用流動月數"),
                       ("weighted_risk", "加權模型風險"), ("estate_tax_liquidity_coverage", "稅源覆蓋率"),
                       ("annual_cost_known_twd", "已知年成本")):
            if m.get(k) != b.get(k):
                lines.append(f"取捨：{lab} 由 {b.get(k)} 變為 {m.get(k)}（相對 Set A）")
    if not m["cost_complete"]:
        lines.append(f"成本不完整：{'、'.join(m['cost_unknown_items'])}")
    for c in s["checks"]:
        if not c["ok"]:
            lines.append(f"{'未通過硬性限制' if c['type'] == 'hard' else '提醒'}［{c['code']}］：{c['detail']}")
    return lines


def _conflict_summary(sets):
    codes = {}
    for s in sets:
        for c in s["conflicts"]:
            codes.setdefault(c["code"], []).append(s["set_id"])
    return {"conflicting_constraints": codes,
            "message": "所有候選方案（含不購買新商品的 Set A）在重新規劃後仍違反硬性限制；請調整目標金額、期限或限制條件，"
                       "或補充資料（例如 KYC、核保與報價、意思能力確認、資產到期日）。"}


# ---------------------------------------------------------------- agent tools
TOOL_SPECS = [
    {"toolSpec": {"name": "product_sets_plan",
                  "description": "依客戶資料生成 Set A–E 候選金融產品組合（資產配置、保險保障、信託架構、傳承稅源四層），"
                                 "以逐月現金流（含 STEP 3 照護）規劃至目標終點，檢查硬性與軟性限制、不符時重新規劃、比較取捨；"
                                 "Set A（不購買新商品）同樣判斷可行性；若無可行方案回報限制衝突。不推薦單一商品。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "case": {"type": "object", "description": "客戶規劃案例（格式見 README_product_sets.md）；或用 case_id"},
                      "case_id": {"type": "string", "enum": list(CASES)},
                      "scenario_id": {"type": "string", "description": "simulation_overlays 中的照護模擬情境 id"},
                      "directions": {"type": "array", "items": {"type": "string", "enum": list(DIRECTIONS)}},
                      "params": {"type": "object", "description": "覆寫參數，例如 emergency_months、plan_end_age"}}}}}},
    {"toolSpec": {"name": "product_sets_data_issues",
                  "description": "檢查客戶資料的矛盾數字、合計不符、單一來源與缺漏（KYC、到期日、保單、核保、信託與投保意願、意思能力），回傳需確認事項。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "case": {"type": "object"}, "case_id": {"type": "string", "enum": list(CASES)}}}}}},
]


def dispatch(name: str, args: dict) -> dict:
    try:
        case = args.get("case") or load_case(args.get("case_id", "zhang_handout_2026"))
        if name == "product_sets_plan":
            return plan_product_sets(case, scenario_id=args.get("scenario_id"),
                                     directions=tuple(args.get("directions") or DIRECTIONS), params=args.get("params"))
        if name == "product_sets_data_issues":
            return {"issues": detect_data_issues(case)}
        return {"error": f"unknown tool {name}"}
    except (KeyError, ValueError, TypeError, OSError, StopIteration) as e:
        return {"error": str(e), "tool": name}
