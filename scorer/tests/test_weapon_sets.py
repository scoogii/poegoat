"""Weapon set 2 everywhere: character sheet, grenade mods, scoring and plans against the swap weapon."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import scorer as S  # noqa: E402

BUILD9 = os.path.join(HERE, "fixtures", "build9.xml")            # Gloom Core set 1, Redemption set 2
SWAP_FIX = os.path.join(HERE, "fixtures", "redemption_swap.xml")  # sanitized: crossbow set 1, Redemption set 2

CANNON = """Item Class: Crossbows
Rarity: Rare
Doom Bellow
Trarthan Cannon
--------
Quality: +20% (augmented)
--------
Requirements:
Level: 65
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

CROSSBOW = """Item Class: Crossbows
Rarity: Rare
Grim Thunder
Engraved Crossbow
--------
Item Level: 82
--------
Loads an additional bolt (implicit)
--------
60% increased Physical Damage
Adds 100 to 170 Fire Damage
110% increased Elemental Damage with Attacks
+4 to Level of all Projectile Skills
"""


def profile(path):
    return S.Profile(S.load_pob_xml(path))


class GrenadeMods(unittest.TestCase):
    def test_real_wording(self):
        cases = {
            "Grenade Skills Fire an additional Projectile": {"grenade_proj": 1},
            "Grenade Skills Fire 2 additional Projectiles": {"grenade_proj": 2},
            "Grenades have 25% chance to activate a second time": {"grenade_twice": 25},
            "Grenades activate a second time": {"grenade_twice": 100},
            "35% increased Cooldown Recovery Rate for Grenade Skills": {"grenade_cdr": 35},
            "20% reduced Cooldown Recovery Rate for Grenade Skills": {"grenade_cdr": -20},
            "31% reduced Cooldown Recovery Rate": {"cdr": -31},
            "15% increased Skill Effect Duration for Grenade Skills": {"grenade_duration": 15},
            "Grenade Skills have +1 Cooldown Use": {"grenade_cd_uses": 1},
            "+2 to Level of all Grenade Skill Gems": {"grenade_levels": 2},
            "30% increased Grenade Damage": {"grenade_dmg": 30},
            "Gain 20% of Physical Damage as Extra Fire Damage": {"phys_as_fire": 20},
        }
        for line, want in cases.items():
            got, unparsed = S.parse_mod_lines([line])
            self.assertEqual(got, {k: float(v) for k, v in want.items()}, line)
            self.assertEqual(unparsed, [], line)

    def test_redemption_lines_recognised(self):
        p = profile(BUILD9)
        red = p.slots["Weapon 1 Swap"]
        self.assertEqual(red.name, "Redemption")
        self.assertAlmostEqual(red.stats["grenade_cdr"], 35)
        self.assertAlmostEqual(red.stats["cdr"], -31)
        self.assertFalse([u for u in red.unparsed if "Explosive" in u])

    def test_grenade_weights_follow_the_set(self):
        p = profile(BUILD9)
        w2, notes = S.derive_weights(p, 2)
        self.assertEqual(w2["grenade_proj"], S.CONFIG["weights"]["grenade_proj"])
        self.assertTrue(any("Oil Grenade" in n for n in notes))
        self.assertGreater(w2["phys_pct"], S.CONFIG["weights"]["phys_pct"])     # oil converts phys to fire


