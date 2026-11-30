"""遺產稅估算與稅源（流動性）檢查。確定性計算，不經生成式 AI。"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date

from . import rules_2026 as R
from .models import Client, parse_date


@dataclass
class EstateTaxResult:
    gross_estate: int
    deemed_gifts_added: int
    liabilities: int
    exemption: int
    deductions: dict
    net_taxable: int
    tax: int
    marginal_rate: float
    excluded_insurance: int
    notes: list

    def to_dict(self) -> dict:
        return asdict(self)


def progressive_tax(net: int) -> tuple[int, float]:
    """依 2026 年級距計算累進稅額，回傳 (稅額, 邊際稅率)。"""
    if net <= 0:
        return 0, 0.0
    tax, lower, rate = 0.0, 0, 0.0
    for upper, rate in R.ESTATE_TAX_BRACKETS:
        cap = net if upper is None else min(net, upper)
        if cap > lower:
            tax += (cap - lower) * rate
        if upper is None or net <= upper:
            break
        lower = upper
    return round(tax), rate


def deemed_gifts(client: Client, death_date: date) -> int:
    """死亡前 2 年內贈與配偶、子女（各順序繼承人）及其配偶的金額，視為遺產。"""
    total = 0
    for g in client.gifts:
        gd = parse_date(g.gift_date)
        years = (death_date - gd).days / 365.25
        if 0 <= years <= R.DEEMED_ESTATE_LOOKBACK_YEARS and g.relation in {"spouse", "child", "child_spouse"}:
            total += g.amount
    return total


def estimate_estate_tax(client: Client, death_date: date | None = None,
                        include_policies: tuple[str, ...] = ()) -> EstateTaxResult:
    """include_policies：假設被依實質課稅計入遺產的保單 id（保守情境）。"""
    death_date = death_date or date.today()
    gross = sum(a.taxable_value for a in client.assets)
    gross += sum(p.sum_assured for p in client.policies if p.id in include_policies)
    added = deemed_gifts(client, death_date)
    f = client.family
    deductions = {
        "配偶扣除額": R.SPOUSE_DEDUCTION if f.spouse else 0,
        "直系血親卑親屬扣除額": R.LINEAL_DESCENDANT_DEDUCTION * f.children,
        "父母扣除額": R.PARENT_DEDUCTION * f.parents,
        "身心障礙特別扣除額": R.DISABILITY_DEDUCTION * f.disabled_dependents,
        "喪葬費扣除額": R.FUNERAL_DEDUCTION,
    }
    net = gross + added - client.liabilities - R.ESTATE_TAX_EXEMPTION - sum(deductions.values())
    net = max(net, 0)
    tax, rate = progressive_tax(net)
    excluded = sum(p.sum_assured for p in client.policies if p.beneficiaries and p.id not in include_policies)
    notes = [
        "保險給付指定受益人者原則不計入遺產，但符合實質課稅態樣者可能被計入（見 tax_risk_lint）。",
        "未計入配偶剩餘財產差額分配請求權等，實際稅額請由會計師確認。",
    ]
    if added:
        notes.append(f"死亡前 2 年內贈與 {added:,} 元已依{R.LEGAL_REFS['estate_15']}併入。")
    return EstateTaxResult(gross, added, client.liabilities, R.ESTATE_TAX_EXEMPTION,
                           deductions, net, tax, rate, excluded, notes)


def liquidity_check(client: Client, tax: int) -> dict:
    """檢查繼承人能否不賣資產就繳得出遺產稅（預留稅源）。

    只計入繼承人可直接領取的人壽保險金；被繼承人名下存款在繳稅、繼承登記前多半無法自由動用。
    """
    insurance_cash = sum(p.sum_assured for p in client.policies if p.beneficiaries)
    gap = tax - insurance_cash
    return {
        "estimated_tax": tax,
        "insurance_cash_to_heirs": insurance_cash,
        "gap": max(gap, 0),
        "covered": gap <= 0,
        "filing_deadline": f"死亡之日起 {R.ESTATE_TAX_FILING_MONTHS} 個月內申報",
        "message": ("保險金足以支應估算遺產稅，稅源已預留。" if gap <= 0
                    else f"稅源缺口約 {gap:,} 元，建議清醒時規劃稅源（例如保單或信託約定撥付）。"),
    }
