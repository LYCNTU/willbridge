"""共同工具層（第二批）：/api/tool、/api/agent 與 Bedrock Agent 共用同一套客戶識別、工具白名單、調度與計算。

原則
- 客戶識別（client_id、member_id、scenario_id）只由後端依顧問選取設定（resolve_context），工具參數不得指定或覆寫；
  ToolSession 綁定一位客戶，結束即丟棄，不跨客戶沿用任何資料或結果。
- 快速模式（models.Client：林董、陳董）與家戶詳細模式（張姓案例）工具分開；呼叫不屬於該模式的工具會回傳結構化錯誤。
- 詳細模式的照護資金一律由 care_pipeline 產生 CareFundingResult（後端產生、同一 session 內快取），product_sets 只使用
  該結果；工具參數不接受 CareFundingResult、保單、照護階段、事實或政府給付資料。
- 每個工具結果都附 amounts：金額、欄位、單位、客戶、成員、情境、結果 ID 與版本（ref 如 R3），供回答引用與驗證。
- 失敗時回傳 {ok: false, error: {code, message}}，不以其他客戶資料或估算替代。本模組不執行任何金融交易。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from . import behavior, care_costs, estate, execution, incapacity, ltc_benefits, tax_risk, trigger
from . import care_pipeline as cp
from . import client_profile as cpf
from . import insurance_analysis as ins
from . import product_sets as ps
from .models import Approval, Client, TriggerEvent
from .planning import plan as planning_plan

TOOLKIT_VERSION = "toolkit/0.1 (2026-12-03)"
LEGACY_DEMO_CLIENT_ID = "C-0001"  # 只供 agent.dispatch / load_client（離線腳本與既有測試），API 與 Agent 不使用
QUICK, DETAILED = "quick", "detailed"
FORBIDDEN_ARGS = ("client_id", "member_id", "scenario_id", "client", "case", "case_id", "care_funding",
                  "care_funding_result", "policies", "policy", "phases", "facts", "public_benefits", "records")
HEALTH = ("healthy", "early_cognitive", "unknown")
ALWAYS_REVIEW = "所有結果需顧問人工審核；本系統不執行任何金融交易、不撥款、不下單。"
ERROR_INSTRUCTION = "請向顧問說明工具失敗原因與缺少的資料；不得自行估算金額，也不得改用其他客戶的資料。"


class ToolError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# ---------------------------------------------------------------- context & session
def resolve_context(client_id, member_id=None, scenario_id=None) -> dict:
    """Validated client context chosen by the advisor (never by the model)."""
    try:
        p = cpf.load_client_profile(client_id)
    except ValueError as e:
        raise ToolError("client_invalid", str(e)) from None
    if p["mode"] == QUICK:
        if member_id is not None or scenario_id is not None:
            raise ToolError("context_invalid", "快速模式客戶不接受 member_id／scenario_id")
        return {"client_id": p["client_id"], "label": p["label"], "mode": QUICK, "member_id": None,
                "member_label": None, "scenario_id": None, "scenario_label": None}
    case = p["data"]
    if not isinstance(member_id, str) or not member_id:
        raise ToolError("context_invalid", "家戶詳細模式必須指定 member_id")
    if not isinstance(scenario_id, str) or not scenario_id:
        raise ToolError("context_invalid", "家戶詳細模式必須指定 scenario_id")
    m = next((x for x in case.get("members") or [] if x.get("id") == member_id), None)
    if m is None or m.get("role") not in cp.CLIENT_ROLES:
        raise ToolError("context_invalid", f"member_id {member_id} 不是此案例的客戶成員")
    ov = next((o for o in case.get("simulation_overlays") or [] if o.get("id") == scenario_id), None)
    if ov is None:
        raise ToolError("context_invalid", f"找不到照護情境 {scenario_id}")
    if ov.get("member") != member_id:
        raise ToolError("context_invalid", f"照護情境 {scenario_id} 屬於 {ov.get('member')}，不是 {member_id}")
    return {"client_id": p["client_id"], "label": p["label"], "mode": DETAILED, "member_id": member_id,
            "member_label": m.get("label"), "scenario_id": scenario_id, "scenario_label": ov.get("label")}


class ToolSession:
    """One advisor-selected client for one request / conversation. Never shared across clients."""

    def __init__(self, ctx: dict):
        self._ctx = copy.deepcopy(ctx)
        self._ledger = []
        self._cache = {}

    @property
    def ctx(self) -> dict:
        return copy.deepcopy(self._ctx)

    @property
    def ledger(self) -> list:
        return copy.deepcopy(self._ledger)

    def profile(self) -> dict:
        if "profile" not in self._cache:
            self._cache["profile"] = cpf.load_client_profile(self._ctx["client_id"])
        return copy.deepcopy(self._cache["profile"])

    def case(self) -> dict:
        return self.profile()["data"]

    def quick_client(self) -> Client:
        return cpf.load_quick_client(self._ctx["client_id"])

    def care_funding(self, growth: float, stress: float) -> dict:
        """Backend-generated CareFundingResult, cached per (growth, stress) inside this session only."""
        cache = self._cache.setdefault("care_funding", {})
        key = (growth, stress)
        if key not in cache:
            c = self._ctx
            cache[key] = cp.build_care_funding(self.case(), client_id=c["client_id"], member_id=c["member_id"],
                                               scenario_id=c["scenario_id"], care_cost_growth=growth,
                                               care_growth_stress_rate=stress)
        return copy.deepcopy(cache[key])

    def register(self, tool, data, result_id, version, basis) -> list:
        refs = []
        for path, value in _money_leaves(data):
            ref = f"R{len(self._ledger) + 1}"
            e = {"ref": ref, "tool": tool, "field": path, "value": value, "unit": "TWD",
                 "value_basis": _basis_for(path, basis), "client_id": self._ctx["client_id"],
                 "member_id": self._ctx["member_id"], "scenario_id": self._ctx["scenario_id"],
                 "result_id": result_id, "version": version}
            self._ledger.append(e)
            refs.append({"ref": ref, "field": path, "value": value, "unit": "TWD", "value_basis": e["value_basis"]})
        return refs


def public_context(ctx: dict) -> dict:
    return {k: ctx.get(k) for k in ("client_id", "label", "mode", "member_id", "member_label", "scenario_id",
                                    "scenario_label")}


def pending_confirmations(session: ToolSession) -> list:
    p = session.profile()
    out = []
    d = cpf.known_discrepancies(p["client_id"])
    if d and d.get("items"):
        out.append(f"{p['label']} 的資料與前端 hncb.html 有 {len(d['items'])} 項差異（"
                   f"{'、'.join(i['field'] for i in d['items'])}），待組員確認；本工具以 {d['primary_source']} 計算。")
    for f in p.get("unknown_fields", []):
        out.append(f"{f} 資料未提供（未知，不代表沒有），涉及此欄位的規劃待確認。")
    if p["mode"] == QUICK and p.get("health_status") == "unknown":
        out.append("客戶資料未載明健康與意思能力狀態（未知）。")
    return out


# ---------------------------------------------------------------- amounts & provenance
MONEY_KEYS = {"market_value", "taxable_value", "affected_value", "total_value", "tax", "gross_estate", "net_taxable",
              "deemed_gifts_added", "deemed_gifts", "trust_total", "cash", "fund", "reserve", "need_pv", "trust_fee",
              "fund_fee", "total_annual", "trust_aum", "fund_aum_in_trust", "gap", "estate_tax", "estate_tax_conservative",
              "safe_insurance_cash", "new_policy", "reserve_in_trust", "extra_tax", "insurance_cash_to_heirs", "amount",
              "sum_assured", "premium_paid", "monthly_care_budget", "care_monthly", "low", "high", "deposit",
              "foreign_bond", "liabilities"}
MONEY_PARENTS = {"deductions"}


def _is_money(key, parent):
    return key.endswith("_twd") or key in MONEY_KEYS or parent in MONEY_PARENTS


def _money_leaves(obj, path="", parent=""):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else str(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                if _is_money(str(k), parent):
                    out.append((p, v))
            elif isinstance(v, (dict, list)):
                out += _money_leaves(v, p, str(k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, (dict, list)):
                out += _money_leaves(v, f"{path}.{i}", parent)
    return out


def _basis_for(path, default):
    if "bank_revenue" in path:
        return "bank_revenue_estimate_assumed_rates"
    if "approximation" in path:
        return "approximation_not_detailed"
    if "nominal" in path:
        return "nominal_with_care_cost_growth"
    return default


_UNITS = {"億": 10 ** 8, "千萬": 10 ** 7, "百萬": 10 ** 6, "萬": 10 ** 4, "千": 10 ** 3}
_AMOUNT_RE = re.compile(r"(NT\$\s*|新臺幣\s*|新台幣\s*)?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(億|千萬|百萬|萬|千)?\s*(元)?"
                        r"(?:\s*\[(R\d+)\])?")


def verify_answer_amounts(text: str, ledger: list) -> dict:
    """Every amount in the answer (a number with 元／萬／億／NT$) must cite a ledger ref [R#] of this session,
    and the stated value must match the cited value within display rounding. Derived or uncited amounts fail."""
    refs = {e["ref"]: e for e in ledger}
    issues, checked = [], 0
    for m in _AMOUNT_RE.finditer(text or ""):
        prefix, ip, dec, unit, yuan, ref = m.groups()
        if not (prefix or unit or yuan):
            continue
        checked += 1
        mult = _UNITS.get(unit, 1)
        try:
            stated = Decimal(ip.replace(",", "") + (f".{dec}" if dec else "")) * mult
        except InvalidOperation:
            issues.append({"text": m.group(0).strip(), "reason": "unparsable"})
            continue
        tol = (Decimal(mult) / (Decimal(10) ** len(dec or "")) / 2) if mult > 1 else Decimal("0.5")
        if not ref:
            issues.append({"text": m.group(0).strip(), "reason": "missing_citation"})
            continue
        e = refs.get(ref)
        if e is None:
            issues.append({"text": m.group(0).strip(), "reason": "unknown_reference", "ref": ref})
            continue
        if e["unit"] != "TWD":
            issues.append({"text": m.group(0).strip(), "reason": "not_an_amount", "ref": ref})
            continue
        if abs(stated - Decimal(str(e["value"]))) > tol:
            issues.append({"text": m.group(0).strip(), "reason": "value_mismatch", "ref": ref, "cited_value": e["value"]})
    return {"status": "passed" if not issues else "failed", "checked": checked, "issues": issues,
            "rule": "回答中每個金額都必須以 [R#] 引用本次工具結果，且數值與引用值在顯示位數內一致；不可自行加總或推算新金額。"}


def _rid(prefix, ctx, name, args, version):
    s = json.dumps({"ctx": public_context(ctx), "tool": name, "args": args, "v": version}, sort_keys=True,
                   ensure_ascii=False, default=str)
    return f"{prefix}-{hashlib.sha256(s.encode('utf-8')).hexdigest()[:16]}"


# ---------------------------------------------------------------- argument validators
def _v_num(lo, hi):
    def f(v, n):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ToolError("invalid_argument", f"{n} 必須是 {lo} 到 {hi} 的數字")
        return v
    return f


def _v_int(lo, hi):
    def f(v, n):
        if type(v) is not int or not lo <= v <= hi:
            raise ToolError("invalid_argument", f"{n} 必須是 {lo} 到 {hi} 的整數")
        return v
    return f


def _v_bool(v, n):
    if type(v) is not bool:
        raise ToolError("invalid_argument", f"{n} 必須是 true 或 false")
    return v


def _v_enum(options):
    def f(v, n):
        if v not in options:
            raise ToolError("invalid_argument", f"{n} 必須是 {list(options)} 之一")
        return v
    return f


def _v_str(v, n):
    if not isinstance(v, str) or not v or len(v) > 100:
        raise ToolError("invalid_argument", f"{n} 必須是 1 到 100 字元的字串")
    return v


def _v_date(v, n):
    try:
        date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ToolError("invalid_argument", f"{n} 必須是 YYYY-MM-DD") from None
    return v


def _v_moves(v, n):
    if not isinstance(v, dict) or not v or len(v) > 50:
        raise ToolError("invalid_argument", f"{n} 必須是資產 id → 金額（元）的物件")
    for k, x in v.items():
        if not isinstance(k, str) or type(x) is not int or x <= 0:
            raise ToolError("invalid_argument", f"{n}.{k} 必須是正整數金額（元）")
    return v


def _v_dir_list(v, n):
    if not isinstance(v, list) or not v or any(x not in ps.DIRECTIONS for x in v) or len(set(v)) != len(v):
        raise ToolError("invalid_argument", f"{n} 必須是 {list(ps.DIRECTIONS)} 的不重複子集合")
    return v


PS_PARAM_BLOCKED = ("care_cost_growth", "care_growth_stress_rate", "mc_sims", "max_replans")


def _v_ps_params(v, n):
    if not isinstance(v, dict):
        raise ToolError("invalid_argument", f"{n} 必須是物件")
    allowed = set(ps.load_rules()["parameters"]) - set(PS_PARAM_BLOCKED)
    bad = [k for k in v if k not in allowed]
    if bad:
        raise ToolError("invalid_argument", f"{n} 不支援 {bad}（照護成長率請用 care_cost_growth 參數；模擬次數由系統設定）")
    for k, x in v.items():
        if not (x is None or isinstance(x, (int, float, str)) and not isinstance(x, bool)):
            raise ToolError("invalid_argument", f"{n}.{k} 型別不支援")
    return v


def _v_items(v, n):
    if not isinstance(v, list) or not v or len(v) > 30:
        raise ToolError("invalid_argument", f"{n} 必須是 1 到 30 項的 [{{id, quantity}}]")
    for i, x in enumerate(v):
        if not isinstance(x, dict) or set(x) != {"id", "quantity"}:
            raise ToolError("invalid_argument", f"{n}[{i}] 必須只有 id 與 quantity")
    return v


def _v_raw(v, n):
    if isinstance(v, (dict, list)):
        raise ToolError("invalid_argument", f"{n} 必須是單一值")
    return v


def _check_args(args, schema):
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("invalid_argument", "工具參數必須是物件")
    bad = [k for k in args if k in FORBIDDEN_ARGS]
    if bad:
        raise ToolError("forbidden_argument", f"不可由工具參數指定 {bad}：客戶、成員、情境與計算資料由系統依顧問選取設定，"
                                              "不接受外部提供的保單、照護階段或計算結果")
    unknown = [k for k in args if k not in schema]
    if unknown:
        raise ToolError("invalid_argument", f"不支援的參數 {unknown}")
    return {k: schema[k](v, k) for k, v in copy.deepcopy(args).items()}


def _growth(args):
    return (cp._rate(args.get("care_cost_growth", cp.DEFAULT_CARE_COST_GROWTH), "care_cost_growth"),
            cp._rate(args.get("care_growth_stress_rate", cp.DEFAULT_CARE_GROWTH_STRESS), "care_growth_stress_rate"))


GROWTH_ARGS = {"care_cost_growth": _v_num(0, 0.2), "care_growth_stress_rate": _v_num(0, 0.2)}


# ---------------------------------------------------------------- quick-mode tools (team's original 8)
def _read_extra(extras, key, label):
    p = extras.get(key)
    if p is None:
        raise ToolError("missing_data", f"此客戶沒有{label}資料；不會改用其他客戶的資料")
    return json.loads(p.read_text(encoding="utf-8"))


def quick_raw(name, args, c, extras, *, default_health):
    """Original agent.dispatch logic, with the client and its own demo files passed in explicitly."""
    if name == "plan_trust":
        goals = {k: args[k] for k in ("care_monthly", "care_years", "success_target", "keep_home") if k in args}
        r = planning_plan(c, goals=goals, health=args.get("health", default_health), assumptions={"sims": 500})
        r["simulation"] = {k: v for k, v in r["simulation"].items() if k != "bands"}
        return r
    if name == "incapacity_stress_test":
        if args.get("move_to_trust"):
            moves = {k: int(v) for k, v in args["move_to_trust"].items()}
            return incapacity.stress_test(incapacity.apply_plan(c, moves))
        if args.get("with_plan"):
            plan = _read_extra(extras, "plan", "既有信託規劃")
            return incapacity.stress_test(incapacity.apply_plan(c, plan["move_to_trust"]))
        return incapacity.stress_test(c)
    if name == "estate_tax_estimate":
        d = date.fromisoformat(args["death_date"]) if args.get("death_date") else date.today()
        r = estate.estimate_estate_tax(c, d)
        risky = tuple(p.id for p, l in zip(c.policies, tax_risk.lint_policies(c, d)) if l["risk"] == "高")
        cons = estate.estimate_estate_tax(c, d, include_policies=risky)
        return {"estate_tax": r.to_dict(), "liquidity": estate.liquidity_check(c, r.tax),
                "conservative": {"if_taxed_policies": risky, "tax": cons.tax, "extra_tax": cons.tax - r.tax}}
    if name == "tax_risk_lint":
        return {"policies": tax_risk.lint_policies(c), "gifts": tax_risk.lint_gifts(c)}
    if name == "check_action":
        if args["action"] == "monthly_payout":
            return {"action": "monthly_payout", "allowed": True, "reason": "依信託契約約定撥付，仍需受託人覆核"}
        return tax_risk.check_action(args["action"], args["incapacitated"], args.get("in_trust", False))
    if name == "trigger_verify":
        raw = _read_extra(extras, "triggers", "觸發事件")[args["scenario"]]
        ev, ap = [TriggerEvent(**e) for e in raw["events"]], [Approval(**a) for a in raw["approvals"]]
        d = trigger.evaluate(ev, ap, all_contacts=c.wishes.designated_contacts)
        return {"decision": d.__dict__, "execution_plan": execution.execution_plan(c, d.state)}
    if name == "behavior_scan":
        tx = _read_extra(extras, "transactions", "交易紀錄")
        return {"signals": behavior.scan(tx["history"], tx["recent"])}
    if name == "search_hua_nan_products":
        db = json.loads(ps.CATALOG.read_text(encoding="utf-8"))
        stage_map = {"healthy": 1, "health_change": 2, "incapacitated": 3}
        items = db["products"]
        if args.get("stage") in stage_map:
            s = stage_map[args["stage"]]
            items = [p for p in items if s in (p.get("stage") or [])]
        if args.get("keyword"):
            kw = args["keyword"]
            items = [p for p in items if kw in p["name"] or kw in p.get("purpose", "") or kw in p.get("unit", "")]
        return {"count": len(items), "note": "只能使用以下華南現有產品與名稱，優先基金與保險；費率與限制依華南公告。",
                "products": [{"name": p["name"], "unit": p["unit"], "purpose": p["purpose"],
                              "stage": p.get("stage"), "sources": [s["t"] for s in p.get("sources", [])]} for p in items]}
    return {"error": f"unknown tool {name}"}


def legacy_dispatch(name: str, args: dict) -> dict:
    """agent.dispatch 的相容實作：明確綁定林董示範資料（LEGACY_DEMO_CLIENT_ID），只供離線腳本與既有測試。"""
    c = Client.from_json(cpf.DATA / cpf.REGISTRY[LEGACY_DEMO_CLIENT_ID]["file"])
    return quick_raw(name, args, c, cpf.client_extras(LEGACY_DEMO_CLIENT_ID), default_health="early_cognitive")


def _quick_tool(name, needs_client=True):
    def fn(args, s):
        review = []
        c = s.quick_client() if needs_client else None
        a = dict(args)
        if name == "plan_trust":
            known = s.profile().get("health_status", "unknown")
            if "health" in a:
                if a["health"] != known:
                    review.append(f"健康狀態 {a['health']} 由對話情境指定，客戶資料為 {known}；結果僅為情境試算")
            else:
                a["health"] = known if known in HEALTH else "unknown"
        if name == "incapacity_stress_test" and a.get("move_to_trust"):
            ids = {x.id for x in c.assets}
            unknown = [k for k in a["move_to_trust"] if k not in ids]
            if unknown:
                raise ToolError("invalid_argument", f"move_to_trust 含此客戶沒有的資產 {unknown}")
        extras = cpf.client_extras(s.ctx["client_id"])
        return quick_raw(name, a, c, extras, default_health="unknown"), {"basis": "tool_output", "review": review}
    return fn


# ---------------------------------------------------------------- detailed-mode and shared tools
def _cf_summary(cf):
    by_phase, idx = [], 0
    for p in cf["phases"]:
        rows = cf["monthly"][idx: idx + p["months"]]
        idx += p["months"]
        by_phase.append({"phase_id": p["phase_id"], "label": p.get("label"), "months": p["months"],
                         "cost_basis": p.get("cost_basis"), "gross_care_monthly_twd": p["gross_care_monthly_twd"],
                         "gross_total_twd": sum(r["gross_care_twd"] for r in rows),
                         "public_service_offset_total_twd": sum(r["public_service_offset_twd"] for r in rows),
                         "public_cash_subsidy_total_twd": sum(r["public_cash_subsidy_twd"] for r in rows),
                         "insurance_recurring_used_total_twd": sum(r["recurring_insurance_used_twd"] for r in rows),
                         "insurance_lump_total_twd": sum(r["lump_and_annual_insurance_twd"] for r in rows),
                         "one_off_total_twd": sum(r["one_off_expense_twd"] for r in rows),
                         "net_need_total_twd": sum(r["net_cash_need_twd"] for r in rows),
                         "months_beyond_step3": sum(1 for r in rows if r["beyond_step3"])})
    rows, nb, ns = cf["monthly"], cf["nominal"]["base_twd"], cf["nominal"]["stress_twd"]
    yearly = []
    for y in range(0, len(rows), 12):
        sl = rows[y: y + 12]
        yearly.append({"year": y // 12 + 1, "months": len(sl),
                       "gross_twd": sum(r["gross_care_twd"] for r in sl),
                       "public_service_offset_twd": sum(r["public_service_offset_twd"] for r in sl),
                       "public_cash_subsidy_twd": sum(r["public_cash_subsidy_twd"] for r in sl),
                       "insurance_twd": sum(r["recurring_insurance_used_twd"] + r["lump_and_annual_insurance_twd"] for r in sl),
                       "one_off_twd": sum(r["one_off_expense_twd"] for r in sl),
                       "net_twd": sum(r["net_cash_need_twd"] for r in sl),
                       "nominal_base_twd": sum(nb[y: y + 12]), "nominal_stress_twd": sum(ns[y: y + 12]),
                       "beyond_step3_months": sum(1 for r in sl if r["beyond_step3"])})

    def peak(series):
        cum = top = 0
        for x in series:
            cum += x
            top = max(top, cum)
        return top
    pbs = cf["public_benefits"]
    if any("baseline" in (pb.get("counted_in") or []) for pb in pbs):
        pb_status = {"code": "confirmed_included", "message": "已核定的政府長照給付已納入基準情境（只扣一次）。"}
    elif pbs:
        pb_status = {"code": "pending_not_included", "message": "政府長照給付尚未核定或資料未確認，本次未納入基準情境（僅列入敏感度分析）。"}
    else:
        pb_status = {"code": "none_provided", "message": "尚未確認給付，本次未納入：案例沒有政府長照核定資料（不代表不符合長照資格）。"}
    ins_status = ({"code": "none_provided", "message": "目前成員沒有保單條款資料，本次未納入任何保險理賠（不代表沒有保障）。"}
                  if not cf["policies_used"] else
                  {"code": "analysed", "message": "保險理賠依保單條款分析；基準情境只計入已核准且金額確認的給付。"})
    nominal_summary = {"today_value_total_twd": sum(r["net_cash_need_twd"] for r in rows),
                       "base": {"rate": cf["nominal"]["base_rate"], "total_twd": sum(nb), "peak_cumulative_twd": peak(nb)},
                       "stress": {"rate": cf["nominal"]["stress_rate"], "total_twd": sum(ns), "peak_cumulative_twd": peak(ns)},
                       "note": "名目金額：只對毛照護費套用成長率（模型假設，非官方統計），保險與公共給付維持名目金額；未計投資報酬與折現。"}
    return {"result_id": cf["result_id"], "value_basis": cf["value_basis"], "months_total": cf["months_total"],
            "yearly": yearly, "nominal_summary": nominal_summary,
            "public_benefit_status": pb_status, "insurance_status": ins_status,
            "months_beyond_step3": cf["months_beyond_step3"], "funding_gap_twd": cf["funding_gap_twd"],
            "funding_gap_expected_claims_twd": cf["funding_gap_expected_claims_twd"],
            "funding_gap_with_potential_twd": cf["funding_gap_with_potential_twd"],
            "funding_gap_note": cf["funding_gap_note"], "first_12m_peak_twd": cf["first_12m_peak_twd"],
            "one_off_total_twd": cf["one_off"]["total_twd"], "beyond_step3_gross_twd": cf["beyond_step3_gross_twd"],
            "assumptions": cf["assumptions"], "by_phase": by_phase, "deductions_applied": cf["deductions_applied"],
            "public_benefit_source": cf["public_benefit_source"], "public_benefits": cf["public_benefits"],
            "public_benefit_records_excluded_other_member": cf["public_benefit_records_excluded_other_member"],
            "policies_used": cf["policies_used"], "policies_excluded_other_member": cf["policies_excluded_other_member"],
            "limitations": cf["limitations"],
            "approximation": {"label": cf["approximation"]["label"],
                              "constant_monthly_twd": cf["approximation"]["constant_monthly_twd"],
                              "one_off_reserve_twd": cf["approximation"]["one_off_reserve_twd"]},
            "uncertainty": cf["uncertainty"], "missing_data": cf["missing_data"][:30],
            "explanation": "資金缺口＝逐月（毛照護費 − 已核定公共服務抵減 + 一次性支出 − 已核准保險給付 − 公共現金補助）"
                           "累積的最高點，今日幣值；未核准或未確認的給付只列入 expected_claims／with_potential。"}


def _t_care_funding(args, s):
    g, st = _growth(args)
    cf = s.care_funding(g, st)
    return _cf_summary(cf), {"result_id": cf["result_id"], "version": cf["pipeline_version"], "basis": "today_value",
                             "full": cf, "review": cf["human_review_required"], "warnings": cf["warnings"][:20]}


def _t_coverage_gap(args, s):
    g, st = _growth(args)
    cf = s.care_funding(g, st)
    pols = [{"policy_id": p["policy_id"], "name": p.get("name"), "policy_type": p["policy_type"],
             "policy_status": p["policy_status"],
             "benefits": [{"benefit_id": b["benefit_id"], "label": b.get("label"), "current_status": b["current_status"],
                           "claim_status": b["claim_status"], "unverified": b["unverified"],
                           "cashflow": b["cashflow"]} for b in p["benefits"]]} for p in cf["policies_analysis"]]
    data = {"result_id": cf["result_id"], "cases": cf["insurance_cases"], "cases_note": cf["insurance_cases_note"],
            "funding_gap_twd": cf["funding_gap_twd"], "policies": pols, "public_benefits": cf["public_benefits"],
            "policies_excluded_other_member": cf["policies_excluded_other_member"], "limitations": cf["limitations"],
            "note": "與 care_funding_pipeline 為同一份 CareFundingResult（同 result_id），不另行計算。"}
    return data, {"result_id": cf["result_id"], "version": cf["pipeline_version"], "basis": "today_value",
                  "review": cf["human_review_required"]}


def _member_policies(s):
    case, ctx = s.case(), s.ctx
    clients = [m["id"] for m in case.get("members") or [] if m.get("role") in cp.CLIENT_ROLES]
    return cp._select_policies(case, ctx["member_id"], clients)


def _t_evaluate_policy(args, s):
    used, excluded = _member_policies(s)
    if args["policy_id"] in excluded:
        raise ToolError("context_invalid", f"保單 {args['policy_id']} 屬於其他成員，不可用於目前成員")
    pol = next((p for p in used if p.get("policy_id") == args["policy_id"]), None)
    if pol is None:
        raise ToolError("missing_data", "目前成員沒有此保單的條款資料" if used else "目前成員沒有任何保單條款資料（不自行假設）")
    ov = next(o for o in s.case()["simulation_overlays"] if o["id"] == s.ctx["scenario_id"])
    ph = next((p for p in ov["care_phases"] if p.get("phase_id") == args["phase_id"]), None)
    if ph is None:
        raise ToolError("invalid_argument", f"情境中沒有照護階段 {args['phase_id']}")
    r = ins.evaluate_policy(pol, ph.get("facts") or {})
    return r, {"basis": "clause_evaluation", "version": ins.MODULE_VERSION,
               "review": ["保單資格比對不等於理賠決定；以保險公司核定為準"]}


def _t_reference_rules(args, s):
    r = ins.dispatch("insurance_reference_rules", {"policy_type": args["policy_type"]})
    if "error" in r:
        raise ToolError("invalid_argument", r["error"])
    return r, {"basis": "reference", "version": ins.MODULE_VERSION}


def _t_data_issues(args, s):
    issues = ps.detect_data_issues(s.case())
    return {"issues": issues, "count": len(issues)}, {"basis": "data_check", "version": ps.MODULE_VERSION}


def _is_fund_class(cls):
    # same predicate as product_sets.evaluate_set (fund distribution base)
    return cls.endswith("_fund") or cls == "equity_etf"


def _revenue_breakdown(st):
    """Split product_sets bank_revenue_estimate into new revenue and retained assets without changing its rates.
    Retained (existing) fund holdings are shown as retention, never added to new revenue."""
    m = st["metrics"]
    bre = m.get("bank_revenue_estimate") or {}
    rate = (bre.get("assumptions") or {}).get("fund_fee_rate", 0)
    hs = st["asset_allocation"]["holdings"]
    new_fund = sum(h["amount_twd"] for h in hs if h.get("new") and _is_fund_class(h["class"]))
    old_fund = sum(h["amount_twd"] for h in hs if not h.get("new") and _is_fund_class(h["class"]))
    new_fee, old_fee = round(new_fund * rate), round(old_fund * rate)
    trust_fee = bre.get("trust_fee_twd", 0)
    cc = m.get("client_costs") or {}
    indicative = [i for i in cc.get("items", []) if i.get("status") == "requires_quote"]
    return {"bank_new_revenue_annual_twd": trust_fee + new_fee,
            "trust_management_fee_twd": trust_fee,
            "new_fund_distribution_twd": new_fee, "new_fund_holdings_twd": new_fund,
            "retained_fund_holdings_twd": old_fund, "retained_fund_distribution_twd": old_fee,
            "insurance_commission": "未估：新保單須核保與報價後才能計入",
            "reconciles_with_product_sets": abs(new_fee + old_fee - bre.get("fund_distribution_twd", 0)) <= 1,
            "product_sets_fund_distribution_twd": bre.get("fund_distribution_twd", 0),
            "client_cost_confirmed_annual_twd": cc.get("confirmed_annual_twd", 0),
            "client_cost_premiums_annual_twd": cc.get("premiums_annual_twd", 0),
            "client_cost_requires_quote": [{"kind": i.get("kind"), "indicative_twd": i.get("indicative_twd"),
                                            "source": i.get("source")} for i in indicative],
            "rates": bre.get("assumptions"), "basis": "示範估算（引擎假設費率，非華南正式費率）",
            "notes": ["銀行新增收益＝新成立信託的管理費＋新申購基金的通路服務費；既有基金留存只列示，不計入新增收益。",
                      "信託管理費同時是客戶成本；待報價的客戶費用與銀行信託管理費是同一筆金額的兩面，不重複加總。",
                      "收益不是排序或最佳化依據；方案先依可行性與限制條件判斷。"]}


def _ps_summary(r):
    sets = []
    for st in r["sets"]:
        m = st["metrics"]
        sets.append({"set_id": st["set_id"], "label": st["label"], "status": st["status"], "is_baseline": st["is_baseline"],
                     "conflicts": st["conflicts"],
                     "metrics": {k: m.get(k) for k in ("plan_success_prob", "fixed_stress_success_prob",
                                                       "care_growth_stress_success_prob", "liquidity_months",
                                                       "goal_protection", "goal_protection_consented",
                                                       "estate_tax_liquidity_coverage", "weighted_risk", "equity_share",
                                                       "available_12m_twd", "unearmarked_available_12m_twd",
                                                       "annual_cost_known_twd", "cost_complete", "cost_unknown_items",
                                                       "turnover_twd")},
                     "bank_revenue_estimate": m.get("bank_revenue_estimate"),
                     "revenue_breakdown": _revenue_breakdown(st),
                     "earmarks": [{k: e.get(k) for k in ("goal_id", "purpose", "required_twd", "amount_twd", "vehicle",
                                                         "fully_funded")} for e in st["asset_allocation"]["earmarks"]],
                     "trusts": [{k: t.get(k) for k in ("trust_id", "purpose", "type", "status", "amount_twd")}
                                for t in st["trust_structure"]["trusts"]],
                     "new_insurance_proposals": [{k: p.get(k) for k in ("proposal_id", "purpose", "need_twd", "premium_status",
                                                                        "status", "counted")}
                                                 for p in st["insurance_coverage"]["new_proposals"]],
                     "moves_count": len(st["asset_allocation"]["moves"]), "explanation": st["explanation"][:12]})
    care = r["scenario"]
    return {"outcome": r["outcome"], "feasible_sets": r["feasible_sets"], "candidates": r["candidates"],
            "no_solution_reason": r["no_solution_reason"],
            "care": {k: care.get(k) for k in ("scenario_id", "label", "member", "reserve_twd", "reserve_with_potential_twd",
                                              "first_12m_peak_twd", "months_beyond_step3", "care_source", "care_funding_id")},
            "data_issues": [{k: i.get(k) for k in ("code", "severity", "detail")} for i in r["data_issues"]],
            "sets": sets, "comparison": r["comparison"]["table"], "human_review_required": r["human_review_required"],
            "warnings": r["warnings"],
            "revenue_note": "bank_revenue_estimate 為銀行收益估計（引擎假設費率，非華南實際費率），不是客戶成本，也不是最佳化目標。"}


def _t_product_sets(args, s):
    g, st = _growth(args)
    cf = s.care_funding(g, st)
    dirs = tuple(args.get("directions") or ps.DIRECTIONS)
    r = cp.plan_with_care_funding(s.case(), cf, directions=dirs, params=args.get("params"))
    rid = _rid("ps", s.ctx, "product_sets_plan", {"cf": cf["result_id"], "dirs": dirs, "params": args.get("params")},
               r["module_version"])
    return _ps_summary(r), {"result_id": rid, "version": r["module_version"], "basis": "plan_output", "full": r,
                            "review": r["human_review_required"], "warnings": r["warnings"][:20]}


def _t_care_cost(args, s):
    est = care_costs.estimate_monthly(args["items"], extra_monthly=args.get("extra_monthly", 0))
    data = {"gross_care_monthly_twd": cp.to_twd(est["gross_care_monthly"]),
            "items": [{"id": d["id"], "label": d.get("label") or d.get("name"), "quantity": d["quantity"],
                       "unit": d.get("unit"), "subtotal_twd": cp.to_twd(d["subtotal_twd"]), "source": d["source"]}
                      for d in est["items"]],
            "warnings": est["warnings"],
            "note": "參考試算：未扣任何給付。詳細模式的照護費只以客戶案例的照護階段為準，不會使用這個結果。"}
    return data, {"basis": "reference_unverified_inputs", "version": TOOLKIT_VERSION}


LTC_SERVICE_KEYS = ("category", "gross", "cms", "identity", "approved", "approved_remaining", "eligible_tariff", "community",
                    "restricted_care", "region", "assistive_group", "category_conditions_confirmed")
LTC_RES_KEYS = ("year", "month", "days", "gross", "approved_monthly", "standard_conditions_confirmed")


def _t_ltc(args, s):
    a = dict(args)
    kind = a.pop("kind")
    if kind == "service":
        bad = [k for k in a if k not in LTC_SERVICE_KEYS]
        if bad or "category" not in a or "gross" not in a:
            raise ToolError("invalid_argument", f"service 需要 category、gross，且不支援 {bad}")
        r = ltc_benefits.estimate_service(a.pop("category"), a.pop("gross"), **a)
    else:
        bad = [k for k in a if k not in LTC_RES_KEYS]
        missing = [k for k in ("year", "month", "days", "gross") if k not in a]
        if bad or missing:
            raise ToolError("invalid_argument", f"residential 缺少 {missing}，且不支援 {bad}")
        r = ltc_benefits.residential_month(a["year"], a["month"], a["days"], a["gross"],
                                           approved_monthly=a.get("approved_monthly"),
                                           standard_conditions_confirmed=a.get("standard_conditions_confirmed", False))
    r = {k: v for k, v in r.items() if k not in ("sources", "source")}
    r.update(module_status=r.get("status"), status="reference_only_unverified_inputs",
             input_source="tool_arguments_unverified", used_in_care_funding=False,
             note="參考試算：參數未經核定文件驗證，不會進入照護資金計算。正式計算只使用案例中的長照核定資料"
                  "（public_benefit_records）。")
    return r, {"basis": "reference_unverified_inputs", "version": TOOLKIT_VERSION}


def _t_profile(args, s):
    p = s.profile()
    d = p["data"]
    if p["mode"] == QUICK:
        data = {"client_id": p["client_id"], "label": p["label"], "mode": QUICK, "name": d.get("name"),
                "family": d.get("family"),
                "assets": [{k: a.get(k) for k in ("id", "name", "kind", "market_value", "taxable_value", "in_trust")}
                           for a in d.get("assets", [])],
                "liabilities": d.get("liabilities"),
                "policies": [{k: x.get(k) for k in ("id", "name", "sum_assured", "premium_paid", "single_premium",
                                                    "issue_date", "beneficiaries")} for x in d.get("policies", [])],
                "gifts": d.get("gifts", []), "wishes": d.get("wishes"), "health_status": p.get("health_status"),
                "unknown_fields": p.get("unknown_fields", []),
                # 主要資料檔的完整內容（前端快速模式引擎用，避免前端另存硬編碼資料）；缺少的欄位不補值
                "client_record": copy.deepcopy(d),
                "known_discrepancies": cpf.known_discrepancies(p["client_id"])}
    else:
        ctx = s.ctx
        data = {"client_id": p["client_id"], "label": p["label"], "mode": DETAILED, "as_of": d.get("as_of"),
                "selected_member": ctx["member_id"], "selected_scenario": ctx["scenario_id"],
                "members": [{k: m.get(k) for k in ("id", "label", "age", "role")} for m in d.get("members", [])],
                "assets": [{k: a.get(k) for k in ("id", "owner", "class", "label", "amount_twd")} for a in d.get("assets", [])],
                "goals": [{k: g.get(k) for k in ("id", "type", "label", "priority", "flexibility")} for g in d.get("goals", [])],
                "scenarios_for_member": [{"id": o["id"], "label": o.get("label")} for o in d.get("simulation_overlays", [])
                                         if o.get("member") == ctx["member_id"]],
                "existing_policies_count": len(d.get("existing_policies") or []),
                "existing_policies_note": d.get("existing_policies_note"),
                "public_benefit_records_count": len(d.get("public_benefit_records") or []),
                "risk_profile": d.get("risk_profile"), "preferences": d.get("preferences"),
                "capacity": d.get("capacity"), "insurance_eligibility": d.get("insurance_eligibility")}
    return data, {"basis": "client_data", "version": TOOLKIT_VERSION}


def _t_list_clients(args, s):
    return {"clients": cpf.list_clients()}, {"basis": "metadata", "version": TOOLKIT_VERSION}


# ---------------------------------------------------------------- specs & registry
LEGACY_TOOL_SPECS = [
    {"toolSpec": {"name": "plan_trust",
                  "description": "目標導向規劃：依每月照護費、年數與達成機率，反覆試算信託本金與配置，產出華南產品組合、稅源與銀行收益。回傳 trace 為每一步試算紀錄。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "care_monthly": {"type": "number", "description": "失能後每月照護與生活費（元，今日幣值）"},
                      "care_years": {"type": "number", "description": "希望撐的年數"},
                      "success_target": {"type": "number", "description": "希望達成的機率，例如 0.9"},
                      "keep_home": {"type": "boolean"},
                      "health": {"type": "string", "enum": ["healthy", "early_cognitive", "unknown"]}}}}}},
    {"toolSpec": {"name": "incapacity_stress_test",
                  "description": "模擬客戶明天失能：每項資產受到的限制、受影響比例、等待監護期間家屬須墊付的費用。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "with_plan": {"type": "boolean", "description": "是否套用清醒時的信託規劃"},
                      "move_to_trust": {"type": "object", "description": "自訂放入信託的金額，資產 id -> 元，例如 {\"A2\": 40000000}"}}}}}},
    {"toolSpec": {"name": "estate_tax_estimate",
                  "description": "依 2026 年稅率估算遺產稅，並檢查保險金是否足以預留稅源。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "death_date": {"type": "string", "description": "假設死亡日 YYYY-MM-DD"}}}}}},
    {"toolSpec": {"name": "tax_risk_lint",
                  "description": "檢查保單的實質課稅八大態樣與死亡前 2 年贈與風險。",
                  "inputSchema": {"json": {"type": "object", "properties": {}}}}},
    {"toolSpec": {"name": "check_action",
                  "description": "送出指示前檢查：在目前狀態下這個動作是否被允許。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "action": {"type": "string", "enum": ["gift", "new_fund_purchase", "buy_insurance", "sell_real_estate", "monthly_payout"]},
                      "incapacitated": {"type": "boolean"},
                      "in_trust": {"type": "boolean"}}, "required": ["action", "incapacitated"]}}}},
    {"toolSpec": {"name": "trigger_verify",
                  "description": "依觸發事件與多方確認，判斷計畫狀態並產出待審核的執行清單。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "scenario": {"type": "string", "enum": ["none", "behavior_only", "docs_pending", "activated", "deceased"]}},
                      "required": ["scenario"]}}}},
    {"toolSpec": {"name": "behavior_scan",
                  "description": "比較近期交易與本人過去習慣，找出需要關懷確認的交易。",
                  "inputSchema": {"json": {"type": "object", "properties": {}}}}},
    {"toolSpec": {"name": "search_hua_nan_products",
                  "description": "查詢華南現有的信託、基金與保險產品。介紹任何產品前都要先呼叫這個工具，只能使用它回傳的產品與名稱。可用 stage（階段）、keyword（關鍵字，如『基金』『保險』『安養』）篩選。",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "stage": {"type": "string", "enum": ["healthy", "health_change", "incapacitated"], "description": "客戶階段：健康時 / 健康變化時 / 失能後"},
                      "keyword": {"type": "string", "description": "依產品名稱或用途關鍵字篩選，例如『基金』『保險』『安養』『家族辦公室』"}}}}}},
]
LEGACY_NAMES = [t["toolSpec"]["name"] for t in LEGACY_TOOL_SPECS]

_GROWTH_PROPS = {"care_cost_growth": {"type": "number", "description": "照護費年成長率（模型假設，預設 0.02）"},
                 "care_growth_stress_rate": {"type": "number", "description": "壓力測試成長率（模型假設，預設 0.03）"}}


def _spec(name, desc, props=None, required=None):
    schema = {"type": "object", "properties": props or {}}
    if required:
        schema["required"] = required
    return {"toolSpec": {"name": name, "description": desc, "inputSchema": {"json": schema}}}


NEW_SPECS = {
    "get_client_profile": _spec("get_client_profile", "讀取目前客戶（由系統設定）的資料摘要、未知欄位與待確認差異。不能查詢其他客戶。"),
    "list_clients": _spec("list_clients", "列出可選的示範客戶（只供顧問介面使用，不開放給 AI Agent）。"),
    "care_cost_estimate": _spec("care_cost_estimate", "以有來源的照護費項目估算每月毛照護費（參考試算，不扣給付，不進入詳細模式計算）。",
                                {"items": {"type": "array", "items": {"type": "object", "properties": {
                                    "id": {"type": "string"}, "quantity": {"type": "number"}}}},
                                 "extra_monthly": {"type": "number"}}, ["items"]),
    "ltc_benefit_estimate": _spec("ltc_benefit_estimate", "長照給付參考試算（參數未經核定文件驗證，結果不會進入照護資金計算；正式計算只使用案例中的長照核定資料）。",
                                  {"kind": {"type": "string", "enum": ["service", "residential"]},
                                   **{k: {} for k in LTC_SERVICE_KEYS + LTC_RES_KEYS}}, ["kind"]),
    "insurance_evaluate_policy": _spec("insurance_evaluate_policy", "用目前成員的保單條款（取自客戶案例）比對指定照護階段的事實，回傳各給付項目資格狀態。不判定理賠。",
                                       {"policy_id": {"type": "string"}, "phase_id": {"type": "string"}},
                                       ["policy_id", "phase_id"]),
    "insurance_coverage_gap": _spec("insurance_coverage_gap", "目前成員與情境的保險保障缺口（baseline／expected_claims／with_potential），與 care_funding_pipeline 為同一份結果。",
                                    _GROWTH_PROPS),
    "insurance_reference_rules": _spec("insurance_reference_rules", "查詢保單類型的比對要點與資料來源（參考用）。",
                                       {"policy_type": {"type": "string", "enum": list(ins.POLICY_TYPES)}}, ["policy_type"]),
    "care_funding_pipeline": _spec("care_funding_pipeline", "詳細模式唯一的照護資金計算：照護費用 → 長照核定給付 → 保險 → 逐月淨需求與資金缺口（CareFundingResult）。",
                                   _GROWTH_PROPS),
    "product_sets_plan": _spec("product_sets_plan", "以 CareFundingResult 產生並比較 Set A–E 金融產品組合（資產配置、保險、信託、稅源），含限制檢查與銀行收益估計（假設費率）。不推薦單一商品。",
                               {**_GROWTH_PROPS,
                                "directions": {"type": "array", "items": {"type": "string", "enum": list(ps.DIRECTIONS)}},
                                "params": {"type": "object", "description": "可調整的規劃參數，例如 emergency_months"}}),
    "product_sets_data_issues": _spec("product_sets_data_issues", "檢查目前家戶資料的矛盾、缺漏與需確認事項（KYC、到期日、保單、核保、意願、意思能力）。"),
}

TOOLS = {
    # team's original 8 (quick mode)
    "plan_trust": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("plan_trust"),
                   "args": {"care_monthly": _v_num(1, 10_000_000), "care_years": _v_int(1, 25),
                            "success_target": _v_num(0.5, 0.99), "keep_home": _v_bool, "health": _v_enum(HEALTH)}},
    "incapacity_stress_test": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("incapacity_stress_test"),
                               "args": {"with_plan": _v_bool, "move_to_trust": _v_moves}},
    "estate_tax_estimate": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("estate_tax_estimate"),
                            "args": {"death_date": _v_date}},
    "tax_risk_lint": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("tax_risk_lint"), "args": {}},
    "check_action": {"modes": (QUICK, DETAILED), "agent": True, "fn": _quick_tool("check_action", needs_client=False),
                     "args": {"action": _v_enum(("gift", "new_fund_purchase", "buy_insurance", "sell_real_estate",
                                                 "monthly_payout")), "incapacitated": _v_bool, "in_trust": _v_bool},
                     "required": ("action", "incapacitated")},
    "trigger_verify": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("trigger_verify"),
                       "args": {"scenario": _v_enum(("none", "behavior_only", "docs_pending", "activated", "deceased"))},
                       "required": ("scenario",)},
    "behavior_scan": {"modes": (QUICK,), "agent": True, "fn": _quick_tool("behavior_scan"), "args": {}},
    "search_hua_nan_products": {"modes": (QUICK, DETAILED), "agent": True,
                                "fn": _quick_tool("search_hua_nan_products", needs_client=False),
                                "args": {"stage": _v_enum(("healthy", "health_change", "incapacitated")), "keyword": _v_str}},
    # shared
    "get_client_profile": {"modes": (QUICK, DETAILED), "agent": True, "fn": _t_profile, "args": {}},
    "list_clients": {"modes": (QUICK, DETAILED), "agent": False, "fn": _t_list_clients, "args": {}},
    "care_cost_estimate": {"modes": (QUICK, DETAILED), "agent": True, "fn": _t_care_cost,
                           "args": {"items": _v_items, "extra_monthly": _v_num(0, 10_000_000)}, "required": ("items",)},
    "ltc_benefit_estimate": {"modes": (QUICK, DETAILED), "agent": True, "fn": _t_ltc,
                             "args": {"kind": _v_enum(("service", "residential")),
                                      **{k: _v_raw for k in LTC_SERVICE_KEYS + LTC_RES_KEYS}}, "required": ("kind",)},
    "insurance_reference_rules": {"modes": (QUICK, DETAILED), "agent": True, "fn": _t_reference_rules,
                                  "args": {"policy_type": _v_enum(ins.POLICY_TYPES)}, "required": ("policy_type",)},
    # detailed mode
    "care_funding_pipeline": {"modes": (DETAILED,), "agent": True, "fn": _t_care_funding, "args": dict(GROWTH_ARGS)},
    "insurance_coverage_gap": {"modes": (DETAILED,), "agent": True, "fn": _t_coverage_gap, "args": dict(GROWTH_ARGS)},
    "insurance_evaluate_policy": {"modes": (DETAILED,), "agent": True, "fn": _t_evaluate_policy,
                                  "args": {"policy_id": _v_str, "phase_id": _v_str}, "required": ("policy_id", "phase_id")},
    "product_sets_plan": {"modes": (DETAILED,), "agent": True, "fn": _t_product_sets,
                          "args": {**GROWTH_ARGS, "directions": _v_dir_list, "params": _v_ps_params}},
    "product_sets_data_issues": {"modes": (DETAILED,), "agent": True, "fn": _t_data_issues, "args": {}},
}


def tool_spec(name):
    if name in LEGACY_NAMES:
        return next(t for t in LEGACY_TOOL_SPECS if t["toolSpec"]["name"] == name)
    return NEW_SPECS[name]


def agent_tool_specs(mode: str) -> list:
    return [tool_spec(n) for n, t in TOOLS.items() if t["agent"] and mode in t["modes"]]


def api_tool_names() -> list:
    return sorted(TOOLS)


# ---------------------------------------------------------------- execution
def _error(name, code, message, session):
    return {"ok": False, "tool": name, "context": public_context(session.ctx), "error": {"code": code, "message": message},
            "instruction": ERROR_INSTRUCTION, "amounts": [], "human_review_required": [ALWAYS_REVIEW]}


def execute_tool(name, args, session: ToolSession, *, channel: str = "api", detail: str = "summary") -> dict:
    """Run one whitelisted tool for the session's client. Never raises; errors are structured."""
    try:
        if not isinstance(name, str) or name not in TOOLS:
            raise ToolError("unknown_tool", f"未知或未開放的工具：{name}")
        t = TOOLS[name]
        if channel == "agent" and not t["agent"]:
            raise ToolError("tool_not_allowed", f"{name} 不開放給 AI Agent")
        mode = session.ctx["mode"]
        if mode not in t["modes"]:
            raise ToolError("mode_mismatch", f"{name} 不適用於{'快速模式' if mode == QUICK else '家戶詳細模式'}客戶；"
                                             "快速模式與詳細模式不可混用")
        a = _check_args(args, t["args"])
        missing = [k for k in t.get("required", ()) if k not in a]
        if missing:
            raise ToolError("invalid_argument", f"缺少必要參數 {missing}")
        data, meta = t["fn"](a, session)
        version = meta.get("version") or TOOLKIT_VERSION
        rid = meta.get("result_id") or _rid("t", session.ctx, name, a, version)
        env = {"ok": True, "tool": name, "context": public_context(session.ctx), "result_id": rid, "version": version,
               "toolkit_version": TOOLKIT_VERSION, "data": data,
               "pending_confirmation": pending_confirmations(session),
               "human_review_required": list(meta.get("review") or []) + [ALWAYS_REVIEW],
               "warnings": list(meta.get("warnings") or [])}
        env["amounts"] = session.register(name, data, rid, version, meta.get("basis", "tool_output"))
        if detail == "full" and channel == "api" and meta.get("full") is not None:
            env["full_result"] = meta["full"]
        json.dumps(env)
        return env
    except ToolError as e:
        return _error(name, e.code, e.message, session)
    except (ValueError, KeyError, TypeError) as e:
        return _error(name, "invalid_input", str(e)[:300], session)
    except Exception:  # noqa: BLE001 - never leak internals; never fall back to other data
        return _error(name, "internal_error", "工具執行失敗（內部錯誤）", session)


def context_prompt(ctx: dict, session: ToolSession) -> str:
    lines = ["目前客戶由系統依顧問選取設定，你不能變更，也不能查詢或使用其他客戶的資料：",
             f"- client_id：{ctx['client_id']}（{ctx['label']}）",
             f"- 模式：{'快速模式（林董、陳董格式）' if ctx['mode'] == QUICK else '家戶詳細模式'}"]
    if ctx["mode"] == DETAILED:
        lines += [f"- 成員：{ctx['member_id']}（{ctx['member_label']}）", f"- 照護情境：{ctx['scenario_id']}（{ctx['scenario_label']}）"]
    pend = pending_confirmations(session)
    if pend:
        lines.append("待確認事項：" + "；".join(pend))
    return "\n".join(lines)
