"""STEP 3 (v1.2): existing-policy coverage matching and care funding gap analysis.

Deterministic, standard-library only, JSON-serializable outputs. This module never
decides a claim. It compares documented (or assumed) facts with the clause terms the
advisor entered from the actual policy, and keeps two separate labels per benefit:

eligibility status (unchanged four values, v1 compatible)
    confirmed             clause, trigger, exclusions, amount and timing all confirmed
    potentially_eligible  trigger appears met but something still needs confirmation
    not_eligible          known facts fail the clause (or lapsed / denied / exhausted)
    unknown               not enough information to judge

claim status (per benefit; falls back to the policy-level value)
    not_filed / in_review / approved / denied / paid

Cash-flow cases
    baseline         confirmed AND claim approved/paid AND next payment month AND a confirmed
                     amount (claim.approved_amount_twd, or the clause amount only when
                     claim.amount_verified_equals_clause is true): the only case usable as
                     guaranteed income. Approval status alone is not enough (v1.2).
    expected_claims  baseline + confirmed benefits not yet approved (estimated claims)
    with_potential   expected_claims + potentially_eligible (sensitivity only)
``unknown`` benefits are never counted and are reported as uncertainty.

Integration (no imports needed, low coupling):
  * care_costs.estimate_monthly(...)['gross_care_monthly']    -> phase gross_care_monthly
  * ltc_benefits.estimate_service(...)                        -> public_benefits kind
    'service_offset' (counted in baseline only with module_status
    'estimate_from_confirmed_inputs'; a missing module_status is pending). A phase's legacy
    confirmed_public_offset_monthly and a structured service_offset may not overlap (v1.2).
  * ltc_benefits.residential_month(...)                       -> public_benefits kind
    'cash_subsidy' with the actual receipt months (never a monthly offset)
  * result['for_existing_engine']                             -> care_scenarios.care_budget /
    planning.plan (constant-monthly engines); result[case]['monthly_cashflow'] for STEP 4
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "insurance_rules_tw.json"
MODULE_VERSION = "insurance_analysis/1.2 (2026-12-02)"

STATUSES = ("confirmed", "potentially_eligible", "not_eligible", "unknown")
POLICY_TYPES = ("long_term_care", "disability", "catastrophic_illness", "specified_illness", "medical", "life")
POLICY_STATUSES = ("in_force", "paid_up", "premium_waived", "lapsed", "terminated", "surrendered", "expired", "unknown")
INACTIVE = ("lapsed", "terminated", "surrendered", "expired")
PAYMENT_MODES = ("lump_sum", "monthly", "annual", "reimbursement", "per_day")
CASHFLOW_MODES = ("lump_sum", "monthly", "annual")
CLAIM_STATUSES = ("not_filed", "in_review", "approved", "denied", "paid")
EXCLUSION_REVIEW = ("not_reviewed", "none_apply", "applies")
ADL_ITEMS = ("eating", "transferring", "toileting", "bathing", "walking", "dressing",
             "grooming", "stairs", "bowel_control", "bladder_control")
CONDITION_KINDS = ("adl_min_count", "cdr_min", "mmse_max", "diagnosis_any", "disability_grade_max",
                   "nhi_catastrophic_certificate", "hospitalized", "death", "other")
FACT_BASIS = ("documented", "scenario_assumption")
CASES = ("baseline", "expected_claims", "with_potential")
SURPLUS_POLICIES = ("not_carried", "carry_forward")
PUBLIC_KINDS = ("service_offset", "cash_subsidy")
PUBLIC_SOURCES = ("ltc_benefits.estimate_service", "ltc_benefits.residential_month", "other")
MAX_MONTHS = 25 * 12  # same horizon as care_scenarios / planning engine
DAYS_PER_MONTH = 30   # elimination-period approximation (ceil), documented in README

# unverified_fields -> which confirmation it blocks
UNVERIFIED_CATEGORIES = (
    ("clause", re.compile(r"(^|\.)(clause_source|clause_ref|trigger|exclusions)(\.|\[|$)")),
    ("amount", re.compile(r"(^|\.)(payment\.amount_twd|approved_amount_twd|sum_insured_twd)$")),
    ("limits", re.compile(r"(^|\.)payment\.(max_payments|benefit_period_months|max_total_twd|unlimited_while_eligible)$")),
    ("elimination", re.compile(r"(^|\.)(elimination_period_days|waiting_period_days|elimination_requires_continuous_eligibility)$")),
    ("claim", re.compile(r"(^|\.)claim(\.|$)")),
    ("remaining", re.compile(r"(^|\.)(paid_to_date_twd|payments_made)$")),
    ("continuation", re.compile(r"(^|\.)requires_status_continuation$")),
    ("policy_status", re.compile(r"^status$")),
)


def load_insurance_rules() -> dict:
    """Reference data: policy-type notes, trigger kinds, sources. Never a policy's actual terms."""
    return json.loads(DATA.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- primitives
def _int(v, name, *, allow_none=True, minimum=0):
    if v is None and allow_none:
        return None
    if type(v) is not int or v < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return v


def _bool(v, name, *, allow_none=True):
    if v is None and allow_none:
        return None
    if type(v) is not bool:
        raise ValueError(f"{name} must be boolean")
    return v


def _date(v, name):
    if v is None:
        return None
    try:
        return date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be YYYY-MM-DD")


def _enum(v, allowed, name):
    if v not in allowed:
        raise ValueError(f"{name} must be one of {list(allowed)}")
    return v


# ---------------------------------------------------------------- validation
def _validate_condition(c, where):
    if not isinstance(c, dict):
        raise ValueError(f"{where}: condition must be an object")
    kind = _enum(c.get("kind"), CONDITION_KINDS, f"{where}.kind")
    _bool(c.get("requires_specialist"), f"{where}.requires_specialist")
    if kind == "adl_min_count":
        _int(c.get("min"), f"{where}.min", minimum=1)
        items = c.get("adl_items")
        if items is not None:
            if not isinstance(items, list) or not items or len(set(items)) != len(items):
                raise ValueError(f"{where}.adl_items must be a non-empty list without duplicates")
            for i in items:
                _enum(i, ADL_ITEMS, f"{where}.adl_items")
            if c.get("min") is not None and c["min"] > len(items):
                raise ValueError(f"{where}.min exceeds number of ADL items")
    elif kind == "cdr_min":
        v = c.get("min")
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v not in (0.5, 1, 2, 3)):
            raise ValueError(f"{where}.min must be one of 0.5, 1, 2, 3")
    elif kind == "mmse_max":
        v = _int(c.get("max_exclusive"), f"{where}.max_exclusive", minimum=1)
        if v is not None and v > 30:
            raise ValueError(f"{where}.max_exclusive must be <= 30")
    elif kind == "diagnosis_any":
        codes, terms = c.get("icd_prefixes") or [], c.get("terms") or []
        if not isinstance(codes, list) or not isinstance(terms, list):
            raise ValueError(f"{where}: icd_prefixes/terms must be lists")
        if not all(isinstance(x, str) and x.strip() for x in codes + terms):
            raise ValueError(f"{where}: icd_prefixes/terms must be non-empty strings")
    elif kind == "disability_grade_max":
        g = _int(c.get("max_grade"), f"{where}.max_grade", minimum=1)
        if g is not None and g > 11:
            raise ValueError(f"{where}.max_grade must be 1-11")
    elif kind == "nhi_catastrophic_certificate":
        if not isinstance(c.get("excluded_categories") or [], list):
            raise ValueError(f"{where}.excluded_categories must be a list")
    return kind


