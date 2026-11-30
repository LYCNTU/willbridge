"""行為訊號：只和「本人過去的習慣」比較，不使用年齡，也不推論任何疾病。

輸出的訊號只會讓狀態進入 CARE_CHECK（關懷確認），不會啟動計畫。
"""
from __future__ import annotations

from statistics import median


def personal_baseline(history: list[dict]) -> dict:
    amounts = [t["amount"] for t in history]
    med = median(amounts) if amounts else 0
    mad = median([abs(x - med) for x in amounts]) if amounts else 0
    return {"median": med, "mad": mad or max(med * 0.1, 1),
            "payees": {t["payee"] for t in history}, "n": len(history)}


def scan(history: list[dict], recent: list[dict], k: float = 8.0) -> list[dict]:
    """history / recent: [{"date","amount","payee","channel"}]；k 為偏離倍數門檻。"""
    base = personal_baseline(history)
    signals = []
    for t in recent:
        reasons = []
        score = (t["amount"] - base["median"]) / base["mad"]
        if score > k:
            reasons.append(f"金額為本人中位數的 {t['amount'] / max(base['median'], 1):.0f} 倍")
        if t["payee"] not in base["payees"]:
            reasons.append("首次出現的收款人")
        if len(reasons) == 2:
            signals.append({"transaction": t, "reasons": reasons,
                            "action": "臨櫃關懷提問，並依約通知所有指定聯絡人；不阻擋本人"})
    return signals
