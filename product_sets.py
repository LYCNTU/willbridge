"""STEP 4 MVP: Financial Product Set generation, constraint checking, comparison and replanning.

A Financial Product Set has four layers that must not be double counted:
    asset_allocation    underlying holdings after the plan (the only place money is counted)
    insurance_coverage  existing policies (STEP 3 status) and new-policy proposals
    trust_structure     legal wrappers that point at holdings (never extra wealth)
    estate_planning     estate-tax estimates and the liquidity sources earmarked for them

Five candidate directions (A baseline / B liquidity / C care / D preservation / E legacy) are
generated from the client's data, checked against hard and soft constraints, re-planned when
a hard constraint fails, and compared on objectives. If no plan satisfies the hard
constraints the result says so and lists the conflicting constraints.

Reuses (does not re-implement):
    planning.simulate_trust / care_fund_requirement / DEFAULT_ASSUMPTIONS   (Monte Carlo, PV)
    estate.estimate_estate_tax / liquidity_check, models.Client             (estate tax)
    tax_risk.check_action / lint_policies                                   (capacity, tax flags)
    insurance_analysis.analyze_coverage_gap                                 (STEP 3 monthly cash flow)
All amounts are integer TWD. Rules of thumb from the training handout are soft and adjustable.
"""
from __future__ import annotations

import copy
import json
import math
from datetime import date
from pathlib import Path

from . import estate, tax_risk
from . import insurance_analysis as ins
from .models import Asset, Client, Family, Policy, Wishes
from .planning import DEFAULT_ASSUMPTIONS, care_fund_requirement, simulate_trust

ROOT = Path(__file__).resolve().parent.parent / "data"
RULES = ROOT / "product_set_rules.json"
CATALOG = ROOT / "hn_products.json"
CASES = {"zhang_handout_2026": ROOT / "case_zhang_handout.json"}
MODULE_VERSION = "product_sets/0.1 (2026-12-02)"
DIRECTIONS = ("A", "B", "C", "D", "E")
RISKY_ORDER = ("stock", "equity_etf", "equity_fund", "balanced_fund")  # sold first when de-risking
LOW_RISK_ORDER = ("demand_deposit", "time_deposit", "fx_deposit", "government_bond", "bond", "bond_fund")
FROZEN_STATUSES = ("questioned", "incapacitated")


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


# ---------------------------------------------------------------- validation & data issues
def _int(v, name, minimum=0):
    if type(v) is not int or v < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return v


def validate_case(case: dict) -> None:
    if not isinstance(case, dict):
        raise ValueError("case must be an object")
    classes = load_rules()["asset_classes"]
    ids = set()
    members = {m.get("id") for m in case.get("members", [])}
    for i, a in enumerate(case.get("assets") or []):
        if a.get("id") in ids or not a.get("id"):
            raise ValueError(f"assets[{i}].id must be unique")
        ids.add(a["id"])
        if a.get("class") not in classes:
            raise ValueError(f"assets[{i}].class unknown: {a.get('class')}")
        if a.get("owner") not in members:
            raise ValueError(f"assets[{i}].owner must be a member id")
        _int(a.get("amount_twd"), f"assets[{i}].amount_twd")
        if a.get("amount_ccy") is not None and a.get("fx_to_twd") is not None:
            if round(a["amount_ccy"] * a["fx_to_twd"]) != a["amount_twd"]:
                raise ValueError(f"assets[{i}]: amount_ccy × fx_to_twd ≠ amount_twd")
    for key in ("income_annual", "expenses_annual"):
        for i, x in enumerate(case.get(key) or []):
            if "reported_values" in x:
                if not x["reported_values"]:
                    raise ValueError(f"{key}[{i}].reported_values empty")
                for r in x["reported_values"]:
                    _int(r.get("amount_twd"), f"{key}[{i}].reported_values.amount_twd")
            else:
                _int(x.get("amount_twd"), f"{key}[{i}].amount_twd")
    rp = case.get("risk_profile") or {}
    t = rp.get("tolerance")
    if t is not None and (type(t) is not int or not 1 <= t <= 5):
        raise ValueError("risk_profile.tolerance must be 1-5 or null")
    for m, c in (case.get("capacity") or {}).items():
        if c.get("status") not in ("capable", "questioned", "incapacitated", "unknown"):
            raise ValueError(f"capacity.{m}.status invalid")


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
    if not case.get("existing_policies"):
        issues.append({"code": "policy_details_missing", "severity": "requires_confirmation", "field": "existing_policies",
                       "detail": case.get("existing_policies_note", "未提供既有保單明細"),
                       "action": "取得保單條款後以 STEP 3 分析；目前不計任何保險給付"})
    for m, e in (case.get("insurance_eligibility") or {}).items():
        if e.get("status") != "confirmed":
            issues.append({"code": "insurability_unknown", "severity": "blocks_counting_new_insurance", "field": f"insurance_eligibility.{m}",
                           "detail": f"{m} 新投保資格未經核保確認", "action": "新保單只能列為待核保選項"})
    if (case.get("preferences") or {}).get("insurance_willingness") != "yes":
        issues.append({"code": "insurance_willingness_unconfirmed", "severity": "requires_confirmation", "field": "preferences",
                       "detail": "客戶投保意願未確認", "action": "確認意願後才可把新保單列入方案"})
    if (case.get("preferences") or {}).get("keep_home") is None:
        issues.append({"code": "keep_home_unknown", "severity": "info", "field": "preferences.keep_home",
                       "detail": "未確認是否保留自用住宅；本模組不動用自用住宅", "action": "確認客戶意願"})
    if case.get("real_estate_taxable_value") == "unknown":
        issues.append({"code": "taxable_value_unknown", "severity": "requires_verification", "field": "assets.real_estate",
                       "detail": "不動產課稅價值（公告現值／評定現值）未提供，遺產稅以市價保守估算", "action": "會計師核算"})
    for m, c in (case.get("capacity") or {}).items():
        if c.get("basis") == "not_stated_assumed":
            issues.append({"code": "capacity_assumed", "severity": "info", "field": f"capacity.{m}",
                           "detail": f"{m} 的健康與意思能力講義未載明，假設為清醒", "action": "理專確認"})
    for g in case.get("goals", []):
        if g.get("type") == "compliance_question":
            issues.append({"code": "compliance_question", "severity": "human_review", "field": f"goals.{g['id']}",
                           "detail": g["label"], "action": "交由法遵／稅務人員評估，本模組不提供結論"})
    return issues