def _benefit_claim(policy, b):
    """Effective per-benefit claim record (benefit overrides policy-level claim_status)."""
    pc = policy.get("claim") or {}
    bc = b.get("claim") or {}
    return {"status": bc.get("status", pc.get("claim_status", "not_filed")),
            "approved_amount_twd": bc.get("approved_amount_twd"),
            "amount_verified_equals_clause": bc.get("amount_verified_equals_clause") is True,
            "next_payment_month": bc.get("next_payment_month"),
            "reference": bc.get("reference")}


def validate_policy(policy: dict) -> dict:
    """Check structure, raise ValueError on malformed input, and list fields still to verify.

    Returns {'policy_id', 'missing_fields', 'unverified_fields', 'unverified_by_benefit', 'warnings'}.
    Missing or unverified fields are not errors: they downgrade statuses instead.
    """
    if not isinstance(policy, dict):
        raise ValueError("policy must be an object")
    pid = policy.get("policy_id")
    if not isinstance(pid, str) or not pid:
        raise ValueError("policy_id is required")
    _enum(policy.get("policy_type"), POLICY_TYPES, "policy_type")
    _enum(policy.get("status", "unknown"), POLICY_STATUSES, "status")
    _date(policy.get("issue_date"), "issue_date")
    _int(policy.get("sum_insured_twd"), "sum_insured_twd")
    src = policy.get("clause_source") or {}
    if not isinstance(src, dict):
        raise ValueError("clause_source must be an object")
    _bool(src.get("verified", False), "clause_source.verified", allow_none=False)
    claim = policy.get("claim") or {}
    if not isinstance(claim, dict):
        raise ValueError("claim must be an object")
    _enum(claim.get("claim_status", "not_filed"), CLAIM_STATUSES, "claim.claim_status")
    _enum(claim.get("exclusion_review", "not_reviewed"), EXCLUSION_REVIEW, "claim.exclusion_review")
    benefits = policy.get("benefits")
    if not isinstance(benefits, list):
        raise ValueError("benefits must be a list (may be empty)")
    uv = policy.get("unverified_fields") or []
    if not isinstance(uv, list) or not all(isinstance(x, str) and x for x in uv):
        raise ValueError("unverified_fields must be a list of field paths")
    missing, warnings = [], []
    for k in ("name", "insurer", "issue_date"):
        if not policy.get(k):
            missing.append(k)
    if policy.get("status", "unknown") == "unknown":
        missing.append("status")
    for k in ("document", "version"):
        if not src.get(k):
            missing.append(f"clause_source.{k}")
    if not src.get("verified"):
        warnings.append("保單條款原文尚未由人員核對（clause_source.verified=false），所有給付最多為 potentially_eligible。")
    if not benefits:
        warnings.append("未輸入任何給付項目；無法判斷此保單是否支應照護。")
    seen = set()
    for i, b in enumerate(benefits):
        where = f"benefits[{i}]"
        if not isinstance(b, dict):
            raise ValueError(f"{where} must be an object")
        bid = b.get("benefit_id")
        if not isinstance(bid, str) or not bid:
            raise ValueError(f"{where}.benefit_id is required")
        if bid in seen:
            raise ValueError(f"duplicate benefit_id {bid}")
        seen.add(bid)
        trig = b.get("trigger") or {}
        if not isinstance(trig, dict):
            raise ValueError(f"{where}.trigger must be an object")
        _enum(trig.get("logic", "all"), ("all", "any"), f"{where}.trigger.logic")
        conds = trig.get("conditions") or []
        if not isinstance(conds, list):
            raise ValueError(f"{where}.trigger.conditions must be a list")
        for j, c in enumerate(conds):
            _validate_condition(c, f"{where}.trigger.conditions[{j}]")
        _int(trig.get("min_duration_months"), f"{where}.trigger.min_duration_months")
        pay = b.get("payment") or {}
        if not isinstance(pay, dict):
            raise ValueError(f"{where}.payment must be an object")
        if pay.get("mode") is not None:
            _enum(pay["mode"], PAYMENT_MODES, f"{where}.payment.mode")
        _int(pay.get("amount_twd"), f"{where}.payment.amount_twd")
        for k in ("max_total_twd", "max_payments", "benefit_period_months"):
            _int(pay.get(k), f"{where}.payment.{k}", minimum=1)
        _bool(pay.get("unlimited_while_eligible"), f"{where}.payment.unlimited_while_eligible")
        for k in ("waiting_period_days", "elimination_period_days", "elimination_elapsed_days"):
            _int(b.get(k), f"{where}.{k}")
        _bool(b.get("elimination_requires_continuous_eligibility"),
              f"{where}.elimination_requires_continuous_eligibility")
        _int(b.get("paid_to_date_twd", 0), f"{where}.paid_to_date_twd", allow_none=False)
        _int(b.get("payments_made", 0), f"{where}.payments_made", allow_none=False)
        _bool(b.get("requires_status_continuation"), f"{where}.requires_status_continuation")
        _bool(b.get("terminates_policy_on_payment", False), f"{where}.terminates_policy_on_payment", allow_none=False)
        if b.get("exclusive_group") is not None and not isinstance(b["exclusive_group"], str):
            raise ValueError(f"{where}.exclusive_group must be a string")
        bc = b.get("claim") or {}
        if not isinstance(bc, dict):
            raise ValueError(f"{where}.claim must be an object")
        if "status" in bc:
            _enum(bc["status"], CLAIM_STATUSES, f"{where}.claim.status")
        _int(bc.get("approved_amount_twd"), f"{where}.claim.approved_amount_twd")
        _bool(bc.get("amount_verified_equals_clause"), f"{where}.claim.amount_verified_equals_clause")
        nm = _int(bc.get("next_payment_month"), f"{where}.claim.next_payment_month", minimum=1)
        if nm is not None and nm > MAX_MONTHS:
            raise ValueError(f"{where}.claim.next_payment_month beyond horizon")
        # missing-field report
        if not conds:
            missing.append(f"{bid}.trigger.conditions")
        if not b.get("clause_ref"):
            missing.append(f"{bid}.clause_ref")
        for k in ("mode", "amount_twd"):
            if pay.get(k) is None:
                missing.append(f"{bid}.payment.{k}")
        for k in ("waiting_period_days", "elimination_period_days"):
            if b.get(k) is None:
                missing.append(f"{bid}.{k}")
        if (b.get("elimination_period_days") or 0) > 0 and b.get("elimination_requires_continuous_eligibility") is None:
            missing.append(f"{bid}.elimination_requires_continuous_eligibility")
        if pay.get("mode") in ("monthly", "annual"):
            if b.get("requires_status_continuation") is None:
                missing.append(f"{bid}.requires_status_continuation")
            if not _has_limit(pay):
                missing.append(f"{bid}.payment.limit (max_total_twd / max_payments / benefit_period_months / unlimited_while_eligible)")
        for c in conds:
            if c["kind"] == "adl_min_count" and (c.get("adl_items") is None or c.get("min") is None):
                missing.append(f"{bid}.adl definition (adl_items/min)")
            if c["kind"] == "cdr_min" and c.get("min") is None:
                missing.append(f"{bid}.cdr threshold")
            if c["kind"] == "other":
                warnings.append(f"{bid}: 條款含程式無法比對的條件（{c.get('description', '未描述')}），需人工判斷。")
    by_benefit, unrecognized = _map_unverified(policy)
    if unrecognized:
        warnings.append(f"無法辨識的未核對欄位 {unrecognized}，保守視為整張保單條款未核對。")
    return {"policy_id": pid, "missing_fields": missing, "unverified_fields": list(uv),
            "unverified_by_benefit": by_benefit, "warnings": warnings}


def _has_limit(pay):
    return any(pay.get(k) for k in ("max_total_twd", "max_payments", "benefit_period_months")) \
        or pay.get("unlimited_while_eligible") is True


