"""理專用的信託方案設計工具：照護資金需求、信託現金流模擬、稅源規劃、華南產品對應與收益、目標導向規劃。

所有計算為確定性程式（蒙地卡羅使用固定種子），前端 public/engine.js 為同一套邏輯的 JavaScript 版本，
以 scripts/parity_check.py 驗證兩邊結果一致。費率等參數皆由使用者輸入，預設值僅為示範假設。
"""
from __future__ import annotations

import copy
import math
from datetime import date

from . import estate, incapacity, tax_risk
from .models import Client

DEFAULT_ASSUMPTIONS = {
    "care_inflation": 0.03,      # 照護費年成長率（假設）
    "fund_return": 0.05,         # 基金年化報酬期望值（假設）
    "fund_vol": 0.12,            # 基金年化波動度（假設）
    "cash_return": 0.015,        # 信託內現金／定存年利率（假設）
    "sims": 1000,
    "seed": 20261201,
    "horizon_years": 25,
    "trust_fee_rate": 0.003,     # 信託管理費年費率（假設，請以華南實際費率替換）
    "fund_fee_rate": 0.005,      # 基金每年為銀行帶來的收益率（假設，請以實際分潤替換）
}

DEFAULT_GOALS = {
    "care_monthly": 200_000,     # 失能後每月照護與生活費（今日幣值）
    "care_years": 15,            # 希望撐的年數
    "success_target": 0.9,       # 希望達成的機率
    "cash_buffer_months": 24,    # 信託內保留的現金月數
    "keep_home": True,
}

STEP = 5_000_000  # 目標導向規劃每次加碼 500 萬


# ---------- 隨機數（與 JS 版本一致） ----------
class Mulberry32:
    def __init__(self, seed: int):
        self.a = seed & 0xFFFFFFFF
        self.spare = None

    def next(self) -> float:
        self.a = (self.a + 0x6D2B79F5) & 0xFFFFFFFF
        t = self.a
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    def normal(self) -> float:
        if self.spare is not None:
            z, self.spare = self.spare, None
            return z
        u1 = max(self.next(), 1e-12)
        u2 = self.next()
        r = math.sqrt(-2.0 * math.log(u1))
        self.spare = r * math.sin(2 * math.pi * u2)
        return r * math.cos(2 * math.pi * u2)


# ---------- 1. 照護資金需求 ----------
def care_fund_requirement(monthly: float, years: int, inflation: float, rate: float) -> int:
    """每月支出隨通膨成長、本金以 rate 運用時，撐 years 年所需的期初本金（現值）。"""
    g = (1 + inflation) ** (1 / 12) - 1
    r = (1 + rate) ** (1 / 12) - 1
    pv = 0.0
    for m in range(int(years * 12)):
        pv += monthly * (1 + g) ** m / (1 + r) ** m
    return round(pv)


# ---------- 2. 信託現金流模擬 ----------
def simulate_trust(cash: float, fund: float, monthly: float, a: dict, target_years: int) -> dict:
    """每月由現金支付照護費；每年初把現金補到 12 個月支出（由基金贖回）。回傳達標機率與年度分位數。"""
    rng = Mulberry32(a["seed"])
    H = a["horizon_years"]
    mu, sd = a["fund_return"], a["fund_vol"]
    m_mu, m_sd = (mu - sd * sd / 2) / 12, sd / math.sqrt(12)
    c_r = (1 + a["cash_return"]) ** (1 / 12) - 1
    g = (1 + a["care_inflation"]) ** (1 / 12) - 1
    sims = a["sims"]
    paths = [[0.0] * (H + 1) for _ in range(sims)]
    lasted = []
    for s in range(sims):
        c, f = float(cash), float(fund)
        paths[s][0] = c + f
        depleted_at = None
        pay = float(monthly)
        for m in range(H * 12):
            if m % 12 == 0:
                need = pay * 12
                if c < need and f > 0:
                    move = min(need - c, f)
                    c += move
                    f -= move
            f *= math.exp(m_mu + m_sd * rng.normal())
            c *= 1 + c_r
            if c + f < pay and depleted_at is None:
                depleted_at = m
            take = min(pay, c)
            c -= take
            if take < pay:
                rest = min(pay - take, f)
                f -= rest
            pay *= 1 + g
            if (m + 1) % 12 == 0:
                paths[s][(m + 1) // 12] = max(c + f, 0.0)
        lasted.append(H if depleted_at is None else depleted_at / 12)

    def pct(vals, p):
        v = sorted(vals)
        k = (len(v) - 1) * p
        lo, hi = math.floor(k), math.ceil(k)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)

    bands = [{"year": y, "p10": round(pct([p[y] for p in paths], 0.1)),
              "p50": round(pct([p[y] for p in paths], 0.5)),
              "p90": round(pct([p[y] for p in paths], 0.9))} for y in range(H + 1)]
    success = sum(1 for x in lasted if x >= target_years) / sims
    return {"success_prob": round(success, 3), "median_years": round(pct(lasted, 0.5), 1),
            "p10_years": round(pct(lasted, 0.1), 1), "bands": bands}