# ---------------------------------------------------------------- needs
def _age(case, member):
    return next((m.get("age") for m in case["members"] if m["id"] == member), None)


def _clients(case):
    return [m["id"] for m in case["members"] if m.get("role") in ("client", "client_spouse")]


def assess_needs(case: dict, *, scenario_id: str | None = None, params: dict | None = None) -> dict:
    """Deterministic needs: liquidity, emergency, retirement, education, care reserve (STEP 3)."""
    rules = load_rules()
    P = {k: v["default"] for k, v in rules["parameters"].items()}
    P.update(params or {})
    A = case.get("assumptions") or {}
    infl = A.get("inflation", DEFAULT_ASSUMPTIONS["care_inflation"])
    rate = (DEFAULT_ASSUMPTIONS["fund_return"] + DEFAULT_ASSUMPTIONS["cash_return"]) / 2  # same blend as planning.plan
    expenses = sum(_expense_value(e) for e in case.get("expenses_annual", []))
    monthly_expense = expenses // 12
    reliable = sum(x["amount_twd"] for x in case.get("income_annual", []) if x.get("reliable"))
    out = {"annual_expense_twd": expenses, "monthly_expense_twd": monthly_expense,
           "reliable_income_12m_twd": reliable, "parameters": P, "assumption_notes": []}
    out["emergency_reserve_twd"] = P["emergency_months"] * monthly_expense
    out["committed_gap_12m_twd"] = max(expenses - reliable, 0)
    # retirement (goal amount assumed to be today's value; rent continuing after retirement is netted)
    ret = next((g for g in case.get("goals", []) if g["type"] == "retirement_income"), None)
    rent = sum(x["amount_twd"] for x in case.get("income_annual", []) if x.get("continues_after_retirement"))
    if ret:
        ages = [_age(case, m) for m in _clients(case)]
        yrs_to = max(ret["start_age"] - min(a for a in ages if a is not None), 0)
        net_annual = max(ret["annual_twd"] - rent, 0)
        at_ret = care_fund_requirement(net_annual / 12 * (1 + infl) ** yrs_to, ret["years"], infl, rate)
        out["retirement"] = {"annual_goal_twd": ret["annual_twd"], "continuing_income_twd": rent,
                             "net_annual_twd": net_annual, "monthly_net_twd": net_annual // 12,
                             "years_to_retirement": yrs_to, "years": ret["years"],
                             "pv_today_twd": round(at_ret / (1 + rate) ** yrs_to)}
        out["assumption_notes"].append("退休目標 500 萬視為今日幣值；退休後租金收入持續並扣抵（需確認）。")
    # education
    edu = next((g for g in case.get("goals", []) if g["type"] == "education"), None)
    if edu:
        e = next(x for x in case["expenses_annual"] if x["id"] == edu["annual_from_expense"])
        annual = _expense_value(e)
        years = max(edu["until_age"] - (_age(case, edu["beneficiary"]) or 0), 0)
        out["education"] = {"annual_twd": annual, "years": years, "conflict": "reported_values" in e,
                            "pv_today_twd": care_fund_requirement(annual / 12, years, infl, rate)}
    # care reserve from STEP 3 (time-aware funding gap of the care scenario)
    out["care"] = {"scenario_id": None, "reserve_twd": 0, "first_12m_twd": 0, "monthly_engine_input_twd": 0}
    if scenario_id:
        ov = next((o for o in case.get("simulation_overlays", []) if o["id"] == scenario_id), None)
        if ov is None:
            raise ValueError(f"unknown scenario {scenario_id}")
        g = ins.analyze_coverage_gap(case.get("existing_policies") or [], copy.deepcopy(ov["care_phases"]))
        base = g["baseline"]
        out["care"] = {"scenario_id": scenario_id, "label": ov["label"], "not_in_handout": ov.get("not_in_handout", False),
                       "member": ov.get("member"), "capacity_now": ov.get("capacity_now", "capable"),
                       "reserve_twd": base["funding_gap_twd"],
                       "reserve_with_potential_twd": g["with_potential"]["funding_gap_twd"],
                       "first_12m_twd": sum(r["net_cash_need_twd"] for r in base["monthly_cashflow"][:12]),
                       "monthly_net_cash_need_twd": [r["net_cash_need_twd"] for r in base["monthly_cashflow"]],
                       "funding_gap_ignoring_timing_twd": base["funding_gap_ignoring_timing_twd"],
                       "monthly_engine_input_twd": g["for_existing_engine"]["care_monthly"],
                       "step3_module": g["module_version"], "cost_basis": ov.get("cost_basis")}
    else:
        out["assumption_notes"].append("未指定照護模擬情境，照護準備金為 0；長照目標無法量化。")
    out["hard_liquidity_twd"] = out["committed_gap_12m_twd"] + out["care"]["first_12m_twd"]
    out["timeline"] = _timeline(out, infl)
    return out


BUCKETS = (("y1", 0, 1), ("y2_5", 1, 5), ("y6_20", 5, 20), ("y21_plus", 20, 25))  # handout P.16 horizons


def _timeline(needs, infl, horizon=25):
    """Year-by-year nominal needs: care from the STEP 3 monthly series (not an average), retirement
    from its start year, education while it lasts; grouped into the handout's time buckets."""
    care_m = needs["care"].get("monthly_net_cash_need_twd") or []
    rows = []
    ret, edu = needs.get("retirement"), needs.get("education")
    for y in range(horizon):
        care = sum(care_m[12 * y:12 * y + 12])
        r = 0
        if ret and ret["years_to_retirement"] <= y < ret["years_to_retirement"] + ret["years"]:
            r = round(ret["net_annual_twd"] * (1 + infl) ** y)
        e = round(edu["annual_twd"] * (1 + infl) ** y) if edu and y < edu["years"] else 0
        rows.append({"year": y + 1, "care_twd": care, "retirement_twd": r, "education_twd": e, "total_twd": care + r + e})
    buckets = {k: sum(x["total_twd"] for x in rows[a:b]) for k, a, b in BUCKETS}
    return {"years": rows, "buckets": buckets,
            "note": "照護取自 STEP 3 baseline 逐月淨現金需求（未另加通膨）；退休與教育以通膨調整；"
                    "退休超過 25 年引擎期間的部分未列入。"}