class WeaponSets(unittest.TestCase):
    def test_sets_and_skills_from_pob_flags(self):
        p = profile(BUILD9)
        self.assertEqual(p.weapon_sets(), [1, 2])
        self.assertEqual(p.computed_weapon_set, 1)
        self.assertIn("Incendiary Shot", p.set_skills(1))
        self.assertNotIn("Incendiary Shot", p.set_skills(2))     # set2="false" in the export
        self.assertIn("Oil Grenade", p.set_skills(2))
        self.assertEqual(S.weapon_kind(p.slots["Weapon 1 Swap"]), "Cannon")
        self.assertEqual(S.weapon_kind(p.slots["Weapon 1"]), "Crossbow")

    def test_fixture_computes_with_set_2(self):
        p = profile(SWAP_FIX)
        self.assertEqual(p.slots["Weapon 1 Swap"].name, "Redemption")
        self.assertEqual(p.computed_weapon_set, 2)       # main skill Oil Grenade is set 2 only
        self.assertIn("Oil Grenade", p.set_skills(2))
        self.assertIn("Incendiary Shot", p.set_skills(1))
        self.assertTrue(p.set_nodes[1] and p.set_nodes[2])
        stats2, lines2 = S.set_passive_stats(p, 2)
        self.assertGreater(stats2.get("grenade_cdr", 0), 0)

    def test_set_slot_names(self):
        self.assertEqual(S.weapon_set_slot("Weapon 1", 2), "Weapon 1 Swap")
        self.assertEqual(S.weapon_set_slot("Weapon 2 Swap", 1), "Weapon 2")
        self.assertEqual(S.slot_weapon_set("Weapon 1 Swap"), 2)
        self.assertIsNone(S.slot_weapon_set("Helmet"))
        self.assertEqual(S.plan_slot("weapon swap"), "Weapon 1 Swap")
        self.assertEqual(S.plan_slot("Weapon 2 Swap"), "Weapon 2 Swap")


class ScoreAgainstTheRightWeapon(unittest.TestCase):
    def setUp(self):
        self.p = profile(BUILD9)
        self.w, _ = S.derive_weights(self.p)

    def test_cannon_goes_to_the_redemption_set(self):
        it = S.parse_item_text(CANNON)
        for forced in (None, "Weapon 1"):          # "Weapon 1" = the trade category's default slot
            r = S.best_evaluation(self.p, it, forced, self.w, None)
            self.assertEqual(r.slot, "Weapon 1 Swap", forced)
            self.assertEqual(r.old.name, "Redemption")
            txt = S.explain(r)
            self.assertNotIn("ele dmg w/ attacks", txt)            # no -106% vs Gloom Core
            self.assertIn("extra grenade projectile", txt)
            self.assertTrue(any("weapon set 2" in n for n in r.notes))

    def test_explicit_swap_slot(self):
        r = S.best_evaluation(self.p, S.parse_item_text(CANNON), "Weapon 1 Swap", self.w, None)
        self.assertEqual(r.old.name, "Redemption")

    def test_crossbow_stays_on_set_1(self):
        r = S.best_evaluation(self.p, S.parse_item_text(CROSSBOW), None, self.w, None)
        self.assertEqual(r.slot, "Weapon 1")
        self.assertEqual(r.old.name, "Gloom Core")

    def test_fixture_cannon_vs_swap_redemption(self):
        p = profile(SWAP_FIX)
        w, _ = S.derive_weights(p)
        r = S.best_evaluation(p, S.parse_item_text(CANNON), None, w, None)
        self.assertEqual(r.slot, "Weapon 1 Swap")
        self.assertEqual(r.old.name, "Redemption")

    def test_slot_needs_for_the_swap(self):
        lines, _q, pre = S.slot_needs_detail(self.p, "Weapon 1 Swap", None)
        self.assertTrue(lines[0].startswith("weapon set 2: used by"))
        self.assertTrue(any("grenade mods" in l for l in lines))
        self.assertIn("grenade_proj", {x["stat"] for x in pre})

    def test_plan_with_the_swap_weapon(self):
        r = S.simulate_plan(self.p, [{"slot": "Weapon 1 Swap", "item": CANNON}])
        self.assertEqual(r["weapon_set"], 1)
        self.assertEqual([x["set"] for x in r["weapon_sets"]], [2])
        ws2 = r["weapon_sets"][0]
        self.assertEqual(ws2["delta"].get("fire_res"), 30.0)
        self.assertEqual(r["changes"][0]["weapon_set"], 2)
        self.assertEqual(r["delta"], {})                      # set 1 totals don't change
        self.assertTrue(any("[weapon set 2]" in x for x in r["reasons"]))


