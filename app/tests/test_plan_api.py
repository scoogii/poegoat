"""Plan tray backend: add listings from a search, persist, simulate, prefill fixes."""
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app.service import fix_request
from tradefinder_app.storage import Storage
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import build_demo_context

AMULET_NO_DEX = ("Item Class: Amulets\nRarity: Rare\nPlain Charm\nJade Amulet\n--------\n+140 to maximum Life\n"
                 "+23% to Fire Resistance")


class PlanApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="tf-plan-"))
        cls.ctx = build_demo_context(cls.dir)
        cls.ctx.trade.search_limiter.sleep = cls.ctx.trade.fetch_limiter.sleep = lambda s: None
        cls.api = Api(cls.ctx)
        cls.ctx.trade.transport._429 = False
        cls.res = cls.ctx.trade.run_search({"slot": "ring", "stats": [{"key": "life", "min": 40}]})

    def setUp(self):
        self.api.call("plan_clear")

    def call(self, m, **a):
        r = self.api.call(m, a)
        self.assertTrue(r["ok"], r)
        return r["data"]

    def test_add_listing_simulates_and_persists(self):
        row = next(r for r in self.res["rows"] if r["scored_slot"])
        st = self.call("plan_add_listing", listing_id=row["listing_id"])
        self.assertEqual(len(st["changes"]), 1)
        ch = st["changes"][0]
        self.assertEqual(ch["slot"], row["scored_slot"])
        self.assertTrue(ch["has_item"])
        self.assertNotIn("item", ch)                       # the page gets a light view
        r = st["result"]
        self.assertIn("light_res", r["after"])
        self.assertIsInstance(r["score"], float)
        # persisted in SQLite: a new Storage on the same file sees it
        st2 = Storage(self.dir / "tradefinder.sqlite3")
        self.assertEqual(st2.get_plan()[0]["listing_id"], row["listing_id"])
        st2.close()
        # same slot again replaces, never stacks two items in one slot
        self.call("plan_add_listing", listing_id=row["listing_id"])
        self.assertEqual(len(self.call("plan")["changes"]), 1)

    def test_violation_comes_with_find_fix_prefill(self):
        st = self.call("plan_add", change={"slot": "Amulet", "item": AMULET_NO_DEX, "label": "Amulet → Plain Charm"})
        r = st["result"]
        self.assertFalse(r["ok"])
        fix = next(f for f in r["fixes"] if f["stat"] == "dex")
        req = fix["slots"][0]["request"]
        self.assertIn(req["slot"], ("ring", "amulet", "belt", "helmet", "body", "gloves", "boots"))
        self.assertTrue(any(s["key"] == "dex" and s["min"] for s in req["stats"]))
        st = self.call("plan_remove", index=0)
        self.assertEqual(st["changes"], [])

    def test_bad_change_is_refused_and_not_saved(self):
        r = self.api.call("plan_add", {"change": {"slot": "Pocket", "item": None}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["kind"], "input")
        self.assertEqual(self.call("plan")["changes"], [])

    def test_fix_request_mapping(self):
        self.assertEqual(fix_request({"slot": "Ring 2", "stats": {"light_res": 32}})["stats"][0],
                         {"key": "lightning_res", "min": 32})
        self.assertIsNone(fix_request({"slot": "Weapon 1", "stats": {"dex": 5}}))


if __name__ == "__main__":
    unittest.main()
