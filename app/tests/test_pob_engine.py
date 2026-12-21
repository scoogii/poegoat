"""Path of Building engine wrapper: protocol, cache, crash restart, timeouts, fallbacks, tools. A real
LuaJIT + PoB run is included when one is available (POEGOAT_POB_DIR / POEGOAT_LUAJIT or app/vendor/pob)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import helpers  # noqa: F401
from tradefinder_app import pob_engine as PE
from tradefinder_app.pob_engine import PobEngine, PobEngineError, trade_item_to_pob_text
from tradefinder_app.pobcompare import PobService

FAKE = Path(__file__).with_name("fake_pob_driver.py")
BUILD9 = (helpers.DEMO / "build9.xml").read_text(encoding="utf-8")
CANNON = """Item Class: Crossbows
Rarity: Rare
Doom Bellow
Trarthan Cannon
--------
Item Level: 82
--------
30% increased Cooldown Recovery Rate for Grenade Skills (implicit)
Cannot load or fire Ammunition (implicit)
--------
Grenade Skills Fire an additional Projectile
Grenades have 30% chance to activate a second time
330% increased Physical Damage
+30% to Fire Resistance
"""


def fake_dirs():
    d = Path(tempfile.mkdtemp(prefix="fake-pob-"))
    (d / "src").mkdir()
    (d / "src" / "HeadlessWrapper.lua").write_text("-- fake", encoding="utf-8")
    (d / "runtime" / "lua").mkdir(parents=True)
    (d / "bin").mkdir()
    lj = d / "bin" / "luajit"
    lj.write_text("", encoding="utf-8")
    return d, str(lj)


def fake_engine(mode="normal", **kw):
    d, lj = fake_dirs()
    env = dict(os.environ, FAKE_POB_MODE=mode, FAKE_POB_STATE=str(d / "crashed"))
    calls = []

    def popen(argv, **k):
        calls.append(argv)
        k.pop("creationflags", None)
        k.pop("env", None)
        return subprocess.Popen([sys.executable, str(FAKE)], env=env, **k)
    e = PobEngine(d, lj, popen=popen, startup_timeout=20, timeout=kw.pop("timeout", 20), **kw)
    e._calls = calls
    return e


class EngineProtocol(unittest.TestCase):
    def tearDown(self):
        if getattr(self, "e", None):
            self.e.stop()

    def test_calc_compare_and_cache(self):
        self.e = e = fake_engine("noisy")
        r = e.calc(BUILD9)
        self.assertEqual(r["output"]["CombinedDPS"], 1000.0)
        self.assertEqual(e.version, "0.27.0-fake")
        self.assertEqual(e.calcs, 1)
        e.calc(BUILD9)
        self.assertEqual(e.calcs, 1)                     # cached
        c = e.compare(BUILD9, [("Weapon 1 Swap", CANNON)], ["Oil Grenade"], 2)
        dps = c["skills"][0]["metrics"]["CombinedDPS"]
        self.assertEqual((dps["before"], dps["after"], dps["pct"]), (1000.0, 1500.0, 50.0))
        self.assertEqual(c["skills"][0]["weapon_set"], 2)
        self.assertIn("TotalEHP", c["defence"])
        self.assertEqual(e.skill_dps(BUILD9, "Incendiary Shot")["skill"], "Incendiary Shot")
        self.assertEqual(len(e._calls), 1)               # one process for everything
        argv = e._calls[0]
        self.assertTrue(argv[1].endswith("pob_driver.lua"))

    def test_crash_restarts_and_retries(self):
        self.e = e = fake_engine("crash_once")
        r = e.calc(BUILD9)
        self.assertEqual(r["output"]["CombinedDPS"], 1000.0)
        self.assertEqual(e.starts, 2)

    def test_timeout_kills_and_recovers(self):
        self.e = e = fake_engine(timeout=1.5)
        with self.assertRaises(PobEngineError) as cm:
            e.calc(BUILD9, skill="hang")
        self.assertIn("didn't answer", str(cm.exception))
        self.assertEqual(e.calc(BUILD9)["output"]["CombinedDPS"], 1000.0)     # fresh process
        self.assertEqual(e.starts, 2)

    def test_errors_and_startup_failure(self):
        self.e = e = fake_engine()
        with self.assertRaises(PobEngineError) as cm:
            e.calc(BUILD9, skill="broken")
        self.assertIn("no enabled skill", str(cm.exception))
        bad = fake_engine("startup_fail")
        with self.assertRaises(PobEngineError) as cm:
            bad.calc(BUILD9)
        self.assertIn("missing tree", str(cm.exception))

    def test_missing_engine(self):
        e = PobEngine(Path(tempfile.mkdtemp()), "/nonexistent/luajit")
        self.assertFalse(e.available)
        self.assertIn("isn't bundled", e.missing())
        with self.assertRaises(PobEngineError):
            e.calc(BUILD9)

    def test_trade_item_text(self):
        item = helpers.listings()[0]
        t = trade_item_to_pob_text(item)
        self.assertTrue(t.startswith("Rarity: RARE\n"))
        self.assertIn("Implicits: ", t)
        for m in item["item"].get("explicitMods", []):
            self.assertIn(m.split("[")[0][:6], t)
        rune = trade_item_to_pob_text({"rarity": "Unique", "name": "Redemption", "baseType": "Trarthan Cannon",
                                       "runeMods": ["36% increased Physical Damage"],
                                       "implicitMods": ["30% increased Cooldown Recovery Rate for Grenade Skills"],
                                       "explicitMods": ["[Physical|Physical] damage"], "sockets": [{}, {}]})
        self.assertIn("Implicits: 2\n{rune}36% increased Physical Damage", rune)
        self.assertIn("Sockets: S S", rune)
        self.assertIn("Physical damage", rune)


class ServiceAndTools(unittest.TestCase):
    def setUp(self):
        from tradefinder_app.ui.demo_server import build_demo_context
        self.ctx = build_demo_context(Path(tempfile.mkdtemp(prefix="tf-pob-")), claude=False)
        self.ctx.trade.save_pob(BUILD9)              # PoB gear (the demo syncs account gear on top)
        self.ctx.trade.storage.set_settings({"last_sync_source": "pob", "account_items": None})
        self.ctx.trade._profile = None

    def tearDown(self):
        if self.ctx.pob:
            self.ctx.pob.engine.stop()
        self.ctx.close()

    def run_tool(self, name, args):
        from tradefinder_app.assistant.tools import ToolRunner
        res, err, card = ToolRunner(self.ctx).run(name, args)
        return json.loads(res), err, card

    def test_relevant_skills_per_weapon_set(self):
        svc = PobService(self.ctx.trade, fake_engine())
        sk, ws = svc.relevant_skills("Weapon 1 Swap")
        self.assertEqual(ws, 2)
        self.assertEqual(sk[0], "Oil Grenade")
        self.assertNotIn("Incendiary Shot", sk)
        sk1, ws1 = svc.relevant_skills("Weapon 1")
        self.assertEqual(ws1, 1)
        self.assertIn("Incendiary Shot", sk1)
        self.assertEqual(svc.relevant_skills("Ring 1"), ([None], None))

    def test_pob_compare_item_tool(self):
        self.ctx.pob = PobService(self.ctx.trade, fake_engine())
        r, err, card = self.run_tool("pob_compare_item", {"slot": "Weapon 1 Swap", "item": CANNON})
        self.assertFalse(err, r)
        self.assertTrue(r["engine"].startswith("Path of Building"))
        self.assertEqual(r["replaces"], "Redemption (Trarthan Cannon)")
        self.assertEqual(r["weapon_set"], 2)
        first = r["damage"][0]
        self.assertEqual(first["skill"], "Oil Grenade")
        self.assertEqual(first["DPS (combined)"], "1,000 → 1,500 (+50.0%)")
        self.assertEqual(first["dps_change_pct"], 50.0)
        self.assertIn("effective HP", r["defence_and_attributes"])
        self.assertEqual(card["type"], "pob_compare")

    def test_pob_compare_falls_back_to_scorer(self):
        self.ctx.pob = PobService(self.ctx.trade, PobEngine(Path(tempfile.mkdtemp()), "/nonexistent/luajit"))
        r, err, _ = self.run_tool("pob_compare_item", {"slot": "Weapon 1 Swap", "item": CANNON})
        self.assertFalse(err, r)
        self.assertEqual(r["engine"], "approximate scorer")
        self.assertIn("don't quote any", r["pob_unavailable"])
        self.assertIn("score", r["approximate"])
        self.assertEqual(r["replaces"], "Redemption (Trarthan Cannon)")

    def test_character_detail_tool(self):
        r, err, _ = self.run_tool("get_character_detail", {"section": "items"})
        self.assertFalse(err, r)
        self.assertIn("Weapon 1 Swap (weapon set 2): Redemption (Trarthan Cannon)", r["sheet"])
        self.assertIn("355% increased Physical Damage", r["sheet"])
        r, err, _ = self.run_tool("get_character_detail", {})
        for part in ("SKILLS", "PASSIVES", "STATS", "CONFIG"):
            self.assertIn(part, r["sheet"])
        r, err, _ = self.run_tool("get_character_detail", {"section": "gems"})
        self.assertTrue(err)

    def test_slot_needs_and_summary_know_weapon_set_2(self):
        r, err, _ = self.run_tool("get_slot_needs", {"slot": "Weapon 1 Swap"})
        self.assertFalse(err, r)
        self.assertEqual(r["current_item"], "Redemption (Trarthan Cannon)")
        self.assertTrue(any("weapon set 2" in l for l in r["needs"]))
        s, err, _ = self.run_tool("get_build_summary", {})
        self.assertEqual([w["set"] for w in s["weapon_sets"]], [1, 2])
        self.assertIn("Oil Grenade", s["weapon_sets"][1]["skills"])

    def test_plan_with_pob_numbers(self):
        self.ctx.pob = PobService(self.ctx.trade, fake_engine())
        r, err, _ = self.run_tool("simulate_plan", {"changes": [{"slot": "Weapon 1 Swap", "item": CANNON}]})
        self.assertFalse(err, r)
        self.assertEqual(r["weapon_sets"][0]["set"], 2)
        self.assertTrue(r["pob"]["available"])
        self.assertEqual(r["pob"]["weapon_set_2"]["damage"][0]["dps_change_pct"], 50.0)

    def test_swap_slot_in_search_requests_and_picker(self):
        from tradefinder_app.assistant.tools import build_request
        from tradefinder_app.trade.query import SearchRequest, validate
        req = SearchRequest.from_dict(build_request({"slot": "crossbow", "target_slot": "Weapon 1 Swap",
                                                     "stats": {"grenade_proj": 1}}))
        validate(req)
        self.assertEqual(req.target_slot, "Weapon 1 Swap")
        chips = self.ctx.trade.slot_picker()["chips"]
        w2 = next(c for c in chips if c["key"] == "weapon2")
        self.assertEqual(w2["request"]["target_slot"], "Weapon 1 Swap")
        self.assertEqual(w2["base_type"], "Trarthan Cannon")
        self.assertIn("grenade_proj", [s["key"] for s in w2["request"]["stats"]])

    def test_ui_api_methods(self):
        from tradefinder_app.ui.api import Api
        api = Api(self.ctx)
        r = api.call("character_sheet", {"section": "skills"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(set(r["data"]["sheet"]), {"summary", "skills"})
        st = api.call("pob_status")
        self.assertTrue(st["ok"])
        self.assertNotIn("pob_dir", st["data"])
        diag = api.call("diagnostics")["data"]
        self.assertIn('"pob_engine"', diag)
        self.assertFalse(api.call("pob_listing_dps", {"listing_id": "nope"})["data"].get("pob"))
        self.assertIn("pob_listing_dps", self.ctx.storage.get_settings())

    def test_listing_scored_against_the_swap_weapon(self):
        prof = self.ctx.trade.profile()
        listing = {"id": "x1", "listing": {"price": {"amount": 5, "currency": "divine"}},
                   "item": {"rarity": "Rare", "name": "Doom Bellow", "baseType": "Trarthan Cannon",
                            "implicitMods": ["30% increased Cooldown Recovery Rate for Grenade Skills"],
                            "explicitMods": ["Grenade Skills Fire an additional Projectile",
                                             "330% increased Physical Damage"]}}
        sr = self.ctx.trade.scorer.score_listing(prof, listing, "Weapon 1")
        self.assertEqual(sr.slot, "Weapon 1 Swap")
        self.assertEqual(sr.replaces, "Weapon 1 Swap: Redemption (Trarthan Cannon)")
        self.assertFalse(any("ele dmg w/ attacks" in r for r in sr.reasons))


def _real_engine():
    e = PobEngine()
    return e if e.available else None


@unittest.skipUnless(_real_engine(), "no LuaJIT + Path of Building here (set POEGOAT_POB_DIR / POEGOAT_LUAJIT)")
class RealPathOfBuilding(unittest.TestCase):
    """Runs the real engine on the demo build (Gloom Core set 1, Redemption set 2)."""
    @classmethod
    def setUpClass(cls):
        cls.e = _real_engine()

    @classmethod
    def tearDownClass(cls):
        cls.e.stop()

    def test_matches_the_export_and_swaps_items(self):
        import re
        exported = float(re.search(r'<PlayerStat stat="CombinedDPS" value="([^"]+)"', BUILD9).group(1))
        r = self.e.calc(BUILD9)
        self.assertAlmostEqual(r["output"]["CombinedDPS"], exported, delta=exported * 0.005)
        self.assertEqual(r["main_skill"]["name"], "Oil Grenade")
        og2 = self.e.skill_dps(BUILD9, "Oil Grenade", 2)
        self.assertEqual(og2["weapon_set"], 2)
        self.assertGreater(og2["CombinedDPS"], 0)
        inc = self.e.skill_dps(BUILD9, "Incendiary Shot")
        self.assertGreater(inc["CombinedDPS"], 0)
        c = self.e.compare(BUILD9, [("Weapon 1 Swap", CANNON)], ["Oil Grenade"], 2)
        dps = c["skills"][0]["metrics"]["CombinedDPS"]
        self.assertNotEqual(dps["before"], dps["after"])
        self.assertEqual(c["skills"][0]["weapon_set_after"], 2)
        fr = c["defence"]["FireResistOverCap"]
        self.assertAlmostEqual(fr["after"] - fr["before"], 30, delta=0.5)      # the cannon's +30% fire res
        self.assertEqual(self.e.calc(BUILD9)["output"]["CombinedDPS"], r["output"]["CombinedDPS"])  # restored


if __name__ == "__main__":
    unittest.main()
