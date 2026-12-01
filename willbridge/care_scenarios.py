"""Independent care scenario knowledge and cash-flow inputs; no diagnosis or claim decisions."""
import json
import math
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / 'data' / 'care_scenarios.json'

def get_scenario(scenario_id):
    db = json.loads(DATA.read_text(encoding='utf-8'))
    for item in db['scenarios']:
        if item['id'] == scenario_id:
            return {**item, 'source_details': [db['sources'][k] for k in item['sources']], 'scope': db['scope']}
    raise ValueError('Unknown care scenario')

def care_budget(scenario_id, *, living_monthly, care_monthly, years,
                confirmed_service_offset=0, confirmed_monthly_insurance=0,
                one_off_cost=0):
    """Calculate current-value net monthly input only; offsets must be confirmed,
    recurring over the entire modeled period and not already netted out of costs.
    One-off cost remains separate and must be reserved before planning.
    """
    scenario = get_scenario(scenario_id)
    values = (living_monthly, care_monthly, years, confirmed_service_offset,
              confirmed_monthly_insurance, one_off_cost)
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 for v in values):
        raise ValueError('All amounts must be finite nonnegative numbers')
    if not 1 <= years <= 25 or int(years) != years:
        raise ValueError('Years must be an integer from 1 to 25 (current engine horizon)')
    if confirmed_service_offset > care_monthly:
        raise ValueError('Service offset cannot exceed gross care cost')
    gross = living_monthly + care_monthly
    net = max(0, gross - confirmed_service_offset - confirmed_monthly_insurance)
    return {'scenario': scenario, 'gross_monthly': gross, 'net_monthly': net,
            'confirmed_service_offset': confirmed_service_offset,
            'confirmed_monthly_insurance': confirmed_monthly_insurance,
            'one_off_cost': one_off_cost, 'planning_goals': {'care_monthly': net, 'care_years': int(years)},
            'warnings': ['不得將長照給付額度直接當作現金收入；只扣除已確認的實際服務支出減免。',
                         '若保險給付或補助非全期間持續，不可直接套用此淨額至整段模擬；應另跑無給付情境或分期模型。',
                         '既有引擎未自動扣除一次性費用，須先另行預留。',
                         '失智程度不能自動判定法律行為能力或投保資格。']}