def _map_unverified(policy):
    """Map unverified field paths to {benefit_id: [categories]}. Accepts 'benefits[i].x', '<benefit_id>.x'
    or policy-level paths ('status', 'clause_source.version', 'claim.claim_status'...)."""
    benefits = policy.get("benefits") or []
    ids = [b.get("benefit_id") for b in benefits]
    out = {bid: set() for bid in ids}
    unrecognized = []
    for path in policy.get("unverified_fields") or []:
        targets, rest = ids, path
        m = re.match(r"^benefits\[(\d+)\]\.?(.*)$", path)
        if m:
            i = int(m.group(1))
            targets, rest = ([ids[i]] if i < len(ids) else []), m.group(2)
        else:
            head = path.split(".", 1)
            if head[0] in ids:
                targets, rest = [head[0]], (head[1] if len(head) > 1 else "")
        cats = [c for c, rx in UNVERIFIED_CATEGORIES if rx.search(rest)] if rest else ["clause"]
        if not cats or not targets:
            unrecognized.append(path)
            cats, targets = ["clause"], ids
        for t in targets:
            out[t].update(cats)
    return {k: sorted(v) for k, v in out.items()}, unrecognized


def _validate_facts(facts: dict) -> dict:
    if not isinstance(facts, dict):
        raise ValueError("facts must be an object")
    _enum(facts.get("basis", "scenario_assumption"), FACT_BASIS, "facts.basis")
    adl = facts.get("adl_dependent_items")
    if adl is not None:
        if not isinstance(adl, list) or len(set(adl)) != len(adl):
            raise ValueError("facts.adl_dependent_items must be a list without duplicates or null")
        for i in adl:
            _enum(i, ADL_ITEMS, "facts.adl_dependent_items")
    cdr = facts.get("cdr")
    if cdr is not None and (isinstance(cdr, bool) or cdr not in (0, 0.5, 1, 2, 3)):
        raise ValueError("facts.cdr must be 0, 0.5, 1, 2, 3 or null")
    mmse = facts.get("mmse")
    if mmse is not None and (type(mmse) is not int or not 0 <= mmse <= 30):
        raise ValueError("facts.mmse must be integer 0-30 or null")
    g = facts.get("disability_grade")
    if g is not None and (type(g) is not int or not 1 <= g <= 11):
        raise ValueError("facts.disability_grade must be integer 1-11 or null")
    for k in ("nhi_catastrophic_certificate", "hospitalized", "deceased", "condition_permanent",
              "assessed_by_specialist"):
        _bool(facts.get(k), f"facts.{k}")
    _int(facts.get("condition_duration_months"), "facts.condition_duration_months")
    _date(facts.get("qualifying_date"), "facts.qualifying_date")
    dx = facts.get("diagnoses")
    if dx is not None:
        if not isinstance(dx, list):
            raise ValueError("facts.diagnoses must be a list or null")
        for d in dx:
            if not isinstance(d, dict) or not (d.get("icd") or d.get("term")):
                raise ValueError("each diagnosis needs icd or term")
    cats = facts.get("nhi_catastrophic_categories")
    if cats is not None and not isinstance(cats, list):
        raise ValueError("facts.nhi_catastrophic_categories must be a list or null")
    return facts


# ---------------------------------------------------------------- matching
def _and(vals):
    if any(v is False for v in vals):
        return False
    if any(v is None for v in vals):
        return None
    return True


def _or(vals):
    if any(v is True for v in vals):
        return True
    if any(v is None for v in vals):
        return None
    return False


def _eval_condition(c: dict, f: dict) -> tuple:
    """Return (True/False/None, detail, missing_fact_or_None, specialist_ok). None means cannot judge."""
    k = c["kind"]
    spec = f.get("assessed_by_specialist")
    if k == "adl_min_count":
        items, need = c.get("adl_items"), c.get("min")
        if items is None or need is None:
            return None, "保單 ADL 定義未輸入", "policy ADL definition", spec
        dep = f.get("adl_dependent_items")
        if dep is None:
            return None, "未提供 ADL 評估", "adl_dependent_items", spec
        hit = sorted(set(dep) & set(items))
        return len(hit) >= need, f"保單計入項目中有 {len(hit)} 項障礙（需 {need} 項）：{hit}", None, spec
    if k == "cdr_min":
        if c.get("min") is None:
            return None, "保單 CDR 門檻未輸入", "policy CDR threshold", spec
        if f.get("cdr") is None:
            return None, "未提供 CDR 評估", "cdr", spec
        return f["cdr"] >= c["min"], f"CDR {f['cdr']}（條款門檻 >= {c['min']}）", None, spec
    if k == "mmse_max":
        if c.get("max_exclusive") is None:
            return None, "保單 MMSE 門檻未輸入", "policy MMSE threshold", spec
        if f.get("mmse") is None:
            return None, "未提供 MMSE 評估", "mmse", spec
        return f["mmse"] < c["max_exclusive"], f"MMSE {f['mmse']}（條款門檻 < {c['max_exclusive']}）", None, spec
    if k == "diagnosis_any":
        dx = f.get("diagnoses")
        if dx is None:
            return None, "未提供診斷資料", "diagnoses", None
        codes = [x.upper() for x in c.get("icd_prefixes") or []]
        terms = c.get("terms") or []
        if not codes and not terms:
            return None, "保單診斷範圍未輸入", "policy diagnosis list", None
        for d in dx:
            icd = str(d.get("icd") or "").upper()
            if (icd and any(icd.startswith(p) for p in codes)) or (d.get("term") in terms):
                s = d.get("specialist_confirmed")
                return True, f"診斷 {d.get('term') or ''} {icd} 符合條款列舉範圍" + ("" if s else "（未註明專科醫師診斷）"), None, s
        return False, "已知診斷不在條款列舉範圍內", None, None
    if k == "disability_grade_max":
        if c.get("max_grade") is None:
            return None, "保單失能等級門檻未輸入", "policy disability grade", spec
        g = f.get("disability_grade")
        if g is None:
            return None, "未提供依保單失能表判定之等級", "disability_grade", spec
        return g <= c["max_grade"], f"失能等級第 {g} 級（條款涵蓋第 1–{c['max_grade']} 級）", None, spec
    if k == "nhi_catastrophic_certificate":
        v = f.get("nhi_catastrophic_certificate")
        if v is None:
            return None, "未確認是否持有健保重大傷病證明", "nhi_catastrophic_certificate", None
        if not v:
            return False, "未持有健保重大傷病證明", None, None
        excl = c.get("excluded_categories") or []
        cats = f.get("nhi_catastrophic_categories")
        if excl:
            if cats is None:
                return None, "持證但未提供類別，無法排除條款除外類別", "nhi_catastrophic_categories", None
            if cats and all(x in excl for x in cats):
                return False, f"持證類別 {cats} 均屬條款除外類別", None, None
        return True, "持有健保重大傷病證明（類別需對照條款）", None, spec
    if k == "hospitalized":
        v = f.get("hospitalized")
        if v is None:
            return None, "未確認住院", "hospitalized", None
        return v, "符合條款定義之住院" if v else "未住院", None, None
    if k == "death":
        v = f.get("deceased")
        return (None, "未提供", "deceased", None) if v is None else (v, "身故給付", None, None)
    return None, f"需人工判斷：{c.get('description', '未描述條件')}", "manual review", None


