"""離線 Demo：不需要 AWS，直接跑完整情境。用法：python -m willbridge.demo"""
from __future__ import annotations

from datetime import date

from .agent import dispatch


def wan(x: int) -> str:
    return f"{x / 10_000:,.0f} 萬"


def main() -> None:
    print("=== 1. 如果林先生明天中風昏迷（沒有規劃）===")
    s0 = dispatch("incapacity_stress_test", {"with_plan": False})
    for r in s0["assets"]:
        print(f"  {r['asset']:<10} {wan(r['market_value']):>8}  {r['status']}：{r['reason']}")
    print(f"  受影響資產 {wan(s0['affected_value'])} / {wan(s0['total_value'])}（{s0['affected_share']:.0%}）")
    adv = s0["family_advance_needed"]
    print(f"  等待監護 {s0['guardianship_wait_months']}，家屬需先墊付照護費 {wan(adv['low'])}–{wan(adv['high'])}")

    print("\n=== 2. 清醒時先把 4,000 萬基金與 1,000 萬存款放入信託 ===")
    s1 = dispatch("incapacity_stress_test", {"with_plan": True})
    print(f"  受影響比例 {s0['affected_share']:.0%} → {s1['affected_share']:.0%}；照護費由信託支付：{s1['care_funded_by_trust']}")

    print("\n=== 3. 稅務自檢 ===")
    lint = dispatch("tax_risk_lint", {})
    for p in lint["policies"]:
        print(f"  {p['policy']}：風險{p['risk']} {p['flags']}")
    for g in lint["gifts"]:
        print(f"  {g['gift']}：{g['warning']}")

    print("\n=== 4. 遺產稅與稅源（假設 2027-03-01 過世）===")
    e = dispatch("estate_tax_estimate", {"death_date": "2027-03-01"})
    t, liq = e["estate_tax"], e["liquidity"]
    print(f"  遺產總額 {wan(t['gross_estate'])}，併入 2 年內贈與 {wan(t['deemed_gifts_added'])}，課稅淨額 {wan(t['net_taxable'])}")
    print(f"  估算遺產稅 {wan(t['tax'])}（邊際稅率 {t['marginal_rate']:.0%}）")
    cv = e["conservative"]
    if cv["if_taxed_policies"]:
        print(f"  保守情境：高風險保單若被計入遺產，遺產稅再增加 {wan(cv['extra_tax'])}")
    print(f"  繼承人可領保險金 {wan(liq['insurance_cash_to_heirs'])} → {liq['message']}")

    print("\n=== 5. 觸發流程 ===")
    for sc in ["behavior_only", "docs_pending", "activated", "deceased"]:
        r = dispatch("trigger_verify", {"scenario": sc})
        d = r["decision"]
        print(f"  [{sc}] 狀態 {d['state']}；缺：{d['missing'] or '無'}")
        for item in r["execution_plan"][:3]:
            print(f"     - {item['owner']}：{item['task']}（待審核）")

    print("\n=== 6. 失能後的動作檢查 ===")
    for a, tr in [("gift", False), ("new_fund_purchase", False), ("new_fund_purchase", True)]:
        r = dispatch("check_action", {"action": a, "incapacitated": True, "in_trust": tr})
        print(f"  {a}{'（信託內）' if tr else ''}：{'允許' if r['allowed'] else '禁止'}，{r['reason']}")

    print("\n=== 7. 行為訊號（只跟本人習慣比，不看年齡）===")
    for s in dispatch("behavior_scan", {})["signals"]:
        tx = s["transaction"]
        print(f"  {tx['date']} {tx['payee']} {tx['amount']:,} 元：{'、'.join(s['reasons'])} → {s['action']}")


if __name__ == "__main__":
    main()