# ---------------------------------------------------------------- estate
_KIND = {"demand_deposit": "deposit", "time_deposit": "deposit", "fx_deposit": "deposit", "bond": "foreign_bond",
         "government_bond": "government_bond", "bond_fund": "fund", "balanced_fund": "fund", "equity_fund": "fund",
         "equity_etf": "fund", "stock": "stock", "real_estate_invest": "real_estate", "real_estate_self": "real_estate"}


def _descendant_heirs(case):
    # children alive + grandchild by representation (requires verification)
    return sum(1 for m in case["members"] if m.get("role") in ("heir",) or m["id"] == "grandson")


def estate_snapshot(case: dict, holdings: list, new_policies: list) -> list:
    """Per client spouse, estimated estate tax (existing engine) assuming death on as_of."""
    as_of = date.fromisoformat(case["as_of"])
    out = []
    for m in _clients(case):
        assets = [Asset(h["holding_id"], h["label"], _KIND.get(h["class"], h["class"]), h["amount_twd"], h["amount_twd"])
                  for h in holdings if h["owner"] == m]
        pols = [Policy(p["proposal_id"], p["label"], p["sum_assured_twd"], 0, False, case["as_of"], _age(case, m) or 0,
                       False, False, ["heirs"]) for p in new_policies
            if p["insured"] == m and p["counted"] and p["purpose"] == "estate_tax" and p["sum_assured_twd"]]
        c = Client(m, m, Family(spouse=True, children=_descendant_heirs(case)), assets, 0, pols, [],
                   Wishes(0, None, None))
        r = estate.estimate_estate_tax(c, as_of)
        liq = estate.liquidity_check(c, r.tax)
        lint = tax_risk.lint_policies(c, as_of) if pols else []
        out.append({"member": m, "gross_estate_twd": r.gross_estate, "estimated_tax_twd": r.tax,
                    "insurance_to_heirs_twd": liq["insurance_cash_to_heirs"], "gap_after_insurance_twd": liq["gap"],
                    "new_policy_tax_flags": lint, "notes": r.notes + [
                        "不動產以市價估算（課稅價值未提供），稅額為保守上限。",
                        "直系血親卑親屬扣除額人數含代位繼承之孫子，需確認。",
                        "自益信託財產於死亡時仍屬遺產，不減少遺產稅。"]})
    return out


# ---------------------------------------------------------------- set construction helpers
def _holdings(case):
    cl = load_rules()["asset_classes"]
    return [{"holding_id": a["id"], "source_asset_id": a["id"], "owner": a["owner"], "class": a["class"],
             "label": a.get("label", cl[a["class"]]["label"]), "currency": a.get("currency"),
             "amount_twd": a["amount_twd"], "new": False} for a in case["assets"]]


class _Builder:
    def __init__(self, case, ctx, direction, opts):
        self.case, self.ctx, self.dir, self.opts = case, ctx, direction, opts
        self.rules = ctx["rules"]
        self.cl = self.rules["asset_classes"]
        self.h = _holdings(case)
        self.moves, self.earmarks, self.trusts, self.new_policies, self.actions, self.notes = [], [], [], [], [], []

    # -- utilities
    def frozen(self, owner):
        return owner in self.opts["frozen_owners"]

    def dest_class(self):
        if self.opts["allow_kyc_products"] and self.ctx["kyc_ok"] and self.ctx["tolerance"] >= 2:
            return "bond_fund"
        return "time_deposit"

    def _dest(self, owner, cls):
        hid = f"new:{owner}:{cls}"
        h = next((x for x in self.h if x["holding_id"] == hid), None)
        if h is None:
            h = {"holding_id": hid, "source_asset_id": None, "owner": owner, "class": cls,
                 "label": f"新配置：{self.cl[cls]['label']}", "currency": "TWD", "amount_twd": 0, "new": True}
            self.h.append(h)
        return h

    def shift(self, amount, owners, to_class, reason):
        """Sell risky holdings (highest risk first) into to_class, keeping the same owner."""
        left = amount
        for cls in RISKY_ORDER:
            for h in sorted([x for x in self.h if x["class"] == cls and x["owner"] in owners
                             and not self.frozen(x["owner"]) and x["amount_twd"] > 0], key=lambda x: -x["amount_twd"]):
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

    def earmark(self, goal_id, amount, vehicle, owners, *, shift_if_short=True, trust=None):
        """Reserve low-risk holdings for a goal; shift risky assets first if needed and allowed."""
        if amount <= 0:
            return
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
        e = {"goal_id": goal_id, "required_twd": amount, "amount_twd": amount - need, "vehicle": vehicle,
             "funded_by": funded, "fully_funded": need == 0}
        self.earmarks.append(e)
        if trust:
            settlors = sorted({self.owner_of(f["holding_id"]) for f in funded}) or owners
            frozen = [s for s in settlors if self.frozen(s)]
            self.trusts.append({"trust_id": f"T-{goal_id}", "type": trust["type"], "settlor": settlors,
                                "beneficiary": trust["beneficiary"], "amount_twd": e["amount_twd"],
                                "funded_from": funded, "catalog_match": trust.get("catalog"),
                                "payout": trust.get("payout"), "supervisor_recommended": True,
                                "status": "cannot_be_signed_by_settlor" if frozen else "proposal",
                                "note": "信託為管理與給付架構，金額已含在 asset_allocation，不另計資產。" + (
                                    "受益人非委託人（他益），成立時可能視為贈與（遺產及贈與稅法第5條之1，"
                                    "requires_verification），需會計師試算贈與稅。"
                                    if set(trust["beneficiary"]) - set(settlors) else "")})

    def owner_of(self, hid):
        return next(h["owner"] for h in self.h if h["holding_id"] == hid)

    def propose_policy(self, insured, purpose, sum_assured, label):
        elig = (self.case.get("insurance_eligibility") or {}).get(insured, {}).get("status")
        will = (self.case.get("preferences") or {}).get("insurance_willingness")
        counted = bool(self.opts["allow_new_insurance"] and elig == "confirmed" and will == "yes"
                       and not self.frozen(insured))
        self.new_policies.append({"proposal_id": f"NP-{insured}-{purpose}", "insured": insured, "owner": insured,
                                  "purpose": purpose, "label": label, "sum_assured_twd": sum_assured,
                                  "premium_annual_twd": None, "premium_status": "requires_quote",
                                  "payment": "periodic（講義 P.38 分期繳費原則）", "eligibility": elig or "unknown",
                                  "willingness": will, "counted": counted,
                                  "status": "counted" if counted else "pending_underwriting_or_willingness"})
        return counted