def _eval_trigger(b: dict, f: dict) -> dict:
    trig = b.get("trigger") or {}
    conds = trig.get("conditions") or []
    rows, missing = [], []
    for c in conds:
        r, detail, miss, spec_ok = _eval_condition(c, f)
        row = {"kind": c["kind"], "result": r, "detail": detail, "definition_ref": c.get("definition_ref")}
        if c.get("requires_specialist") and r is True and spec_ok is not True:
            row["detail"] += "；條款要求專科醫師診斷／評估，尚未確認"
            missing.append(f"specialist confirmation ({c['kind']})")
        rows.append(row)
        if miss:
            missing.append(miss)
    if not conds:
        result = None
        missing.append("trigger conditions from clause")
    else:
        result = (_or if trig.get("logic", "all") == "any" else _and)([x["result"] for x in rows])
    if trig.get("logic", "all") == "any" and result is True:
        # specialist gaps only matter for the conditions that actually satisfied the trigger
        satisfied = {r["kind"] for r in rows if r["result"] is True and "尚未確認" not in r["detail"]}
        if satisfied:
            missing = [m for m in missing if not m.startswith("specialist confirmation")]
    need = trig.get("min_duration_months")
    if need and result is not False:
        dur = f.get("condition_duration_months")
        if f.get("condition_permanent") is True and trig.get("permanent_waives_duration"):
            rows.append({"kind": "duration", "result": True, "detail": "專科醫師判定終身無法治癒，條款免除持續期間"})
        elif dur is None:
            rows.append({"kind": "duration", "result": None, "detail": f"需持續 {need} 個月，未提供持續期間"})
            missing.append("condition_duration_months")
            result = _and([result, None])
        else:
            ok = dur >= need
            rows.append({"kind": "duration", "result": ok, "detail": f"已持續 {dur} 個月（條款需 {need} 個月）"})
            result = _and([result, ok])
    return {"result": result, "conditions": rows, "missing": missing}


def _remaining(b: dict, claim: dict):
    pay = b.get("payment") or {}
    paid, n = b.get("paid_to_date_twd", 0), b.get("payments_made", 0)
    rem_amt = None if pay.get("max_total_twd") is None else max(pay["max_total_twd"] - paid, 0)
    rem_n = None if pay.get("max_payments") is None else max(pay["max_payments"] - n, 0)
    if pay.get("mode") == "lump_sum" and (n >= 1 or claim["status"] == "paid") and pay.get("max_payments") in (None, 1):
        rem_n = 0
    return rem_amt, rem_n


def evaluate_benefit(policy: dict, benefit: dict, facts: dict, unverified=None) -> dict:
    """Classify one benefit against one set of facts. See module docstring for statuses."""
    pclaim = policy.get("claim") or {}
    claim = _benefit_claim(policy, benefit)
    src = policy.get("clause_source") or {}
    pay = benefit.get("payment") or {}
    if unverified is None:
        unverified = _map_unverified(policy)[0].get(benefit["benefit_id"], [])
    reasons, missing, review = [], [], []
    trig = _eval_trigger(benefit, facts)
    rem_amt, rem_n = _remaining(benefit, claim)
    status = None
    pstatus = policy.get("status", "unknown")
    if pstatus in INACTIVE:
        status = "not_eligible"; reasons.append(f"保單狀態為 {pstatus}")
    elif claim["status"] == "denied":
        status = "not_eligible"; reasons.append("此給付項目已被拒賠（請保留拒賠文件並由人員確認是否申覆）")
    elif (rem_amt == 0 or rem_n == 0) and claim["status"] != "paid":
        status = "not_eligible"; reasons.append("給付額度或次數已用罄")
    elif pclaim.get("exclusion_review") == "applies":
        status = "not_eligible"; reasons.append("人員已判定適用除外責任")
    elif trig["result"] is False:
        status = "not_eligible"; reasons.append("已知事實不符合條款給付條件")
    waiting_ok = None
    if status is None:
        w = benefit.get("waiting_period_days")
        issue, qd = _date(policy.get("issue_date"), "issue_date"), _date(facts.get("qualifying_date"), "qualifying_date")
        if w == 0:
            waiting_ok = True
        elif w is not None and issue and qd:
            waiting_ok = qd >= issue + timedelta(days=w)
            if not waiting_ok:
                status = "not_eligible"; reasons.append(f"符合條件日 {qd} 在等待期間（{w} 日）內")
        else:
            missing.append("waiting_period_days" if w is None else "issue_date / qualifying_date")
    if status is None and trig["result"] is None:
        status = "unknown"; reasons.append("資料不足，無法判斷是否符合給付條件")
    if status is None:
        approved = claim["status"] in ("approved", "paid")
        if not approved:
            if not src.get("verified"):
                missing.append("clause_source.verified")
            if facts.get("basis", "scenario_assumption") != "documented":
                reasons.append("事實為情境假設，非已核對之醫療文件")
                missing.append("documented medical evidence")
            if pclaim.get("exclusion_review", "not_reviewed") != "none_apply":
                missing.append("exclusion_review")
            missing += [m for m in trig["missing"] if m.startswith("specialist confirmation")]
        if pstatus == "unknown":
            missing.append("policy status")
        amount = claim["approved_amount_twd"] if claim["approved_amount_twd"] is not None else pay.get("amount_twd")
        if pay.get("mode") is None or amount is None:
            missing.append("payment amount / mode")
        if pay.get("mode") in ("reimbursement", "per_day"):
            reasons.append("實支實付或日額給付依實際單據或住院日數，無法作為確定現金流")
            missing.append("actual claimable expenses")
        if pay.get("mode") in ("monthly", "annual"):
            if benefit.get("requires_status_continuation") is None:
                missing.append("requires_status_continuation")
            if not _has_limit(pay):
                missing.append("benefit period / remaining limit")
        if pay.get("mode") in CASHFLOW_MODES:
            if benefit.get("elimination_period_days") is None:
                missing.append("elimination_period_days")
            elif benefit["elimination_period_days"] > 0 and benefit.get("elimination_requires_continuous_eligibility") is None:
                missing.append("elimination_requires_continuous_eligibility")
        if any(r["kind"] == "other" for r in trig["conditions"]):
            missing.append("manual review of non-standard condition")
        missing += [f"unverified:{u}" for u in unverified]
        waived = ("issue_date / qualifying_date", "waiting_period_days") if approved else ()
        blocking = [m for m in missing if m not in waived]
        status = "potentially_eligible" if blocking else "confirmed"
        if unverified:
            reasons.append(f"關鍵欄位尚未核對：{unverified}")
        if approved and status == "potentially_eligible":
            reasons.append("保險公司已核准，但金額、時程或其他關鍵欄位仍未確認")
        if status == "confirmed":
            reasons.append("保險公司已核准理賠" if approved else "條款、文件、除外責任、金額與時程均已確認（尚未核准理賠）")
    if status in ("potentially_eligible", "unknown"):
        review.append("向保險公司確認理賠資格、給付金額與時程，並保存條款原文頁次")
    if any(r["kind"] in ("adl_min_count", "cdr_min", "mmse_max") and r["result"] is not None for r in trig["conditions"]):
        review.append("ADL／CDR／MMSE 定義依各保單條款，需由人員核對評估量表、評估者資格與持續期間")
    return {"benefit_id": benefit["benefit_id"], "label": benefit.get("label"), "status": status,
            "claim_status": claim["status"], "claim": claim,
            "trigger_met": trig["result"] is True, "trigger_evaluation": trig["conditions"],
            "missing": sorted(set(trig["missing"] + missing)), "unverified": list(unverified),
            "reasons": reasons, "human_review": review,
            "clause_basis": {"document": src.get("document"), "version": src.get("version"),
                             "clause_ref": benefit.get("clause_ref"), "verified": bool(src.get("verified"))},
            "payment": {"mode": pay.get("mode"), "amount_twd": pay.get("amount_twd"),
                        "approved_amount_twd": claim["approved_amount_twd"],
                        "remaining_total_twd": rem_amt, "remaining_payments": rem_n,
                        "benefit_period_months": pay.get("benefit_period_months"),
                        "unlimited_while_eligible": pay.get("unlimited_while_eligible"),
                        "elimination_period_days": benefit.get("elimination_period_days"),
                        "elimination_requires_continuous_eligibility": benefit.get("elimination_requires_continuous_eligibility"),
                        "waiting_period_days": benefit.get("waiting_period_days")},
            "exclusions": benefit.get("exclusions") or []}


