"""What-if plan simulator (scorer.simulate_plan)."""
import io
import json
import os
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import scorer  # noqa: E402

BUILD = os.path.join(HERE, "fixtures", "build9.xml")
# build9: fire 83% / cold 80% / lightning 75% uncapped (cap 75), Ring 1 gives 32 cold + 29 lightning,
# the Belt 31 lightning, Ring 2 21 lightning, the Amulet 14 Dex (Dex 78 vs 80 needed).

RING_A = ("Item Class: Rings\nRarity: Rare\nStorm Loop\nTopaz Ring\n--------\n+130 to maximum Life\n"
          "+45% to Lightning Resistance\n+10% to Cold Resistance\n+7% to Fire Resistance")
BELT_B = ("Item Class: Belts\nRarity: Rare\nFrost Cord\nRawhide Belt\n--------\n+120 to maximum Life\n"
          "+20% to Fire Resistance\n+40% to Cold Resistance\n+15% to Lightning Resistance")
RING_2_LOSES_LIGHTNING = ("Item Class: Rings\nRarity: Rare\nDim Band\nLazuli Ring\n--------\n+123 to maximum Life\n"
                          "+22% to Cold Resistance\n+11% to Lightning Resistance\n+19% to Chaos Resistance")
AMULET_NO_DEX = ("Item Class: Amulets\nRarity: Rare\nPlain Charm\nJade Amulet\n--------\n+140 to maximum Life\n"
                 "+23% to Fire Resistance")


def prof():
    return scorer.Profile(scorer.load_pob_xml(BUILD), "you")


