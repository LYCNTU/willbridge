"""2026-12 Taiwan LTC planning estimates; never a government eligibility decision."""
import json
from pathlib import Path
from calendar import monthrange

DATA = Path(__file__).resolve().parent.parent / 'data' / 'ltc_benefits_tw.json'

def load_benefits():
    return json.loads(DATA.read_text(encoding='utf-8'))

def _money(x):
    if type(x) is not int or x < 0:
        raise ValueError('Use nonnegative integer TWD')
    return x

def _enum(x, allowed):
    if type(x) is not int or x not in allowed:
        raise ValueError('Invalid category')
    return str(x)

def estimate_service(category, gross, *, cms=None, identity=None,
                     approved=False, approved_remaining=None,
                     eligible_tariff=None, community=True, restricted_care=None,
                     region=None, assistive_group=None, category_conditions_confirmed=False):
    """One category, one applicable period. eligible_tariff is the verified covered
    portion of gross, at statutory prices; exclude private/excess/ineligible charges.
    approved_remaining: actual unused approved gross quota, not cash subsidy.
    All flags must reflect documented facts; no deduction by default.
    For aid and respite, confirm item restrictions, duplicate checks and period.
    For restricted care exclude home-care tariffs from eligible_tariff.
    """
    db=load_benefits(); gross=_money(gross)
    if category not in ('care','transport','assistive','respite'): raise ValueError('Unknown category')
    if cms is not None: _enum(cms,range(1,9))
    if identity is not None: _enum(identity,range(1,4))
    if region is not None: _enum(region,range(1,5))
    if assistive_group is not None: _enum(assistive_group,range(1,3))
    for x in (approved,community,category_conditions_confirmed):
        if type(x) is not bool: raise ValueError('Flags must be boolean')
    if restricted_care is not None and type(restricted_care) is not bool: raise ValueError('Invalid restriction flag')
    if eligible_tariff is not None and _money(eligible_tariff)>gross: raise ValueError('Tariff exceeds gross')
    if approved_remaining is not None: _money(approved_remaining)
    out={'category':category,'period':{'care':'month','transport':'month','assistive':'3years','respite':'year'}[category], 'gross_twd':gross,'estimated_offset_twd':0,'net_twd':gross,'status':'pending_confirmation','sources':db['sources'],'notes':[]}
    if not community or cms==1:
        out['status']='outside_community_scheme'; return out
    if (cms is None or identity is None or not approved or approved_remaining is None or eligible_tariff is None or not category_conditions_confirmed or (category=='care' and restricted_care is None) or (category=='transport' and region is None) or (category=='assistive' and assistive_group is None)):
        out['notes']=['Missing official approval, applicable classification, verified tariff or category restrictions. No offset booked.']; return out
    if category=='care':
        cap=db['care_monthly'][str(cms)]
        if restricted_care: cap=cap*30//100
    elif category=='transport': cap=db['transport_monthly'][str(region)]
    elif category=='assistive': cap=db['assistive_3years'][str(assistive_group)]
    else: cap=db['respite_yearly'][str(cms)]
    # Conservative single-period cap; does not model carryover, prorating or individual invoice rounding.
    covered=min(eligible_tariff,approved_remaining,cap)
    pct=db['copay_percent'][str(identity)][category]
    if category=='transport': pct=pct[region-1]
    copay=covered*pct//100
    offset=covered-copay
    out.update(status='estimate_from_confirmed_inputs',statutory_cap_twd=cap,covered_tariff_twd=covered,copay_percent=pct,copay_twd=copay,estimated_offset_twd=offset,net_twd=gross-offset,notes=['Aggregate estimate; confirm invoice rounding, carryover, approved period and actual service use. Not a cash payment.'])
    return out

def residential_month(year, month, days, gross, *, approved_monthly=None, standard_conditions_confirmed=False):
    """Standard 2026 scheme only, not transition/legacy/disability parallel track.
    approved_monthly must be the verified amount for this month (not a guess).
    Cash-flow output keeps gross payment and later subsidy recognition separate.
    """
    if type(year) is not int or year!=2026 or type(month) is not int or not 1<=month<=12: raise ValueError('Only 2026 policy supported')
    if type(days) is not int or not 0<=days<=monthrange(year,month)[1]: raise ValueError('Invalid days')
    gross=_money(gross)
    if type(standard_conditions_confirmed) is not bool: raise ValueError('Invalid flag')
    if approved_monthly is not None and _money(approved_monthly)>15000: raise ValueError('Above standard cap')
    qualifies=days*2>=monthrange(year,month)[1]
    recognition=min(gross,approved_monthly) if qualifies and standard_conditions_confirmed and approved_monthly is not None else 0
    return {'gross_cash_required_twd':gross,'recognized_offset_twd':recognition,'net_economic_cost_twd':gross-recognition,'status':'estimate_from_confirmed_inputs' if standard_conditions_confirmed and approved_monthly is not None else 'pending_confirmation','minimum_days_met':qualifies,'payment_timing':'half-year review; actual receipt date must be entered separately','notes':['Standard scheme only; legacy, disability overlap and 2026 transition require manual review. Offset capped at modeled expense for planning, not a benefit award.'],'source':load_benefits()['sources']['residential']}