def evaluate_policy(policy: dict, facts: dict) -> dict:
    """Agent tool: classify every benefit of one policy against one set of facts."""
    v = validate_policy(policy)
    _validate_facts(facts)
    results = [evaluate_benefit(policy, b, facts, v["unverified_by_benefit"].get(b["benefit_id"], []))
               for b in policy["benefits"]]
    return {"policy_id": policy["policy_id"], "name": policy.get("name"), "policy_type": policy["policy_type"],
            "policy_status": policy.get("status", "unknown"), "fact_basis": facts.get("basis", "scenario_assumption"),
            "benefits": results, "validation": v,
            "warnings": v["warnings"] + _type_warnings(policy["policy_type"])}


def _type_warnings(ptype: str) -> list:
    try:
        t = load_insurance_rules()["policy_types"].get(ptype, {})
    except (OSError, ValueError):
        return []
    return list(t.get("planning_warnings", []))


# ---------------------------------------------------------------- inputs for gap analysis
def _validate_phases(phases):
    if not isinstance(phases, list) or not phases:
        raise ValueError("phases must be a non-empty list")
    total, ids = 0, set()
    for i, p in enumerate(phases):
        if not isinstance(p, dict):
            raise ValueError(f"phases[{i}] must be an object")
        pid = p.get("phase_id")
        if not isinstance(pid, str) or not pid or pid in ids:
            raise ValueError(f"phases[{i}].phase_id must be a unique string")
        ids.add(pid)
        _int(p.get("months"), f"phases[{i}].months", allow_none=False, minimum=1)
        if "gross_care_monthly" not in p:
            raise ValueError(f"phases[{i}].gross_care_monthly is required (use 0 only if confirmed no care cost)")
        _int(p["gross_care_monthly"], f"phases[{i}].gross_care_monthly", allow_none=False)
        for k in ("living_monthly", "confirmed_public_offset_monthly"):
            _int(p.get(k, 0), f"phases[{i}].{k}", allow_none=False)
        _enum(p.get("care_cost_basis", "gross"), ("gross", "net_of_public"), f"phases[{i}].care_cost_basis")
        _validate_facts(p.get("facts") or {})
        total += p["months"]
    if total > MAX_MONTHS:
        raise ValueError("total phase months exceed 25-year engine horizon")
    return total


def _public_arrays(phases, month_phase, public_benefits, horizon, warnings):
    """Per-case monthly service offsets and cash-subsidy receipts. Raises on double deduction."""
    off = {c: [0] * horizon for c in CASES}
    cash = {c: [0] * horizon for c in CASES}
    legacy = [0] * horizon      # v1 field per month, kept separate so overlaps can be detected
    structured = [[] for _ in range(horizon)]  # structured service_offset ids per month (any approval status)
    detail = []
    idx = 0
    for i, p in enumerate(phases):  # v1-compatible field = approved service offset for the whole phase
        amt = p.get("confirmed_public_offset_monthly", 0)
        if amt:
            for m in range(idx, idx + p["months"]):
                legacy[m] = amt
                for c in CASES:
                    off[c][m] += amt
            detail.append({"benefit_id": f"{p['phase_id']}:confirmed_public_offset_monthly", "kind": "service_offset",
                           "approval_status": "approved", "counted_in": list(CASES),
                           "note": "v1 相容欄位，視為已核定之服務費用抵減"})
        idx += p["months"]
    if public_benefits is None:
        public_benefits = []
    if not isinstance(public_benefits, list):
        raise ValueError("public_benefits must be a list")
    seen = set()
    for i, pb in enumerate(public_benefits):
        w = f"public_benefits[{i}]"
        if not isinstance(pb, dict):
            raise ValueError(f"{w} must be an object")
        bid = pb.get("benefit_id")
        if not isinstance(bid, str) or not bid or bid in seen:
            raise ValueError(f"{w}.benefit_id must be a unique string")
        seen.add(bid)
        kind = _enum(pb.get("kind"), PUBLIC_KINDS, f"{w}.kind")
        src = _enum(pb.get("source", "other"), PUBLIC_SOURCES, f"{w}.source")
        if pb.get("approval_status") is None:
            warnings.append(f"{bid}: 未提供核定狀態（approval_status），僅列入 with_potential。")
            appr = "pending"
        else:
            appr = _enum(pb["approval_status"], ("approved", "pending"), f"{w}.approval_status")
        if src == "ltc_benefits.residential_month" and kind != "cash_subsidy":
            raise ValueError(f"{w}: 住宿式補助為事後撥付之現金補助，不可作為每月即時服務抵減")
        if src == "ltc_benefits.estimate_service" and kind != "service_offset":
            raise ValueError(f"{w}: estimate_service 結果為服務費用抵減，不是現金收入")
        ms = pb.get("module_status")
        if appr == "approved" and src.startswith("ltc_benefits.") and ms != "estimate_from_confirmed_inputs":
            # v1.2: an estimate from the LTC module counts only when the module itself confirms its inputs;
            # a missing module_status is treated as unconfirmed.
            warnings.append(f"{bid}: 來源 {src} 的模組狀態為 {ms if ms is not None else '未提供'}，"
                            "須為 estimate_from_confirmed_inputs 才可列入 baseline，改列 pending。")
            appr = "pending"
        elif appr == "approved" and ms not in (None, "estimate_from_confirmed_inputs"):
            warnings.append(f"{bid}: 模組狀態 {ms} 未依已核定資料試算，改列 pending。")
            appr = "pending"
        cases = list(CASES) if appr == "approved" else ["with_potential"]
        if kind == "service_offset":
            amt = _int(pb.get("monthly_amount_twd"), f"{w}.monthly_amount_twd", allow_none=False)
            s = _int(pb.get("start_month", 1), f"{w}.start_month", allow_none=False, minimum=1)
            e = _int(pb.get("end_month", horizon), f"{w}.end_month", allow_none=False, minimum=s)
            for m in range(s - 1, min(e, horizon)):
                structured[m].append(bid)
                for c in cases:
                    off[c][m] += amt
        else:
            pays = pb.get("payments")
            if not isinstance(pays, list) or not pays:
                raise ValueError(f"{w}.payments (actual receipt months) required for cash_subsidy")
            for j, x in enumerate(pays):
                if not isinstance(x, dict):
                    raise ValueError(f"{w}.payments[{j}] must be an object")
                mo = _int(x.get("month"), f"{w}.payments[{j}].month", allow_none=False, minimum=1)
                amt = _int(x.get("amount_twd"), f"{w}.payments[{j}].amount_twd", allow_none=False)
                if mo <= horizon:
                    for c in cases:
                        cash[c][mo - 1] += amt
        detail.append({"benefit_id": bid, "kind": kind, "source": src, "approval_status": appr, "counted_in": cases,
                       "note": "服務費用抵減：降低當月自付照護費" if kind == "service_offset"
                       else "事後現金補助：只在實際撥付月份入帳"})
    for m in range(horizon):
        p = phases[month_phase[m]]
        if legacy[m] and structured[m]:
            # v1.2: the two inputs describe the same public LTC service subsidy; never add them together.
            raise ValueError(f"month {m + 1} (phase {p['phase_id']}): confirmed_public_offset_monthly 與 "
                             f"public_benefits service_offset {structured[m]} 同時適用，可能重複計算；"
                             "請只保留其中一種（建議改用 public_benefits）")
        top = max(off[c][m] for c in CASES)
        if top and p.get("care_cost_basis", "gross") == "net_of_public":
            raise ValueError(f"phase {p['phase_id']}: 照護費已是扣除補助後淨額，不可再扣公共服務抵減（重複扣除）")
        if top > p["gross_care_monthly"]:
            raise ValueError(f"month {m + 1}: public service offset {top} exceeds gross care cost "
                             f"{p['gross_care_monthly']} (pass gross, not net)")
    return off, cash, detail