def _generate(case, ctx, direction, opts):
    b = _Builder(case, ctx, direction, opts)
    needs = ctx["needs"]
    clients = _clients(case)
    active = [m for m in clients if not b.frozen(m)] or clients
    if direction == "A":
        b.notes.append("基準方案：不移動資產、不新增商品；只呈現現況與既有保單。")
        return _assemble(b)
    care = needs["care"]["reserve_twd"]
    edu = needs.get("education", {}).get("pv_today_twd", 0)
    member = needs["care"].get("member")
    care_owner = [member] if member in clients else active
    if member in clients and b.frozen(member):
        # the person needing care cannot sign; his existing low-risk money may still pay his own care
        # (through a guardian), and the capable spouse may top up. No new trust is signed for him.
        care_owner = [member] + [m for m in active if m != member]
        b.notes.append(f"{member} 意思能力有疑義：照護準備金先用其既有低風險資金（需監護／輔助宣告程序），"
                       "不足部分由配偶資金支應（需配偶同意）；不替其簽立新信託或新指示。")
    if opts["extra_liquidity"] > 0:  # added by replanning after a liquidity failure
        left = b.shift(opts["extra_liquidity"], active, "time_deposit", "重新規劃：補足未來 12 個月確定支出所需流動性")
        b.notes.append(f"重新規劃：增加低風險資金 {opts['extra_liquidity'] - left:,} 元以滿足 12 個月流動性。")
    if care == 0 and direction in ("C", "D") and member is None:
        b.trusts.append({"trust_id": "T-ltc_trust", "type": "安養信託（自益）", "settlor": active, "beneficiary": active,
                         "amount_twd": None, "funded_from": [], "catalog_match": _catalog("安養信託"),
                         "payout": "金額待照護情境試算", "supervisor_recommended": True,
                         "status": "requires_care_scenario",
                         "note": "未選擇照護情境，無法量化；講義 P.65 費用區間僅供參考，不代入。"})
    if direction == "B":
        target = (needs["hard_liquidity_twd"] + needs["emergency_reserve_twd"]
                  + needs.get("retirement", {}).get("monthly_net_twd", 0) * ctx["P"]["liquidity_first_retirement_months"])
        short = target + care + edu - b.low_risk_free(active)
        if short > 0:
            b.shift(short, active, "time_deposit", "流動性優先：提高存款部位（講義 P.16 緊急預備金與短期目標以存款為主）")
        b.earmark("ltc_trust", care, "照護準備金專款（未設信託）", care_owner)
        b.earmark("grandson_education", edu, "教育金專款（未設信託）", active)
    elif direction == "C":
        b.earmark("ltc_trust", care, "安養信託", care_owner,
                  trust={"type": "安養信託（自益）", "beneficiary": care_owner, "catalog": _catalog("安養信託"),
                         "payout": "依約定支付照護機構、看護與醫療費用；信託監察人同意特別支出（講義 P.33–35、P.65）"})
        b.earmark("grandson_education", edu, "孫子教育專款", active,
                  trust={"type": "他益信託（孫子教育，講義 P.63 選項之一）", "beneficiary": ["grandson"],
                         "catalog": None, "payout": "定期支付學費及生活費至碩士畢業"})
        rental = [h for h in b.h if h["class"] == "real_estate_invest" and not b.frozen(h["owner"])]
        if rental and (case.get("preferences") or {}).get("trust_willingness") != "no":
            for h in rental:
                b.trusts.append({"trust_id": f"T-re-{h['holding_id']}", "type": "不動產信託（租金撥入安養信託）",
                                 "settlor": [h["owner"]], "beneficiary": [h["owner"]], "amount_twd": h["amount_twd"],
                                 "funded_from": [{"holding_id": h["holding_id"], "amount_twd": h["amount_twd"]}],
                                 "catalog_match": _catalog("以租養老"), "payout": "租金收入撥入安養信託",
                                 "supervisor_recommended": True, "status": "proposal",
                                 "note": "不動產仍是同一筆資產，信託只改變管理方式（講義 P.65）。"})
        for m in care_owner:
            b.propose_policy(m, "ltc", None, "長期照顧保險（保額與保費待核保報價）")
        b.notes.append("既有保單明細未提供；若有身故或失能給付，可評估保險金信託（講義 P.46–50）。")
    elif direction == "D":
        cap = ctx["P"]["preservation_max_risk"]
        risk, total = _weighted_risk(b.h, b.cl)
        if risk is not None and risk > cap:
            # amount to move from risk-4 assets to the destination class to reach the cap
            dest = b.dest_class()
            drop = b.cl["stock"]["risk"] - b.cl[dest]["risk"]
            need = math.ceil((risk - cap) * total / drop)
            left = b.shift(need, active, dest, f"資產保全：加權風險由 {risk:.2f} 降至 {cap} 以下")
            if left > 0:
                b.notes.append(f"資產保全目標未完全達成：尚有 {left:,} 元風險資產無法調整"
                               f"（持有人意思能力有疑義或無可調整部位）。")
        b.earmark("ltc_trust", care, "安養信託（防詐、專款專用）", care_owner,
                  trust={"type": "安養信託（自益）", "beneficiary": care_owner, "catalog": _catalog("安養信託"),
                         "payout": "專款專用、信託監察人把關（講義 P.34）"})
        b.earmark("grandson_education", edu, "孫子教育專款", active)
        name = _catalog("大額交易指定聯絡人")
        if name:
            b.actions.append({"action": name, "type": "service", "note": "未放入信託的帳戶設定大額交易通知"})
    elif direction == "E":
        b.earmark("ltc_trust", care, "照護準備金專款", care_owner)
        b.earmark("grandson_education", edu, "孫子教育：保險金信託或他益信託", active,
                  trust={"type": "他益信託或保險金信託（孫子為受益人，講義 P.63）", "beneficiary": ["grandson"],
                         "catalog": _catalog("保險金信託"), "payout": "定期支付學費與生活費；防止資金被挪用"})
        snap = estate_snapshot(case, b.h, [])
        for s in snap:  # first death: the surviving spouse's own liquid assets pay the heirs' tax
            survivor = [m for m in clients if m != s["member"]]
            counted = False
            if opts["allow_new_insurance"]:
                counted = b.propose_policy(s["member"], "estate_tax", s["gap_after_insurance_twd"],
                                           "終身壽險（稅源，保額待核保；講義 P.66）")
            if not counted and s["gap_after_insurance_twd"] > 0 and survivor and b.frozen(survivor[0]):
                b.notes.append(f"{s['member']} 先身故時，生存配偶 {survivor[0]} 意思能力有疑義，無法預先指定稅源；"
                               "須由法定程序或其他繼承人處理。")
            if not counted and s["gap_after_insurance_twd"] > 0 and survivor and not b.frozen(survivor[0]):
                b.earmark(f"estate_tax_{s['member']}", s["gap_after_insurance_twd"],
                          f"稅源預留：由生存配偶自有資金支應 {s['member']} 之遺產稅（需確認）", survivor)
        b.trusts.append({"trust_id": "T-daughter", "type": "女兒資產保護信託（自益或他益＋信託監察人，講義 P.64）",
                         "settlor": active, "beneficiary": ["daughter"], "amount_twd": None, "funded_from": [],
                         "catalog_match": _catalog("傳承信託"), "payout": "依約定給付；金額待客戶決定",
                         "supervisor_recommended": True, "status": "requires_client_input",
                         "note": "講義未提供金額；不計入資產配置。"})
        b.actions.append({"action": "逐年於贈與稅免稅額內贈與（講義 P.66）", "type": "estate_action",
                          "requires": ["本人意思能力", "會計師確認", "死亡前2年內贈與視為遺產（遺產及贈與稅法第15條）"],
                          "counted": False})
    return _assemble(b)


