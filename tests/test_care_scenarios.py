import unittest
from willbridge.care_scenarios import care_budget, get_scenario

class CareScenarioTest(unittest.TestCase):
    def test_sources(self):
        for key in ['healthy','mild_dementia','moderate_dementia','severe_dementia','physical_disability']:
            self.assertTrue(get_scenario(key)['source_details'])
    def test_net(self):
        r = care_budget('moderate_dementia', living_monthly=30000, care_monthly=40000, years=10, confirmed_service_offset=5000, confirmed_monthly_insurance=10000, one_off_cost=50000)
        self.assertEqual(r['planning_goals'], {'care_monthly':55000,'care_years':10})
        self.assertEqual(r['one_off_cost'],50000)
    def test_no_assumed_benefit(self):
        self.assertEqual(care_budget('mild_dementia', living_monthly=30000, care_monthly=10000, years=5)['net_monthly'],40000)
    def test_invalid(self):
        for kwargs in [{'years':26},{'confirmed_service_offset':20000},{'care_monthly':-1},{'years':1.5}]:
            args = dict(living_monthly=30000,care_monthly=10000,years=5); args.update(kwargs)
            with self.assertRaises(ValueError): care_budget('mild_dementia',**args)
    def test_floor(self):
        self.assertEqual(care_budget('mild_dementia',living_monthly=1000,care_monthly=0,years=1,confirmed_monthly_insurance=2000)['net_monthly'],0)
