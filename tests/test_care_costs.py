import unittest
from willbridge.care_costs import load_costs, estimate_monthly
class TestCareCosts(unittest.TestCase):
    def test_sources(self):
        d=load_costs(); self.assertEqual(len({i['id'] for i in d['items']}),len(d['items'])); self.assertTrue(all(i['source_id'] in d['sources'] for i in d['items']))
    def test_day(self):
        self.assertEqual(estimate_monthly([{'id':'BB07','quantity':22}])['gross_care_monthly'],22990)
    def test_offset(self):
        self.assertEqual(estimate_monthly([{'id':'BA07','quantity':10}],confirmed_service_offset=2000)['net_care_monthly'],1250)
    def test_no_unconfirmed_offset(self):
        with self.assertRaises(ValueError): estimate_monthly([{'id':'residential_single','quantity':1}],confirmed_service_offset=15000)
    def test_room(self):
        with self.assertRaises(ValueError): estimate_monthly([{'id':'residential_single','quantity':1},{'id':'nursing_single','quantity':1}])
    def test_deposit(self):
        with self.assertRaises(ValueError): estimate_monthly([{'id':'facility_deposit','quantity':1}])
    def test_negative(self):
        with self.assertRaises(ValueError): estimate_monthly([{'id':'BA07','quantity':-1}])
    def test_invalid_days(self):
        with self.assertRaises(ValueError): estimate_monthly([{'id':'BB07','quantity':32}])