def _assemble(b):
    total = sum(h["amount_twd"] for h in b.h)
    return {"direction": b.dir, "label": b.rules["directions"][b.dir]["label"],
            "asset_allocation": {"holdings": [h for h in b.h if h["amount_twd"] > 0 or not h["new"]],
                                 "moves": b.moves, "earmarks": b.earmarks, "total_assets_twd": total},
            "insurance_coverage": {"existing": b.case.get("existing_policies") or [],
                                   "existing_note": b.case.get("existing_policies_note"),
                                   "new_proposals": b.new_policies},
            "trust_structure": {"trusts": b.trusts,
                                "note": "信託是財產管理與給付的法律架構，金額指向 asset_allocation 中的底層資產，不另增加資產。"},
            "estate_planning": {"actions": b.actions},
            "notes": b.notes, "options_used": copy.deepcopy(b.opts)}


# ---------------------------------------------------------------- metrics & checks
def _weighted_risk(holdings, cl):
    fin = [(h["amount_twd"], cl[h["class"]]["risk"]) for h in holdings
           if cl[h["class"]]["mc_bucket"] is not None and h["amount_twd"] > 0]
    total = sum(a for a, _ in fin)
    return (sum(a * r for a, r in fin) / total if total else None), total


def evaluate_set(s: dict, case: dict, ctx: dict) -> dict:
    cl, P, needs = ctx["rules"]["asset_classes"], ctx["P"], ctx["needs"]
    hs = s["asset_allocation"]["holdings"]
    em = {}
    for e in s["asset_allocation"]["earmarks"]:
        for f in e["funded_by"]:
            em.setdefault(f["holding_id"], []).append((e["goal_id"], f["amount_twd"]))
    def free(h, exclude_prefix=("estate_tax", "grandson")):
        return h["amount_twd"] - sum(a for g, a in em.get(h["holding_id"], []) if g.startswith(exclude_prefix))
    cash = sum(free(h) for h in hs if cl[h["class"]]["mc_bucket"] == "cash")
    fund = sum(free(h) for h in hs if cl[h["class"]]["mc_bucket"] == "fund")
    a = {**DEFAULT_ASSUMPTIONS, "care_inflation": (case.get("assumptions") or {}).get("inflation", 0.02),
         "sims": P["mc_sims"]}
    ret = needs.get("retirement", {})
    years = min(ret.get("years", 25), a["horizon_years"])
    monthly = ret.get("monthly_net_twd", 0)
    r1 = simulate_trust(cash, fund, monthly, a, years) if monthly else {"success_prob": 1.0, "median_years": None}
    stress = monthly + needs["care"]["monthly_engine_input_twd"]
    r2 = simulate_trust(cash, fund, stress, a, years) if stress else r1
    unearmarked_low = sum(h["amount_twd"] - sum(x for _, x in em.get(h["holding_id"], []))
                          for h in hs if h["class"] in LOW_RISK_ORDER)
    risk, fin_total = _weighted_risk(hs, cl)
    equity = sum(h["amount_twd"] for h in hs if cl[h["class"]]["mc_bucket"] == "fund")
    by_class = {}
    for h in hs:
        if cl[h["class"]]["mc_bucket"] is not None:
            by_class[h["class"]] = by_class.get(h["class"], 0) + h["amount_twd"]
    trust_total = sum(t["amount_twd"] or 0 for t in s["trust_structure"]["trusts"]
                      if not t["type"].startswith("不動產"))
    funds = sum(h["amount_twd"] for h in hs if h["class"].endswith("_fund"))
    fees = round(trust_total * DEFAULT_ASSUMPTIONS["trust_fee_rate"] + funds * DEFAULT_ASSUMPTIONS["fund_fee_rate"])
    goal_req = sum(e["required_twd"] for e in s["asset_allocation"]["earmarks"]
                   if e["goal_id"] in ("ltc_trust", "grandson_education"))
    protected = sum(t["amount_twd"] or 0 for t in s["trust_structure"]["trusts"]
                    if t["trust_id"] in ("T-ltc_trust", "T-grandson_education") and t["status"] == "proposal")
    premiums_unknown = any(p["premium_annual_twd"] is None for p in s["insurance_coverage"]["new_proposals"])
    snap = estate_snapshot(case, hs, s["insurance_coverage"]["new_proposals"])
    cover = []
    for x in snap:
        earmarked = sum(e["amount_twd"] for e in s["asset_allocation"]["earmarks"] if e["goal_id"] == f"estate_tax_{x['member']}")
        src = x["insurance_to_heirs_twd"] + earmarked
        cover.append(1.0 if x["estimated_tax_twd"] == 0 else min(src / x["estimated_tax_twd"], 1.0))
    return {"retirement_success_prob": r1["success_prob"], "care_stress_success_prob": r2["success_prob"],
            "mc_inputs": {"cash_twd": cash, "fund_twd": fund, "monthly_retirement_twd": monthly,
                          "monthly_with_care_twd": stress, "years": years,
                          "assumptions": {k: a[k] for k in ("fund_return", "fund_vol", "cash_return", "care_inflation", "sims", "seed")},
                          "note": "沿用 planning.simulate_trust；保守假設支出自今日開始，未計退休前收入結餘；稅源與教育專款不供退休使用。"},
            "goal_protection": round(protected / goal_req, 3) if goal_req else 0.0,
            "liquidity_months": round(unearmarked_low / needs["monthly_expense_twd"], 1) if needs["monthly_expense_twd"] else None,
            "unearmarked_low_risk_twd": unearmarked_low,
            "estate_tax_liquidity_coverage": round(min(cover), 3) if cover else None,
            "estate": snap,
            "weighted_risk": round(risk, 2) if risk is not None else None,
            "equity_share": round(equity / fin_total, 3) if fin_total else None,
            "class_shares": {k: round(v / fin_total, 3) for k, v in by_class.items()} if fin_total else {},
            "annual_cost_twd": fees, "annual_cost_complete": not premiums_unknown,
            "annual_cost_note": "信託管理費與基金（不含個股、ETF）費用以 planning.DEFAULT_ASSUMPTIONS 費率假設估算；"
                                "新保單保費待報價未計入；不是華南實際費率。",
            "turnover_twd": sum(m["amount_twd"] for m in s["asset_allocation"]["moves"])}


