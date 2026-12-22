import json
import tempfile
import unittest
from pathlib import Path

from helpers import DEMO, Clock
from tradefinder_app.character import CharacterSyncError, equipped_items, fetch_account_items, items_path
from tradefinder_app.scoring.adapter import ScorerAdapter
from tradefinder_app.service import TradeFinderService
from tradefinder_app.storage import Storage
from tradefinder_app.trade.transport import HttpResponse
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import DemoTransport, build_demo_context

ACCOUNT = json.loads((DEMO / "account.json").read_text(encoding="utf-8"))
BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


class Account:
    def __init__(self, status=200):
        self.status, self.calls = status, []

    def request(self, method, path, body=None, cancel=None):
        self.calls.append(path)
        if self.status != 200:
            return HttpResponse(self.status, {}, "{}")
        if "get-characters" in path:
            return HttpResponse(200, {}, json.dumps(ACCOUNT["characters"]))
        return HttpResponse(200, {}, json.dumps(ACCOUNT["items"]))


class CharacterTests(unittest.TestCase):
    def test_mapping_and_paths(self):
        items = equipped_items(ACCOUNT["items"])
        self.assertEqual(set(items), {"Weapon 1", "Weapon 1 Swap", "Helmet", "Body Armour", "Gloves", "Boots",
                                      "Amulet", "Ring 1", "Ring 2", "Belt"})
        oauth = {"character": {"name": "x", "equipment": [{"inventoryId": "Ring2", "name": "r"}]}}
        self.assertEqual(list(equipped_items(oauth)), ["Ring 2"])
        self.assertIn("realm=poe2", items_path("Bob", "A#1"))
        self.assertIn("accountName=A%231", items_path("Bob", "A#1"))

    def test_fetch_picks_current_character(self):
        got = fetch_account_items(Account(), None, None)
        self.assertEqual(got["character"], "GemlingGrenadier")
        with self.assertRaises(CharacterSyncError) as cm:
            fetch_account_items(Account(404), None, None)
        self.assertIn("not available for PoE2", str(cm.exception))

    def test_service_sync_overlays_and_snapshots(self):
        c = Clock()
        svc = TradeFinderService(Storage(":memory:"), Account(), ScorerAdapter(), sleep=c.sleep, clock=c)
        with self.assertRaises(CharacterSyncError):
            svc.sync_character("account")                 # needs a PoB import first
        svc.sync_character("pob", code=BUILD)
        r = svc.sync_character("account")
        ov = r["overview"]
        self.assertEqual(ov["source"], "account")
        self.assertIn("last PoB import", ov["stats_note"])
        self.assertEqual(len(svc.storage.snapshots()), 2)
        ring1 = next(n for n in ov["needs"] if n["slot"] == "Ring 1")
        self.assertEqual(ring1["current"], "Rune Whorl (Topaz Ring)")
        self.assertTrue(any(b["id"] == "spirit_over" for b in ov["blockers"]))
        life = next(s for s in ov["stats"] if s["key"] == "Life")
        self.assertEqual(life["value"], 2656)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = build_demo_context(Path(tempfile.mkdtemp()))
        cls.api = Api(cls.ctx)

    def test_state_and_errors(self):
        st = self.api.call("get_state")
        self.assertTrue(st["ok"])
        self.assertNotIn("account_items", st["data"]["settings"])
        self.assertEqual(self.api.call("nope")["kind"], "bug")
        r = self.api.call("open_link", {"url": "https://evil.example/"})
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "input")
        self.assertEqual(self.api.call("save_pob", {"code": "not a code"})["kind"], "input")

    def test_demo_search_job(self):
        ctx = build_demo_context(Path(tempfile.mkdtemp()))
        ctx.trade.transport._429 = False
        ctx.trade.run_async = False
        api = Api(ctx)
        job = api.call("start_search", {"request": {"slot": "ring", "stats": [{"key": "life", "min": 80}]}})["data"]
        st = api.call("job_status", job)["data"]
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["result"]["rows"][0]["name"], "Dread Coil")      # no budget -> 2 div allowed
        job = api.call("start_search", {"request": {"slot": "ring", "stats": [{"key": "life", "min": 80}],
                                                    "max_price": 50}})["data"]
        rows = api.call("job_status", job)["data"]["result"]["rows"]
        self.assertTrue(rows and all(r["price_ex"] <= 50 for r in rows))
        self.assertNotIn("Dread Coil", [r["name"] for r in rows])

    def test_prices_and_character(self):
        d = self.api.call("prices")["data"]
        self.assertTrue(d["status"]["loaded"])
        self.assertGreaterEqual(len(d["history"]), 5)
        ch = self.api.call("character")["data"]
        self.assertEqual(ch["character_name"], "GemlingGrenadier")
        self.assertEqual(len(ch["refs"]), 3)
        if any(r["used"] for r in ch["refs"]):
            # every row with a value gets a reference median, not only the scorer's benchmark stats
            missing = [s["key"] for s in ch["stats"] if s["value"] is not None and s["bench"] is None
                       and s["key"] != "EnergyShield"]
            self.assertEqual(missing, [])
            for k in ("Mana", "CombinedDPS", "FireResist", "ColdResist", "LightningResist"):
                self.assertIsNotNone(next(s for s in ch["stats"] if s["key"] == k)["bench"], k)

    def test_add_reference(self):
        ctx = build_demo_context(Path(tempfile.mkdtemp()))
        api = Api(ctx)
        import base64, zlib
        code = base64.urlsafe_b64encode(zlib.compress(BUILD.replace('level="85"', 'level="91"').encode())).decode()
        r = api.call("add_reference", {"code": f"MyFriend/Char | https://poe.ninja/x | {code}"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["added"], ["myfriend-char"])
        self.assertIn("myfriend-char", [x["name"] for x in r["data"]["overview"]["refs"]])
        self.assertTrue(api.call("remove_reference", {"name": "myfriend-char"})["ok"])


if __name__ == "__main__":
    unittest.main()
