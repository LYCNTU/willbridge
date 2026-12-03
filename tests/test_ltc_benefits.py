import unittest
from willbridge.ltc_benefits import estimate_service, residential_month, load_benefits
class TestLTC(unittest.TestCase):
    def service(self,category='care',gross=30000,**kw):
        args=dict(cms=5,identity=3,approved=True,approved_remaining=24100,eligible_tariff=25000,category_conditions_confirmed=True,restricted_care=False)
        args.update(kw)
        return estimate_service(category,gross,**args)
    def test_care(self):
        r=self.service(); self.assertEqual((r['estimated_offset_twd'],r['net_twd']),(20244,9756))
    def test_unknown(self): self.assertEqual(self.service(approved=False)['net_twd'],30000)
    def test_restricted(self): self.assertEqual(self.service(restricted_care=True)['statutory_cap_twd'],7230)
    def test_restriction_unknown(self): self.assertEqual(self.service(restricted_care=None)['estimated_offset_twd'],0)
    def test_community(self): self.assertEqual(self.service(community=False)['estimated_offset_twd'],0)
    def test_cms_one(self): self.assertEqual(self.service(cms=1)['estimated_offset_twd'],0)
    def test_transport(self): self.assertEqual(self.service('transport',region=2)['estimated_offset_twd'],1344)
    def test_aid(self): self.assertEqual(self.service('assistive',gross=70000,assistive_group=2,approved_remaining=60000,eligible_tariff=60000)['estimated_offset_twd'],42000)
    def test_respite(self): self.assertEqual(self.service('respite',cms=6,gross=50000,approved_remaining=50000,eligible_tariff=50000)['statutory_cap_twd'],32340)
    def test_conditions(self): self.assertEqual(self.service('respite',category_conditions_confirmed=False)['estimated_offset_twd'],0)
    def test_residential(self): self.assertEqual(residential_month(2026,12,16,60000,approved_monthly=15000,standard_conditions_confirmed=True)['net_economic_cost_twd'],45000)
    def test_residential_days(self): self.assertEqual(residential_month(2026,12,15,60000,approved_monthly=15000,standard_conditions_confirmed=True)['recognized_offset_twd'],0)
    def test_residential_pending(self): self.assertEqual(residential_month(2026,12,31,60000)['recognized_offset_twd'],0)
    def test_invalid(self):
        with self.assertRaises(ValueError): self.service(eligible_tariff=40000)
        with self.assertRaises(ValueError): self.service(approved='yes')
    def test_resource(self): self.assertTrue(load_benefits()['resources'])