# ---------- 3. 稅源規劃 ----------
def tax_source_plan(client: Client, health: str, as_of: date) -> dict:
    lint = tax_risk.lint_policies(client, as_of)
    risky = tuple(p.id for p, l in zip(client.policies, lint) if l["risk"] == "高")
    base = estate.estimate_estate_tax(client, as_of)
    cons = estate.estimate_estate_tax(client, as_of, include_policies=risky)
    safe_cash = sum(p.sum_assured for p in client.policies if p.beneficiaries and p.id not in risky)
    gap = max(cons.tax - safe_cash, 0)
    if gap == 0:
        how = "現有低風險保單的保險金足以支應遺產稅，建議放入保險金信託，確保專款專用。"
        new_policy = 0
    elif health == "healthy":
        how = "建議清醒且健康時以期繳壽險補足稅源，再搭配保險金信託；避免躉繳、舉債等實質課稅態樣。"
        new_policy = gap
    elif health == "early_cognitive":
        how = "已確診認知退化，再新投保易落入「帶病投保」態樣、核保也困難；建議改在信託內預留稅源專款。"
        new_policy = 0
    else:
        how = "健康狀態尚未確認，先不建議新投保；建議在信託內預留稅源，確認後再評估保險。"
        new_policy = 0
    return {"estate_tax": base.tax, "estate_tax_conservative": cons.tax, "risky_policies": list(risky),
            "safe_insurance_cash": safe_cash, "gap": gap, "new_policy": new_policy,
            "reserve_in_trust": gap if (gap and health != "healthy") else 0, "how": how,
            "deemed_gifts": base.deemed_gifts_added, "lint": lint}