def _one_offs(one_off_costs_twd, horizon):
    arr = [0] * horizon
    if isinstance(one_off_costs_twd, list):
        for i, x in enumerate(one_off_costs_twd):
            if not isinstance(x, dict):
                raise ValueError(f"one_off_costs[{i}] must be an object")
            mo = _int(x.get("month"), f"one_off_costs[{i}].month", allow_none=False, minimum=1)
            amt = _int(x.get("amount_twd"), f"one_off_costs[{i}].amount_twd", allow_none=False)
            if mo > horizon:
                raise ValueError(f"one_off_costs[{i}].month beyond horizon")
            arr[mo - 1] += amt
    else:
        arr[0] += _int(one_off_costs_twd, "one_off_costs_twd", allow_none=False)
    return arr


# ---------------------------------------------------------------- schedules
def _case_includes(case, ev, pay):
    """Is a benefit (evaluated at its anchor phase) counted in this case?"""
    if case == "with_potential":
        return ev["status"] in ("confirmed", "potentially_eligible")
    if ev["status"] != "confirmed":
        return False
    if case == "expected_claims":
        return True
    return _baseline_ready(ev["claim"], pay)


def _baseline_ready(c, pay):
    """v1.2: baseline needs an approved/paid claim, a payment schedule AND a confirmed amount: either the
    insurer-approved amount, or a human-verified flag that the approved amount equals the clause amount.
    Approval status alone is not enough."""
    if c["status"] not in ("approved", "paid") or c["next_payment_month"] is None:
        return False
    if c["approved_amount_twd"] is not None:
        return True
    return c.get("amount_verified_equals_clause") is True and pay.get("amount_twd") is not None


def _benefit_schedule(b, evs, month_phase, horizon, case, elapsed_days):
    """Monthly payment list [{'month','amount'}] for one benefit in one case, plus a note."""
    pay = b.get("payment") or {}
    mode = pay.get("mode")
    if mode not in CASHFLOW_MODES:
        return [], "非固定現金流（實支實付／日額／未知），不納入缺口計算"
    # v1.2: the anchor is the first phase that satisfies *this case* (a documented, confirmed phase may
    # follow an assumed one), not merely the first phase whose trigger appears met.
    anchor = next((i for i, e in enumerate(evs) if _case_includes(case, e, pay)), None)
    if anchor is None:
        first = next((e for e in evs if e["status"] in ("confirmed", "potentially_eligible")), None)
        if first is None:
            return [], "無任何階段符合給付條件"
        if (case == "baseline" and first["status"] == "confirmed"
                and first["claim"]["status"] in ("approved", "paid") and first["claim"]["next_payment_month"] is not None):
            return [], ("baseline 不納入：核准金額未確認（需 claim.approved_amount_twd，或人員核對後設定 "
                        "claim.amount_verified_equals_clause=true）；列入 expected_claims")
        return [], f"{case} 不納入（狀態 {first['status']}，理賠 {first['claim_status']}）"
    ev = evs[anchor]
    claim = ev["claim"]
    if mode == "lump_sum" and claim["status"] == "paid":
        return [], "一次金已給付，款項應已在客戶資產中，不列入未來現金流"
    amount = claim["approved_amount_twd"] if claim["approved_amount_twd"] is not None else pay.get("amount_twd")
    if amount is None:
        return [], "給付金額未知"
    notes = []
    # months that satisfy the trigger (later scenario phases may continue a benefit started earlier)
    q = [month_phase[m] >= anchor and evs[month_phase[m]]["status"] in ("confirmed", "potentially_eligible")
         for m in range(horizon)]
    start = month_phase.index(anchor)
    nm = claim["next_payment_month"]
    if claim["status"] in ("approved", "paid") and nm is not None:
        first = nm - 1
        notes.append(f"依保險公司核定，下次給付為第 {nm} 個月")
    else:
        elim = b.get("elimination_period_days")
        if elim is None:
            elim = 0
            notes.append("免責期未知，敏感度情境假設 0 日（樂觀）")
        credit = elapsed_days if anchor == 0 else 0
        need = math.ceil(max(elim - credit, 0) / DAYS_PER_MONTH)
        if credit and elim:
            notes.append(f"已扣除已經過之免責期 {min(credit, elim)} 日")
        rule = b.get("elimination_requires_continuous_eligibility")
        if need and rule is None:
            notes.append("條款未確認免責期內是否須持續符合，保守視為須持續符合")
        first = None
        if need == 0:
            first = next((m for m in range(start, horizon) if q[m]), None)
        elif rule is False:
            first = start + need  # right acquired at qualifying date; later status irrelevant for the first payment
        else:
            run = 0
            for m in range(start, horizon):
                run = run + 1 if q[m] else 0
                if run == need:
                    first = m + 1
                    break
            if first is None:
                notes.append("免責期內未持續符合條件，未取得給付權利")
        if first is None or first >= horizon:
            return [], "；".join(notes + ["規劃期間內未達給付時點"])
    rem_amt, rem_n = _remaining(b, claim)
    period = pay.get("benefit_period_months")
    cont = b.get("requires_status_continuation")
    if mode != "lump_sum" and cont is None:
        notes.append("未確認是否需持續符合狀態，保守視為需持續")
    sched, paid_n, paid_amt = [], 0, 0
    for m in range(first, horizon):
        if mode == "lump_sum" and sched:
            break
        if period is not None and m - first >= period:
            break
        if mode != "lump_sum" and cont is not False and not q[m]:
            notes.append(f"第 {m + 1} 個月起不再符合條件，定期給付停止")
            break
        if mode == "annual" and (m - first) % 12:
            continue
        if rem_n is not None and paid_n >= rem_n:
            break
        amt = amount if rem_amt is None else min(amount, rem_amt - paid_amt)
        if amt <= 0:
            break
        sched.append({"month": m + 1, "amount": amt})
        paid_n += 1
        paid_amt += amt
    if any(evs[month_phase[x["month"] - 1]]["status"] != ev["status"] for x in sched):
        notes.append("後續情境階段沿用給付，前提是條款狀態持續符合（需定期覆查）")
    return sched, "；".join(notes)


def _resolve_policy_events(policy, scheds):
    """Month-by-month event resolution inside one policy.

    Order within a month: every payment due that month is evaluated in the policy's benefit order;
    an exclusive group is won by the first benefit that actually pays (earliest month, then listing
    order); a payment flagged terminates_policy_on_payment ends the contract after that month, so
    same-month payments are still paid and all later months are dropped (clause-specific timing must
    be verified; see README).
    """
    order = {b["benefit_id"]: i for i, b in enumerate(policy["benefits"])}
    flags = {b["benefit_id"]: b for b in policy["benefits"]}
    events = sorted(((x["month"], order[bid], bid, x["amount"]) for bid, s in scheds.items() for x in s))
    kept = {bid: [] for bid in scheds}
    winners, dropped, ended = {}, [], None
    for month, _, bid, amt in events:
        if ended is not None and month > ended:
            dropped.append({"benefit_id": bid, "month": month, "reason": f"契約已於第 {ended} 個月終止"})
            continue
        g = flags[bid].get("exclusive_group")
        if g:
            if winners.setdefault(g, bid) != bid:
                dropped.append({"benefit_id": bid, "month": month, "reason": f"與 {winners[g]} 互斥（{g}）"})
                continue
        kept[bid].append({"month": month, "amount": amt})
        if flags[bid].get("terminates_policy_on_payment"):
            ended = month if ended is None else min(ended, month)
    return kept, dropped, ended