def res_violations(r):
    return [v for v in r["violations"] if v["kind"] == "res"]


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.p = prof()
        self.w, _ = scorer.derive_weights(self.p)

    def sim(self, changes):
        return scorer.simulate_plan(self.p, changes, self.w, None)

    def test_two_swaps_break_caps_alone_but_not_together(self):
        a = {"slot": "Ring 1", "item": RING_A}
        b = {"slot": "Belt", "item": BELT_B}
        ra, rb, both = self.sim([a]), self.sim([b]), self.sim([a, b])
        self.assertEqual([v["stat"] for v in res_violations(ra)], ["cold_res"])
        self.assertIn("cold 58%: needs +17", res_violations(ra)[0]["text"])
        self.assertEqual([v["stat"] for v in res_violations(rb)], ["light_res"])
        self.assertIn("lightning 59%: needs +16", res_violations(rb)[0]["text"])
        self.assertLessEqual(ra["score"], scorer.CONFIG["fail_cap"])
        self.assertEqual(res_violations(both), [])
        self.assertEqual(both["after"]["cold_res"]["uncapped"], 98)
        self.assertEqual(both["after"]["light_res"]["uncapped"], 75)
        self.assertTrue(both["ok"], both["violations"])
        self.assertGreater(both["score"], scorer.CONFIG["fail_cap"])
        # per-change deltas are the isolated effect of each change
        self.assertEqual(both["changes"][0]["delta"]["cold_res"], -22)
        self.assertEqual(both["changes"][1]["delta"]["light_res"], -16)

    def test_rune_swap_fixes_ring_res_loss(self):
        ring = {"slot": "Ring 2", "item": RING_2_LOSES_LIGHTNING}
        r = self.sim([ring])
        v = res_violations(r)
        self.assertEqual(len(v), 1)
        self.assertEqual(v[0]["text"].split(" (")[0], "lightning 65%: needs +10")
        fix = r["fixes"][0]
        self.assertEqual(fix["stat"], "light_res")
        self.assertTrue(fix["slots"])
        self.assertNotIn("Ring 2", [s["slot"] for s in fix["slots"]])        # the changed slot comes last
        self.assertTrue(any("Storm Rune" in o for o in fix["other"]))
        rune = {"slot": "Body Armour", "rune_remove": "+4% to Fire Resistance", "rune_add": "+12% to Lightning Resistance"}
        r2 = self.sim([ring, rune])
        self.assertEqual(res_violations(r2), [])
        self.assertEqual(r2["after"]["light_res"]["uncapped"], 77)
        self.assertEqual(r2["after"]["fire_res"]["uncapped"], 79)

    def test_attribute_shortfall_disables_requirement(self):
        r = self.sim([{"slot": "Amulet", "item": AMULET_NO_DEX}])
        dex = next(v for v in r["violations"] if v["stat"] == "dex" and v["kind"] == "attr")
        self.assertEqual(dex["value"], 64)
        self.assertEqual(dex["required"], 80)
        self.assertTrue(dex["worse"])                   # was already 2 short, now 16
        self.assertIn("Dex 64/80: needs +16", dex["text"])
        self.assertIn("stop working", dex["text"])
        self.assertFalse(r["ok"])
        self.assertTrue(any("Dex passive" in o for f in r["fixes"] if f["stat"] == "dex" for o in f["other"]))
        # an item whose own requirement you can't meet
        heavy = AMULET_NO_DEX.replace("--------\n+140", "--------\nRequires: Level 40, 150 Int\n--------\n+140")
        r = self.sim([{"slot": "Amulet", "item": heavy}])
        eq = [v for v in r["violations"] if v["kind"] == "equip"]
        self.assertEqual(len(eq), 1)
        self.assertIn("needs 150 Int", eq[0]["text"])
        # pre-existing shortfalls are reported but don't fail a harmless plan
        r = self.sim([{"life": 10}])
        self.assertTrue(r["ok"])
        self.assertTrue(all(v["pre_existing"] and not v["worse"] for v in r["violations"]))

    def test_order_of_changes_does_not_matter(self):
        changes = [{"slot": "Ring 1", "item": RING_A}, {"slot": "Belt", "item": BELT_B},
                   {"slot": "Body Armour", "rune_add": "+12% to Lightning Resistance"},
                   {"lightning_res": 10, "dex": 5}, {"slot": "Amulet", "item": AMULET_NO_DEX}]
        base = self.sim(changes)
        rnd = random.Random(7)
        for _ in range(6):
            shuffled = changes[:]
            rnd.shuffle(shuffled)
            r = self.sim(shuffled)
            self.assertEqual(r["after"], base["after"])
            self.assertEqual(r["score"], base["score"])
            self.assertEqual(sorted(v["text"] for v in r["violations"]), sorted(v["text"] for v in base["violations"]))

    def test_quest_spirit_and_tweaks(self):
        r = self.sim([{"spirit": 0.0}])
        self.assertTrue(any(v["kind"] == "spirit" for v in r["violations"]))
        q = scorer.apply_spirit_bonus(self.p, 200)
        r = scorer.simulate_plan(q, [{"stats": {"spirit": -10}}], self.w)
        self.assertFalse(any(v["kind"] == "spirit" for v in r["violations"]))
        self.assertEqual(r["after"]["spirit"]["value"], 244)
        self.assertEqual(r["quest_spirit"], 200)

    def test_bad_input(self):
        with self.assertRaises(scorer.PlanError):
            self.sim([{"slot": "Pocket", "item": None}])
        with self.assertRaises(scorer.PlanError):
            self.sim([{"slot": "Ring 1", "item": RING_A}, {"slot": "ring1", "item": None}])
        with self.assertRaises(scorer.PlanError):
            self.sim([{"luck": 5}])
        r = self.sim([{"slot": "Ring 1", "item": None}])        # removing an item is allowed
        self.assertLess(r["after"]["life"], r["before"]["life"])

    def test_trade_listing_json_item(self):
        listing = {"id": "abc", "listing": {"price": {"amount": 5, "currency": "exalted"}},
                   "item": {"name": "Storm Loop", "baseType": "Topaz Ring", "rarity": "Rare", "frameType": 2,
                            "explicitMods": ["+130 to maximum Life", "+45% to Lightning Resistance",
                                             "+10% to Cold Resistance", "+7% to Fire Resistance"]}}
        r1 = self.sim([{"slot": "Ring 1", "item": listing}])
        r2 = self.sim([{"slot": "Ring 1", "item": RING_A}])
        self.assertEqual(r1["after"], r2["after"])

    def test_cli(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([{"slot": "Ring 1", "item": RING_A}, {"slot": "Belt", "item": BELT_B}], f)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = scorer.main(["plan", "--pob", BUILD, "--no-bench", f.name])
        os.unlink(f.name)
        self.assertEqual(rc, 0)
        self.assertIn("Plan score", out.getvalue())
        self.assertIn("lightning res", out.getvalue())


if __name__ == "__main__":
    unittest.main()