# ---------- 4. 目標導向規劃（Agent 的確定性版本） ----------
def plan(client: Client, goals: dict | None = None, assumptions: dict | None = None,
         health: str = "early_cognitive", as_of: date | None = None, include_tax: bool = True) -> dict:
    """include_tax=False：長輩自助版不估遺產稅（不動產課稅價值需理專確認），只規劃照護資金。"""
    g = {**DEFAULT_GOALS, **(goals or {})}
    a = {**DEFAULT_ASSUMPTIONS, **(assumptions or {})}
    as_of = as_of or date.today()
    trace = []

    def log(tool, msg):
        trace.append({"tool": tool, "msg": msg})

    by_kind = lambda k: sum(x.market_value for x in client.assets if x.kind == k and not x.in_trust)
    deposits, funds, bonds = by_kind("deposit"), by_kind("fund"), by_kind("foreign_bond")
    available = deposits + funds + bonds

    blended = (a["fund_return"] + a["cash_return"]) / 2
    need = care_fund_requirement(g["care_monthly"], g["care_years"], a["care_inflation"], blended)
    log("care_fund_requirement",
        f"每月 {g['care_monthly']:,} 元、撐 {g['care_years']} 年、照護費年漲 {a['care_inflation']:.0%}：期初約需 {need:,} 元")

    if include_tax:
        tax = tax_source_plan(client, health, as_of)
        log("tax_source_plan", f"遺產稅保守估算 {tax['estate_tax_conservative']:,} 元，稅源缺口 {tax['gap']:,} 元。{tax['how']}")
    else:
        tax = {"risky_policies": [], "new_policy": 0, "reserve_in_trust": 0, "skipped": True}
    reserve = tax["reserve_in_trust"]

    principal = max(math.ceil(need / STEP) * STEP, STEP)
    result, cash, fund = None, 0, 0
    while True:
        care_principal = min(principal, available - reserve)
        cash = min(g["care_monthly"] * g["cash_buffer_months"], care_principal, deposits)
        fund = care_principal - cash
        result = simulate_trust(cash, fund, g["care_monthly"], a, g["care_years"])
        log("simulate_trust", f"放入 {care_principal:,} 元（現金 {cash:,}、基金 {fund:,}）：撐滿 {g['care_years']} 年的機率 {result['success_prob']:.0%}")
        if result["success_prob"] >= g["success_target"] or care_principal >= available - reserve:
            break
        principal += STEP
        log("plan", f"未達 {g['success_target']:.0%}，加碼 500 萬再試")
    met = result["success_prob"] >= g["success_target"]
    if not met:
        log("plan", "可用的存款、基金、債券都已放入仍未達標，需降低每月預算或年數，或討論不動產信託")
    care_principal = cash + fund

    # 資金來源：現金先用存款，基金部位以「基金直接轉入信託」優先，不足再動用債券
    from_dep = min(deposits, cash + reserve)
    rest = care_principal + reserve - from_dep
    from_fund = min(funds, rest)
    rest -= from_fund
    from_dep_extra = min(deposits - from_dep, rest)
    rest -= from_dep_extra
    from_bond = min(bonds, rest)
    sources = {"deposit": from_dep + from_dep_extra, "fund": from_fund, "foreign_bond": from_bond}
    log("plan", f"資金來源：存款 {sources['deposit']:,}、基金直接轉入 {from_fund:,}、外國債券 {from_bond:,}")

    moves = {}
    for kind, amt in sources.items():
        for x in client.assets:
            if x.kind == kind and not x.in_trust and amt > 0:
                take = min(amt, x.market_value)
                moves[x.id] = moves.get(x.id, 0) + take
                amt -= take
    before = incapacity.stress_test(client)
    after = incapacity.stress_test(incapacity.apply_plan(client, moves))
    log("incapacity_stress_test", f"失能時受限資產比例 {before['affected_share']:.0%} → {after['affected_share']:.0%}")

    trust_total = care_principal + reserve
    products = [{"product": "好好安養信託（基金可直接轉入，持續投資）", "amount": trust_total,
                 "detail": f"現金 {cash:,} 元支付前 {g['cash_buffer_months']} 個月照護費；基金 {fund:,} 元持續投資"
                           + (f"；另預留稅源 {reserve:,} 元" if reserve else "")}]
    safe_policies = [p for p in client.policies if p.beneficiaries and p.id not in tax["risky_policies"]]
    if safe_policies:
        products.append({"product": "保險金信託", "amount": sum(p.sum_assured for p in safe_policies),
                         "detail": "現有保單理賠金進入信託，專款用於繳遺產稅與家屬生活"})
    if tax["new_policy"]:
        products.append({"product": "壽險（期繳）＋保險金信託", "amount": tax["new_policy"], "detail": "補足稅源缺口"})
    if not g["keep_home"]:
        products.append({"product": "以租養老信託", "amount": 0, "detail": "自住以外的不動產出租，租金進信託支付照護費"})
    products.append({"product": "大額交易指定聯絡人", "amount": 0, "detail": "未放入信託的帳戶設定通知，降低詐騙與剝削風險"})
    products.append({"product": "意定監護契約（轉介律師）", "amount": 0, "detail": "指定未來監護人，與信託監察人分開"})

    revenue = {"trust_aum": trust_total, "fund_aum_in_trust": fund,
               "trust_fee": round(trust_total * a["trust_fee_rate"]),
               "fund_fee": round(fund * a["fund_fee_rate"]),
               "assumptions": {"trust_fee_rate": a["trust_fee_rate"], "fund_fee_rate": a["fund_fee_rate"]}}
    revenue["total_annual"] = revenue["trust_fee"] + revenue["fund_fee"]
    log("revenue", f"信託資產 {trust_total:,} 元，依假設費率每年約帶來 {revenue['total_annual']:,} 元收益")

    return {"goals": g, "assumptions": a, "need_pv": need, "met": met, "trust_total": trust_total,
            "cash": cash, "fund": fund, "reserve": reserve, "sources": sources, "simulation": result,
            "tax": tax, "stress_before": before, "stress_after": after, "products": products,
            "revenue": revenue, "trace": trace}