def check_set(s: dict, case: dict, ctx: dict, metrics: dict) -> list:
    rules, cl, P, needs = ctx["rules"], ctx["rules"]["asset_classes"], ctx["P"], ctx["needs"]
    out = []

    def add(code, kind, ok, detail, **kw):
        out.append({"code": code, "type": kind, "ok": bool(ok), "detail": detail, **kw})

    hs = s["asset_allocation"]["holdings"]
    before = sum(a["amount_twd"] for a in case["assets"])
    after = sum(h["amount_twd"] for h in hs)
    over = [h["holding_id"] for h in hs
            if sum(f["amount_twd"] for e in s["asset_allocation"]["earmarks"] for f in e["funded_by"]
                   if f["holding_id"] == h["holding_id"]) > h["amount_twd"]]
    trust_over = [t["trust_id"] for t in s["trust_structure"]["trusts"] if t["amount_twd"] is not None
                  and t["amount_twd"] > sum(f["amount_twd"] for f in t["funded_from"])]
    add("conservation", "hard", before == after and not over and not trust_over,
        f"配置前 {before:,}、配置後 {after:,}；專款超過持有部位：{over or '無'}；信託金額超過底層資產：{trust_over or '無'}")
    low = metrics["unearmarked_low_risk_twd"] + sum(
        e["amount_twd"] for e in s["asset_allocation"]["earmarks"] if e["goal_id"] == "ltc_trust")
    add("liquidity_committed_12m", "hard", low >= needs["hard_liquidity_twd"],
        f"可用低風險資金 {low:,}；12 個月確定缺口（含照護）{needs['hard_liquidity_twd']:,}",
        shortfall_twd=max(needs["hard_liquidity_twd"] - low, 0))
    bad = [h["holding_id"] for h in hs if h["new"] and cl[h["class"]]["kyc_required"]
           and not (ctx["kyc_ok"] and cl[h["class"]]["risk"] <= ctx["tolerance"])]
    add("suitability_kyc", "hard", not bad, f"未通過適合度的新申購：{bad or '無'}")
    blocked = []
    for m in ctx["frozen_owners"]:
        for mv in s["asset_allocation"]["moves"]:
            if mv["owner"] == m:
                r = tax_risk.check_action("new_fund_purchase", True)  # any new instruction by the owner
                blocked.append(f"{mv['from']}→{mv['to_class']}（{r['reason']}）")
        for p in s["insurance_coverage"]["new_proposals"]:
            if p["insured"] == m and p["counted"]:
                blocked.append(f"{p['proposal_id']}（{tax_risk.check_action('buy_insurance', True)['reason']}）")
        for t in s["trust_structure"]["trusts"]:
            if m in t["settlor"] and t["status"] == "proposal":
                blocked.append(f"{t['trust_id']}（委託人意思能力有疑義，無法自行簽約）")
    add("capacity", "hard", not blocked, f"意思能力有疑義者的新指示：{blocked or '無'}",
        ref=tax_risk.BLOCKED_AFTER_TRIGGER["new_fund_purchase"] if blocked else None)
    bad_ins = [p["proposal_id"] for p in s["insurance_coverage"]["new_proposals"]
               if p["counted"] and not (p["eligibility"] == "confirmed" and p["willingness"] == "yes")]
    add("insurance_eligibility", "hard", not bad_ins, f"未經核保或意願確認卻計入的新保單：{bad_ins or '無'}")
    keep = (case.get("preferences") or {}).get("keep_home")
    moved_home = [m["from"] for m in s["asset_allocation"]["moves"] if m["from_class"] == "real_estate_self"]
    add("keep_home", "hard", not (keep and moved_home), f"動用自用住宅：{moved_home or '無'}")
    names = _catalog_names()
    fake = [x for x in [t.get("catalog_match") for t in s["trust_structure"]["trusts"]] +
            [a["action"] for a in s["estate_planning"]["actions"] if a["type"] == "service"] if x and x not in names]
    add("catalog_only", "hard", not fake, f"不在華南產品清單中的具名商品：{fake or '無'}")
    missing = []
    for g in case.get("goals", []):
        if g.get("flexibility") != "hard":
            continue
        gid = {"care_reserve": "ltc_trust", "education": "grandson_education"}.get(g["type"])
        if gid is None:
            continue
        need = needs["care"]["reserve_twd"] if gid == "ltc_trust" else needs.get("education", {}).get("pv_today_twd", 0)
        got = sum(e["amount_twd"] for e in s["asset_allocation"]["earmarks"] if e["goal_id"] == gid)
        if need > 0 and got < need:
            missing.append(f"{g['label']}：需 {need:,}，已指定 {got:,}")
    if needs.get("retirement"):
        if metrics["retirement_success_prob"] < 0.5:
            missing.append(f"退休現金流蒙地卡羅成功率僅 {metrics['retirement_success_prob']:.0%}")
    add("hard_goals_funded", "hard", not missing, "；".join(missing) or "硬性目標皆已指定資金來源")
    fin = sum(h["amount_twd"] for h in hs if cl[h["class"]]["mc_bucket"] is not None)
    req = sum(e["required_twd"] for e in s["asset_allocation"]["earmarks"])
    add("resources_sufficient", "hard", req <= fin, f"指定需求合計 {req:,}；金融資產 {fin:,}",
        shortfall_twd=max(req - fin, 0))
    # soft
    em_months = P["emergency_months"]
    add("emergency_months", "soft", (metrics["liquidity_months"] or 0) >= em_months,
        f"未指定用途的低風險資金可支應 {metrics['liquidity_months']} 個月（參考 {em_months} 個月，講義 P.14、P.16）")
    ages = [_age(case, m) for m in _clients(case) if _age(case, m) is not None]
    if rules["parameters"]["equity_share_rule"]["enabled"] and ages and metrics["equity_share"] is not None:
        guide = max(100 - max(ages), 0) / 100
        add("equity_share_guide", "soft", abs(metrics["equity_share"] - guide) <= 0.15,
            f"股票類比重 {metrics['equity_share']:.0%}；100－年齡參考 {guide:.0%}（講義 P.15，僅供參考）")
    top = max(metrics["class_shares"].items(), key=lambda kv: kv[1], default=(None, 0))
    add("concentration", "soft", top[1] <= P["max_class_concentration"],
        f"最大類別 {top[0]} 占 {top[1]:.0%}（模型假設上限 {P['max_class_concentration']:.0%}）")
    b = needs["timeline"]["buckets"]
    tax_em = sum(f["amount_twd"] for e in s["asset_allocation"]["earmarks"] if e["goal_id"].startswith("estate_tax")
                 for f in e["funded_by"])
    low_all = sum(h["amount_twd"] for h in hs if h["class"] in LOW_RISK_ORDER) - tax_em
    near = b["y1"] + b["y2_5"]
    add("horizon_matching_5y", "soft", low_all >= near,
        f"低風險資產（扣除稅源預留）{low_all:,}；未來 5 年照護、退休與教育需求 {near:,}"
        "（含 STEP 3 逐月照護現金流；未扣除工作收入，保守；講義 P.16 期限配置）")
    add("success_target", "soft", metrics["care_stress_success_prob"] >= P["success_target"],
        f"含照護壓力成功率 {metrics['care_stress_success_prob']:.0%}（目標 {P['success_target']:.0%}）")
    pref = case.get("preferences") or {}
    unk = []
    if s["trust_structure"]["trusts"] and pref.get("trust_willingness") not in ("yes", "interested"):
        unk.append("信託意願")
    if s["insurance_coverage"]["new_proposals"] and pref.get("insurance_willingness") != "yes":
        unk.append("投保意願")
    add("willingness_unknown", "soft", not unk, f"待確認：{unk or '無'}")
    return out


