"""client_profile 測試（第一批）：明確客戶識別、不預設林董、不同客戶資料不互相影響。所有客戶皆為虛構示範資料。"""
import json
import unittest
from pathlib import Path

from willbridge import client_profile as cpf

DATA = Path(__file__).resolve().parent.parent / "data"


class IdentityTests(unittest.TestCase):
    def test_missing_or_unknown_client_rejected(self):
        for v in (None, "", "   ", 1, "C-9999"):
            with self.assertRaises(ValueError, msg=repr(v)):
                cpf.load_client_profile(v)

    def test_lin_primary_source(self):
        p = cpf.load_client_profile("C-0001")
        self.assertEqual((p["client_id"], p["data"]["id"], p["mode"]), ("C-0001", "C-0001", "quick"))
        self.assertEqual(p["source_file"], "data/demo_client.json")

    def test_registry_matches_files(self):
        for c in cpf.list_clients():
            p = cpf.load_client_profile(c["client_id"])
            self.assertEqual(p["client_id"], c["client_id"])

    def test_profiles_are_isolated(self):
        a = cpf.load_client_profile("C-0001")
        a["data"]["assets"].clear()
        self.assertTrue(cpf.load_client_profile("C-0001")["data"]["assets"])
        lin = cpf.load_client_profile("C-0001")["data"]
        chen = cpf.load_client_profile("C-0002")["data"]
        self.assertNotEqual(lin["id"], chen["id"])
        self.assertNotEqual(sum(x["market_value"] for x in lin["assets"]), sum(x["market_value"] for x in chen["assets"]))

    def test_formats(self):
        self.assertEqual(cpf.load_quick_client("C-0001").id, "C-0001")
        # 第二批需求變更：陳董資料檔 wishes 缺 trust_supervisor 時以未知（None）載入並列入 unknown_fields，
        # 不填 False，也不讓整個客戶無法載入（第一批原本要求報錯）。
        chen = cpf.load_quick_client("C-0002")
        self.assertEqual(chen.id, "C-0002")
        self.assertIsNone(chen.wishes.trust_supervisor)
        self.assertIn("wishes.trust_supervisor", cpf.load_client_profile("C-0002")["unknown_fields"])
        self.assertEqual(cpf.load_client_profile("C-0001")["unknown_fields"], [])
        # 林董以新建構方式載入，結果需與原本的 Client.from_json 相同
        from willbridge.models import Client
        self.assertEqual(cpf.load_quick_client("C-0001"), Client.from_json(DATA / "demo_client.json"))
        self.assertEqual(cpf.load_household_case("zhang_handout_2026")["case_id"], "zhang_handout_2026")
        with self.assertRaises(ValueError):
            cpf.load_quick_client("zhang_handout_2026")
        with self.assertRaises(ValueError):
            cpf.load_household_case("C-0001")

    def test_missing_fields_are_unknown_not_false(self):
        p = cpf.load_client_profile("C-0001")
        self.assertEqual(p["health_status"], "unknown")
        self.assertIsNone(p["age"])


class DiscrepancyTests(unittest.TestCase):
    def test_lin_discrepancies_recorded_and_unresolved(self):
        d = cpf.known_discrepancies("C-0001")
        self.assertEqual(d["status"], "pending_team_confirmation")
        fields = {i["field"] for i in d["items"]}
        self.assertTrue({"policies.P2.ill_at_issue", "gifts", "wishes.designated_contacts"} <= fields)

    def test_primary_values_match_data_file(self):
        raw = json.loads((DATA / "demo_client.json").read_text(encoding="utf-8"))
        p2 = next(p for p in raw["policies"] if p["id"] == "P2")
        actual = {"policies.P2.ill_at_issue": p2["ill_at_issue"], "gifts": raw["gifts"],
                  "wishes.designated_contacts": raw["wishes"]["designated_contacts"],
                  "wishes.business_succession": raw["wishes"]["business_succession"],
                  "wishes.trust_supervisor": raw["wishes"].get("trust_supervisor")}
        for item in cpf.known_discrepancies("C-0001")["items"]:
            self.assertEqual(item["primary_value"], actual[item["field"]], item["field"])
            self.assertNotEqual(item["primary_value"], item["frontend_value"], item["field"])

    def test_copy_is_returned(self):
        cpf.known_discrepancies("C-0001")["items"].clear()
        self.assertTrue(cpf.known_discrepancies("C-0001")["items"])


if __name__ == "__main__":
    unittest.main()