# ---------------------------------------------------------------- gap analysis
def analyze_coverage_gap(policies: list, phases: list, *, one_off_costs_twd=0, public_benefits=None,
                         as_of: str | None = None, surplus_policy: str = "not_carried") -> dict:
    """Agent tool: month-by-month care cash need net of public benefits and insurance.

    phases: ordered [{phase_id, months, gross_care_monthly (required), living_monthly,
            care_cost_basis ('gross'|'net_of_public'), confirmed_public_offset_monthly (v1),
            facts:{basis, adl_dependent_items, cdr, ...}}]
    public_benefits: [{benefit_id, kind 'service_offset'|'cash_subsidy', source, approval_status,
            module_status, monthly_amount_twd, start_month, end_month | payments:[{month, amount_twd}]}]
    one_off_costs_twd: int (month 1, v1) or [{month, amount_twd, label}]
    as_of: planning start date; with phase-1 documented qualifying_date it credits elapsed elimination days.
    surplus_policy: 'not_carried' (default, conservative) or 'carry_forward' for recurring benefits
            above that month's need. Lump sums and cash subsidies always carry forward.
    Amounts are integer TWD at today's value (no inflation; the existing engine applies it).
    """
    if not isinstance(policies, list):
        raise ValueError("policies must be a list")
    _enum(surplus_policy, SURPLUS_POLICIES, "surplus_policy")
    horizon = _validate_phases(phases)
    pids = [p.get("policy_id") if isinstance(p, dict) else None for p in policies]
    if len(set(pids)) != len(pids):
        raise ValueError("duplicate policy_id")
    month_phase = [i for i, p in enumerate(phases) for _ in range(p["months"])]
    warnings, missing_all, review = [], [], []
    one_off = _one_offs(one_off_costs_twd, horizon)
    off, cash, public_detail = _public_arrays(phases, month_phase, public_benefits, horizon, warnings)
    start_date = _date(as_of, "as_of")
    f0 = phases[0].get("facts") or {}
    qd = _date(f0.get("qualifying_date"), "facts.qualifying_date")
    elapsed_auto = (start_date - qd).days if (start_date and qd and f0.get("basis") == "documented"
                                               and start_date >= qd) else 0

    policy_out = []
    flows = {c: [] for c in CASES}
    dropped_all = {c: [] for c in CASES}
    for pol in policies:
        v = validate_policy(pol)
        warnings += [f"{pol['policy_id']}: {w}" for w in v["warnings"] + _type_warnings(pol["policy_type"])]
        per_benefit, bens = {}, []
        for b in pol["benefits"]:
            uv = v["unverified_by_benefit"].get(b["benefit_id"], [])
            evs = [evaluate_benefit(pol, b, ph.get("facts") or {}, uv) for ph in phases]
            per_benefit[b["benefit_id"]] = evs
            for r in evs:
                missing_all += [f"{pol['policy_id']}/{b['benefit_id']}: {m}" for m in r["missing"]]
                review += r["human_review"]
            bens.append({"benefit_id": b["benefit_id"], "label": b.get("label"),
                         "status_by_phase": [{"phase_id": ph["phase_id"], "status": r["status"], "missing": r["missing"],
                                              "reasons": r["reasons"], "trigger_evaluation": r["trigger_evaluation"]}
                                             for ph, r in zip(phases, evs)],
                         "current_status": evs[0]["status"], "claim_status": evs[0]["claim_status"],
                         "claim": evs[0]["claim"], "unverified": uv,
                         "clause_basis": evs[0]["clause_basis"], "payment": evs[0]["payment"],
                         "exclusions": evs[0]["exclusions"], "exclusive_group": b.get("exclusive_group"),
                         "terminates_policy_on_payment": b.get("terminates_policy_on_payment", False),
                         "cashflow": {}})
        for case in CASES:
            scheds, notes = {}, {}
            for b in pol["benefits"]:
                elapsed = b.get("elimination_elapsed_days")
                s, n = _benefit_schedule(b, per_benefit[b["benefit_id"]], month_phase, horizon, case,
                                         elapsed if elapsed is not None else elapsed_auto)
                scheds[b["benefit_id"]], notes[b["benefit_id"]] = s, n
            kept, dropped, ended = _resolve_policy_events(pol, scheds)
            dropped_all[case] += [{"policy_id": pol["policy_id"], **d} for d in dropped]
            for entry, b in zip(bens, pol["benefits"]):
                s = kept[b["benefit_id"]]
                entry["cashflow"][case] = {"counted": bool(s), "total_twd": sum(x["amount"] for x in s),
                                           "first_month": s[0]["month"] if s else None,
                                           "last_month": s[-1]["month"] if s else None,
                                           "note": notes[b["benefit_id"]]}
                if s:
                    flows[case].append({"policy_id": pol["policy_id"], "benefit_id": b["benefit_id"],
                                        "mode": b["payment"]["mode"], "schedule": s})
            if ended is not None:
                warnings.append(f"{pol['policy_id']}（{case}）：契約於第 {ended} 個月因給付而終止，之後同保單給付不計。")
        policy_out.append({"policy_id": pol["policy_id"], "name": pol.get("name"), "policy_type": pol["policy_type"],
                           "policy_status": pol.get("status", "unknown"), "validation": v, "benefits": bens})

    cases = {c: _timeline(phases, month_phase, flows[c], one_off, off[c], cash[c], surplus_policy, dropped_all[c])
             for c in CASES}
    unknown = [f"{p['policy_id']}/{b['benefit_id']}" for p in policy_out for b in p["benefits"]
               if all(s["status"] == "unknown" for s in b["status_by_phase"])]
    if any((ph.get("facts") or {}).get("basis", "scenario_assumption") != "documented" for ph in phases):
        warnings.append("部分照護階段的失能／認知資料為情境假設；這些階段起算的保險給付不列入基準方案。")
    if unknown:
        warnings.append(f"下列給付資料不足無法判斷，未計入任何情境：{unknown}")
    warnings += ["baseline 只計入保險公司已核准（或已在給付中）且金額與下次給付月份已確認的給付；"
                 "符合條款但未核准者列在 expected_claims。",
                 "一次性給付只在給付月份入帳一次，不攤成每月收入，也不能回補給付前的支出；資金缺口以逐月累積需求的最高點計算。",
                 "未確認給付不得當作保證收入；with_potential 僅為敏感度分析。",
                 "公共長照服務抵減只接受已核定資料試算；住宿式補助等事後現金補助只在實際撥付月份入帳。",
                 "本模組不判定理賠、不判定意思能力；正式結論由理專及保險公司確認。"]
    base = cases["baseline"]
    out = {"module_version": MODULE_VERSION, "horizon_months": horizon, "as_of": as_of,
           "surplus_policy": surplus_policy, "phases_input": phases, "public_benefits": public_detail,
           "policies": policy_out, **cases,
           "uncertainty": {
               "gap_difference_twd": base["funding_gap_twd"] - cases["with_potential"]["funding_gap_twd"],
               "pending_claims_effect_twd": base["funding_gap_twd"] - cases["expected_claims"]["funding_gap_twd"],
               "unknown_benefits": unknown,
               "explanation": "gap_difference = baseline − with_potential（所有未確認給付造成的不確定性）；"
                              "pending_claims_effect = baseline − expected_claims（尚未核准之理賠的影響）。"},
           "for_existing_engine": {
               "care_monthly": max((x["monthly_shortfall_twd"] for x in base["by_phase"]), default=0),
               "care_years": math.ceil(horizon / 12),
               "one_off_reserve_twd": sum(one_off),
               "lump_sum_confirmed_twd": base["lump_sum_insurance_twd"],
               "required_capital_twd": base["funding_gap_twd"],
               "monthly_net_cash_need_twd": [r["net_cash_need_twd"] for r in base["monthly_cashflow"]],
               "note": "planning.plan 與 care_scenarios.care_budget 假設每月固定支出；care_monthly 取各階段基準缺口最高月額"
                       "作保守輸入，一次性費用與一次性保險給付另列，不攤入每月。STEP 4 請改用 monthly_net_cash_need_twd 逐月序列。"},
           "missing_data": sorted(set(missing_all)),
           "human_review_required": sorted(set(review)) + ["理專人工審核全部規劃結論"],
           "warnings": warnings,
           "sources": load_insurance_rules().get("sources", {})}
    json.dumps(out)  # guarantee JSON-serializable
    return out