# ---------------------------------------------------------------- orchestration
def _context(case, scenario_id, params):
    rules = load_rules()
    P = {k: v["default"] for k, v in rules["parameters"].items()}
    P.update(params or {})
    needs = assess_needs(case, scenario_id=scenario_id, params=P)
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
                      params: dict | None = None) -> dict:
    """Agent tool: generate candidate sets, check constraints, replan, compare and explain."""
    validate_case(case)
    issues = detect_data_issues(case)
    ctx = _context(case, scenario_id, params)
    results = []
    for d in directions:
        if d not in DIRECTIONS:
            raise ValueError(f"unknown direction {d}")
        opts = {"allow_kyc_products": True, "allow_new_insurance": True, "extra_liquidity": 0,
                "frozen_owners": ctx["frozen_owners"]}
        history = []
        for attempt in range(ctx["P"]["max_replans"] + 1):
            s = _generate(case, ctx, d, opts)
            m = evaluate_set(s, case, ctx)
            chk = check_set(s, case, ctx, m)
            fails = [c for c in chk if c["type"] == "hard" and not c["ok"]]
            history.append({"attempt": attempt + 1, "hard_failures": [c["code"] for c in fails],
                            "options": {k: v for k, v in opts.items() if k != "frozen_owners"}})
            fixable = [c for c in fails if c["code"] in FIXES]
            if d == "A" or not fails or not fixable:
                break
            for c in fixable:
                FIXES[c["code"]](opts, c)
        s.update(metrics=m, checks=chk, replanning=history,
                 status=("reference" if d == "A" else "feasible" if not fails else "infeasible"),
                 conflicts=[{"code": c["code"], "detail": c["detail"]} for c in fails])
        s["set_id"] = d
        results.append(s)
    comparison = compare_sets(results, ctx)
    for s in results:
        s["explanation"] = _explain(s, results[0] if results[0]["set_id"] == "A" else None)
    feasible = [s["set_id"] for s in results if s["status"] == "feasible"]
    out = {"module_version": MODULE_VERSION, "case_id": case.get("case_id"), "scenario": ctx["needs"]["care"],
           "data_issues": issues, "needs": ctx["needs"], "frozen_owners": ctx["frozen_owners"],
           "sets": results, "comparison": comparison,
           "outcome": "feasible_sets_available" if feasible else "no_feasible_set",
           "no_solution_reason": None if feasible else _conflict_summary(results),
           "human_review_required": ctx["rules"]["constraints"]["human_review"] +
                                    [i["detail"] for i in issues if i["severity"] in ("requires_confirmation", "human_review")],
           "warnings": ["本結果為規劃比較，不是商品推薦；最終方案由理專人工審核。",
                        "Set A–E 是方向，實際組合依客戶資料生成；銀行收益不是最佳化目標。",
                        "講義為教學資料；稅務與信託案例不可直接視為通用規則。"] +
                       (["照護情境為模擬假設，非講義原始資料。"] if ctx["needs"]["care"].get("not_in_handout") else []),
           "sources": ctx["rules"]["sources"]}
    json.dumps(out)
    return out