class CharacterSheet(unittest.TestCase):
    def test_build9_everything(self):
        sh = S.character_sheet(BUILD9)
        slots = {d["slot"]: d for d in sh["items"]}
        for s in ("Weapon 1", "Weapon 1 Swap", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1",
                  "Ring 2", "Belt", "Flask 1", "Flask 2", "Charm 1", "Charm 2"):
            self.assertIn(s, slots)
        red = slots["Weapon 1 Swap"]
        self.assertEqual((red["name"], red["base"], red["weapon_set"]), ("Redemption", "Trarthan Cannon", 2))
        self.assertIn("355% increased Physical Damage", red["mods"]["explicit"])
        self.assertIn("35% increased Cooldown Recovery Rate for Grenade Skills", red["mods"]["implicit"])
        self.assertIn("36% increased Physical Damage", red["mods"]["rune"])
        self.assertEqual(red["runes"], ["Greater Iron Rune", "Greater Iron Rune"])
        self.assertEqual((red["quality"], red["ilvl"], red["req"]["level"]), (7, 79, 65))
        self.assertEqual(red.get("kind"), "Cannon")
        gloom = slots["Weapon 1"]
        self.assertIn("106% increased Elemental Damage with Attacks", gloom["mods"]["explicit"])
        # skills: weapon set flags and main skill
        sk = {g["active"][0]["name"]: g for g in sh["skills"] if g["active"]}
        self.assertEqual(sk["Incendiary Shot"]["sets"], [1, 3])
        self.assertTrue(sk["Oil Grenade"]["main"])
        self.assertIn("Nova Projectiles", [x["name"] for x in sk["Oil Grenade"]["supports"]])
        # every PlayerStat
        import re
        with open(BUILD9, encoding="utf-8") as f:
            n = len(re.findall(r"<PlayerStat ", f.read()))
        self.assertEqual(len(sh["stats"]["player"]), n)
        self.assertEqual(sh["summary"]["weapon_sets"][2]["weapons"], ["Weapon 1 Swap: Redemption (Trarthan Cannon)"])
        self.assertIn("Essence of Virtue", [x["name"] for x in sh["passives"]["ascendancy"]])
        self.assertIn("enemyLevel", sh["config"]["defaults_shown"])

    def test_swap_fixture_passives_and_jewels(self):
        sh = S.character_sheet(SWAP_FIX)
        pa = sh["passives"]
        self.assertEqual(set(pa["weapon_set_nodes"]), {1, 2})
        self.assertIn("Grenadier", pa["weapon_set_nodes"][2]["nodes"])
        self.assertTrue(pa["jewels"])
        self.assertIn("Iron Reflexes", [k["name"] for k in pa["keystones"]])
        red = next(d for d in sh["items"] if d["slot"] == "Weapon 1 Swap")
        self.assertEqual(red["name"], "Redemption")
        self.assertIn("30% increased Cooldown Recovery Rate for Grenade Skills", red["mods"]["implicit"])
        boots = next(d for d in sh["items"] if d["slot"] == "Boots")
        self.assertNotIn("Ancient Leggings", boots["mods"].get("explicit", []))      # base-variant lines aren't mods

    def test_text_and_compact(self):
        sh = S.character_sheet(BUILD9)
        txt = S.character_sheet_text(sh)
        self.assertTrue(txt.startswith("SUMMARY:"))
        for part in ("ITEMS", "SKILLS", "PASSIVES", "STATS", "CONFIG", "Weapon 1 Swap (weapon set 2): Redemption"):
            self.assertIn(part, txt)
        self.assertLess(len(txt), 20000)
        compact = S.character_sheet_compact(sh)
        self.assertIn("Weapon set 2: Weapon 1 Swap: Redemption", compact)
        self.assertLess(len(compact), 5000)
        only = S.character_sheet(BUILD9, "skills")
        self.assertEqual(set(only), {"summary", "skills"})
        with self.assertRaises(ValueError):
            S.character_sheet(BUILD9, "nope")


if __name__ == "__main__":
    unittest.main()