def _timeline(phases, month_phase, flows, one_off, off, cash, surplus_policy, dropped):
    n = len(month_phase)
    rec, lump = [0] * n, [0] * n
    for f in flows:
        target = lump if f["mode"] in ("lump_sum", "annual") else rec
        for x in f["schedule"]:
            target[x["month"] - 1] += x["amount"]
    rows, cum, peak = [], 0, 0
    for m in range(n):
        p = phases[month_phase[m]]
        gross, living = p["gross_care_monthly"], p.get("living_monthly", 0)
        need = gross + living - off[m]
        used = min(rec[m], need) if surplus_policy == "not_carried" else rec[m]
        surplus = max(rec[m] - need, 0)
        net = need + one_off[m] - used - lump[m] - cash[m]
        cum += net
        peak = max(peak, cum)
        rows.append({"month": m + 1, "phase_id": p["phase_id"], "gross_care_twd": gross, "living_twd": living,
                     "public_service_offset_twd": off[m], "public_cash_subsidy_twd": cash[m],
                     "recurring_insurance_twd": rec[m], "lump_and_annual_insurance_twd": lump[m],
                     "one_off_expense_twd": one_off[m], "net_need_before_insurance_twd": need,
                     "monthly_shortfall_twd": max(need - rec[m], 0),
                     "recurring_surplus_twd": surplus,
                     "recurring_surplus_unused_twd": surplus if surplus_policy == "not_carried" else 0,
                     "net_cash_need_twd": net, "cumulative_net_need_twd": cum,
                     "required_capital_to_date_twd": peak})
    short = [r["monthly_shortfall_twd"] for r in rows]
    by_phase, idx = [], 0
    for p in phases:
        sl = slice(idx, idx + p["months"])
        by_phase.append({"phase_id": p["phase_id"], "months": p["months"],
                         "net_need_monthly_twd": rows[idx]["net_need_before_insurance_twd"],
                         "recurring_insurance_twd": sum(rec[sl]),
                         "monthly_shortfall_twd": max(short[sl]),
                         "shortfall_total_twd": sum(short[sl]),
                         "lump_sum_insurance_twd": sum(lump[sl]),
                         "public_cash_subsidy_twd": sum(cash[sl])})
        idx += p["months"]
    total_need = sum(r["net_need_before_insurance_twd"] for r in rows) + sum(one_off)
    before_lumps = sum(short) + sum(one_off)
    return {"total_need_twd": total_need, "recurring_insurance_twd": sum(rec),
            "lump_sum_insurance_twd": sum(lump), "public_cash_subsidy_twd": sum(cash),
            "one_off_costs_twd": sum(one_off),
            "shortfall_before_lump_sums_twd": before_lumps,
            "funding_gap_twd": peak,
            "funding_gap_ignoring_timing_twd": max(before_lumps - sum(lump) - sum(cash), 0),
            "ending_cumulative_need_twd": cum,
            "unused_recurring_surplus_twd": sum(r["recurring_surplus_unused_twd"] for r in rows),
            "by_phase": by_phase, "monthly_shortfall": short, "monthly_cashflow": rows,
            "benefits_counted": [{"policy_id": f["policy_id"], "benefit_id": f["benefit_id"], "mode": f["mode"],
                                  "total_twd": sum(x["amount"] for x in f["schedule"]),
                                  "months": [f["schedule"][0]["month"], f["schedule"][-1]["month"]]} for f in flows],
            "benefits_dropped_by_policy_rules": dropped,
            "method": "每月淨現金需求 = 毛照護費 + 生活費 − 公共服務抵減 + 一次性支出 − 定期保險給付（依 surplus_policy）"
                      " − 一次性/年度保險給付 − 公共現金補助；資金缺口（funding_gap_twd）= 累積淨需求的最高點，"
                      "即期初需準備的資金（未計利息與通膨）。funding_gap_ignoring_timing_twd 為忽略時間的總額，僅供對照。"}


# ---------------------------------------------------------------- agent tools
TOOL_SPECS = [
    {"toolSpec": {"name": "insurance_evaluate_policy",
                  "description": "依保單條款（由理專自保單原文輸入）比對客戶已知或情境假設的 ADL、CDR、MMSE、診斷、失能等級、重大傷病證明等資料，回傳每個給付項目的資格狀態（confirmed / potentially_eligible / not_eligible / unknown）、理賠狀態、條款依據、未核對欄位、缺少資料與需人工確認事項。不判定理賠。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "policy": {"type": "object", "description": "保單結構，見 README_insurance_analysis.md"},
                      "facts": {"type": "object", "description": "被保險人資料；basis 為 documented 或 scenario_assumption"}},
                      "required": ["policy", "facts"]}}}},
    {"toolSpec": {"name": "insurance_coverage_gap",
                  "description": "依照護階段、公共長照給付（服務抵減／事後現金補助）與既有保單，逐月計算淨現金需求與資金缺口，分 baseline（已核准且核准金額與給付月份已確認之理賠；公共給付須已核定且模組狀態已確認，階段舊欄位與 service_offset 不得同月併用）、expected_claims（符合條款未核准）、with_potential（含可能符合）三種情境；一次性給付只在給付月入帳。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "policies": {"type": "array", "items": {"type": "object"}},
                      "phases": {"type": "array", "items": {"type": "object"}},
                      "public_benefits": {"type": "array", "items": {"type": "object"}},
                      "one_off_costs_twd": {"description": "整數（第 1 個月）或 [{month, amount_twd, label}]"},
                      "as_of": {"type": "string", "description": "規劃起始日 YYYY-MM-DD"},
                      "surplus_policy": {"type": "string", "enum": list(SURPLUS_POLICIES)}},
                      "required": ["policies", "phases"]}}}},
    {"toolSpec": {"name": "insurance_reference_rules",
                  "description": "查詢保單類型的比對要點、觸發條件種類與資料來源（參考用，非個別保單條款）。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "policy_type": {"type": "string", "enum": list(POLICY_TYPES)}}}}}},
]


def dispatch(name: str, args: dict) -> dict:
    """Tool router for LangGraph / Bedrock. Errors are returned, not raised."""
    try:
        if name == "insurance_evaluate_policy":
            return evaluate_policy(args["policy"], args["facts"])
        if name == "insurance_coverage_gap":
            return analyze_coverage_gap(args["policies"], args["phases"],
                                        one_off_costs_twd=args.get("one_off_costs_twd", 0),
                                        public_benefits=args.get("public_benefits"),
                                        as_of=args.get("as_of"),
                                        surplus_policy=args.get("surplus_policy", "not_carried"))
        if name == "insurance_reference_rules":
            r = load_insurance_rules()
            pt = args.get("policy_type")
            if pt:
                return {"policy_type": pt, "rule": r["policy_types"].get(pt), "trigger_kinds": r["trigger_kinds"],
                        "sources": r["sources"]}
            return r
        return {"error": f"unknown tool {name}"}
    except (KeyError, ValueError, TypeError) as e:
        return {"error": str(e), "tool": name}