def compare_sets(sets: list, ctx: dict) -> dict:
    keys = ctx["rules"]["constraints"]["objectives"]
    table = [{"set_id": s["set_id"], "label": s["label"], "status": s["status"],
              **{k: s["metrics"].get(k) for k in keys},
              "hard_failures": [c["code"] for c in s["checks"] if c["type"] == "hard" and not c["ok"]],
              "soft_warnings": [c["code"] for c in s["checks"] if c["type"] == "soft" and not c["ok"]]} for s in sets]
    cand = [r for r in table if r["status"] == "feasible"]
    better = {"retirement_success_prob": 1, "care_stress_success_prob": 1, "liquidity_months": 1, "goal_protection": 1,
              "estate_tax_liquidity_coverage": 1, "weighted_risk": -1, "annual_cost_twd": -1, "turnover_twd": -1}

    def dominates(a, b):
        ge = all((a[k] or 0) * better[k] >= (b[k] or 0) * better[k] for k in keys)
        gt = any((a[k] or 0) * better[k] > (b[k] or 0) * better[k] for k in keys)
        return ge and gt
    for r in table:
        r["dominated_by"] = [o["set_id"] for o in cand if o is not r and r["status"] == "feasible" and dominates(o, r)]
    # direction score: min-max normalised objectives weighted by the set's own direction
    rng = {k: (min((r[k] or 0) for r in table), max((r[k] or 0) for r in table)) for k in keys}
    for r, s in zip(table, sets):
        w = ctx["rules"]["directions"][s["set_id"]]["weights"]
        sc = 0.0
        for k, wt in w.items():
            lo, hi = rng[k]
            norm = 0.5 if hi == lo else ((r[k] or 0) - lo) / (hi - lo)
            sc += wt * norm
        r["direction_score"] = round(sc, 3) if w else None
    return {"table": table, "objectives": keys,
            "note": "direction_score 只在同一方向的權重下有意義，不跨方向排名；dominated_by 只在可行方案之間比較，"
                    "列出在所有目標上都不差且至少一項較佳的方案。Set A 為對照組，不參與支配比較。"}


def _explain(s, base):
    m = s["metrics"]
    lines = []
    for mv in s["asset_allocation"]["moves"][:6]:
        lines.append(f"{mv['from']} 移轉 {mv['amount_twd']:,} 元至 {mv['to_class']}：{mv['reason']}")
    for e in s["asset_allocation"]["earmarks"]:
        lines.append(f"{e['goal_id']} 指定 {e['amount_twd']:,} / 需求 {e['required_twd']:,}（{e['vehicle']}）")
    if base and s is not base:
        b = base["metrics"]
        for k, lab in (("liquidity_months", "可用流動月數"), ("weighted_risk", "加權風險"),
                       ("estate_tax_liquidity_coverage", "稅源覆蓋率"), ("annual_cost_twd", "年費用估計")):
            if m.get(k) != b.get(k):
                lines.append(f"取捨：{lab} 由 {b.get(k)} 變為 {m.get(k)}（相對 Set A）")
    for c in s["checks"]:
        if not c["ok"]:
            lines.append(f"{'未通過硬性限制' if c['type'] == 'hard' else '提醒'}［{c['code']}］：{c['detail']}")
    return lines


def _conflict_summary(sets):
    codes = {}
    for s in sets:
        if s["set_id"] == "A":
            continue
        for c in s["conflicts"]:
            codes.setdefault(c["code"], []).append(s["set_id"])
    return {"conflicting_constraints": codes,
            "message": "所有候選方向在重新規劃後仍違反硬性限制；請調整目標金額、期限或限制條件，或補充資料（例如 KYC、核保、意思能力確認）。"}


# ---------------------------------------------------------------- agent tools
TOOL_SPECS = [
    {"toolSpec": {"name": "product_sets_plan",
                  "description": "依客戶資料生成 Set A–E 候選金融產品組合（資產配置、保險保障、信託架構、傳承稅源四層），檢查硬性與軟性限制、不符時重新規劃、比較取捨；若無可行方案回報限制衝突。不推薦單一商品。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "case": {"type": "object", "description": "客戶規劃案例（格式見 README_product_sets.md）；或用 case_id"},
                      "case_id": {"type": "string", "enum": list(CASES)},
                      "scenario_id": {"type": "string", "description": "simulation_overlays 中的照護模擬情境 id"},
                      "directions": {"type": "array", "items": {"type": "string", "enum": list(DIRECTIONS)}},
                      "params": {"type": "object", "description": "覆寫 soft 參數，例如 emergency_months"}}}}}},
    {"toolSpec": {"name": "product_sets_data_issues",
                  "description": "檢查客戶資料的矛盾數字、合計不符、單一來源與缺漏（KYC、保單、核保、意思能力），回傳需確認事項。",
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
    except (KeyError, ValueError, TypeError, OSError) as e:
        return {"error": str(e), "tool": name}
