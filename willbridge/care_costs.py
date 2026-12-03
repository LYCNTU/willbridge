"""Evidence-linked cost basket. No automatic benefit or clinical eligibility decisions."""
import json
from pathlib import Path
from decimal import Decimal, InvalidOperation
DATA = Path(__file__).resolve().parent.parent / 'data' / 'care_costs_tw.json'

def load_costs():
    return json.loads(DATA.read_text(encoding='utf-8'))

def estimate_monthly(items, *, confirmed_service_offset=0, extra_monthly=0):
    """items: [{id, quantity}] where quantity is monthly service units/days or 1 for monthly fees.
    No one-off deposits, automatic subsidy, or automatic room/clinical selection.
    Public tariffs are proxy gross amounts, not private quotes.
    """
    def amount(v):
        try:
            if isinstance(v, bool): raise ValueError('Boolean is not an amount')
            d = Decimal(str(v))
            if not d.is_finite() or d < 0: raise ValueError('Invalid amount')
            return d
        except (InvalidOperation, TypeError): raise ValueError('Invalid amount')
    db=load_costs(); index={r['id']:r for r in db['items']}
    total=Decimal(0); detail=[]; seen=set(); rooms=0; offsets_base=Decimal(0)
    for line in items:
        row=index.get(line['id'])
        if row is None or row['unit']=='one_off': raise ValueError('Unknown or nonrecurring item')
        if row['id'] in seen: raise ValueError('Duplicate item')
        seen.add(row['id']); q=amount(line['quantity'])
        if q != q.to_integral_value() or (row['unit']=='month' and q!=1) or (row['unit']=='day' and q>31): raise ValueError('Invalid quantity for unit')
        if row['id'].startswith(('nursing_','residential_')): rooms+=1
        if rooms>1: raise ValueError('Choose only one residential room')
        cost=amount(row['amount_twd'])*q; total+=cost
        if row['kind']=='public_tariff': offsets_base+=cost
        detail.append({**row,'quantity':int(q),'subtotal_twd':float(cost),'source':db['sources'][row['source_id']]})
    extra=amount(extra_monthly); offset=amount(confirmed_service_offset)
    if offset>offsets_base: raise ValueError('Offset exceeds public tariff basket; residential subsidies must be modeled separately')
    return {'gross_care_monthly':float(total+extra),'confirmed_service_offset':float(offset),'net_care_monthly':float(total+extra-offset),'items':detail,'warnings':['公開給付價格並非私人自費報價；需核對服務資格、單位與組合限制。','住宿費含膳食等，與基本生活費可能重疊；保證金另列。','外籍看護薪資不含全部聘僱成本；未確認額外費用請補填。','勿將同時間的互斥照護方式重複加總。']}
