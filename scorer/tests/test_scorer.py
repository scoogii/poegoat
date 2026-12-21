"""Unit tests for scorer.py — run:  python -m unittest discover -s tests -v   (from the scorer folder)"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import scorer  # noqa: E402

FIX = os.path.join(HERE, "fixtures")
SAMPLES = os.path.join(HERE, "samples")
BUILD = os.path.join(FIX, "build9.xml")


def ctx():
    p = scorer.Profile(scorer.load_pob_xml(BUILD), "you")
    w, _ = scorer.derive_weights(p)
    refs = scorer.load_ref_profiles([], use_store=True)
    return p, w, scorer.Benchmark(p, refs)


class TestParsing(unittest.TestCase):
    def test_profile(self):
        p = scorer.Profile(scorer.load_pob_xml(BUILD))
        self.assertEqual(p.ascendancy, "Gemling Legionnaire")
        self.assertEqual(p.s("Life"), 2656)
        self.assertEqual(p.res_uncapped("fire"), 83)
        r2 = p.slots["Ring 2"].stats
        self.assertEqual(r2["cold_res"], 22)
        self.assertEqual(r2["chaos_res"], 19)
        self.assertEqual(p.slots["Body Armour"].stats["spirit"], 54)
        self.assertIn("Incendiary Shot", p.main_skills())
        self.assertIn("Oil Grenade", p.main_skills())
        self.assertTrue(p.flags()["ignite"] and p.flags()["crossbow"])

    def test_ctrl_c_text(self):
        items = scorer.load_candidates([os.path.join(SAMPLES, "candidates.txt")])
        self.assertEqual(len(items), 3)
        doom = items[0]
        self.assertEqual(doom.category, "Ring")
        self.assertEqual(doom.stats["chaos_res"], 27)  # implicit 11 + explicit 16
        self.assertEqual(doom.stats["added_fire_attacks"], 13)
        self.assertEqual(doom.price, (8.0, "exalted"))
        self.assertEqual(items[2].category, "Belt")

    def test_trade_json(self):
        items = scorer.load_candidates([os.path.join(SAMPLES, "trade_fetch.json")])
        self.assertEqual(len(items), 2)
        ring = items[0]
        self.assertEqual(ring.stats["life"], 97)
        self.assertEqual(ring.stats["cold_res"], 20)
        self.assertEqual(ring.stats["dex"], 21)
        self.assertEqual(ring.price, (2.0, "divine"))
        self.assertEqual(items[1].stats["stun_flat"], 64)

    def test_trade_json_with_object_mods(self):
        # v0.3.0 bug: the live trade2 API can put objects in mod arrays -> 'dict' has no attribute 'strip'
        obj = {"id": "x", "item": {"name": "N", "baseType": "Topaz Ring", "rarity": "Rare",
                                   "explicitMods": ["+50 to maximum Life", {"text": "+20% to Fire Resistance"}, None, 7],
                                   "runeMods": [{"description": "+10% to Cold Resistance"}],
                                   "desecratedMods": [{"foo": 1}]}}
        it = scorer.parse_trade_json(obj)[0]
        self.assertEqual(it.stats.get("life"), 50)
        self.assertEqual(it.stats.get("fire_res"), 20)
        self.assertEqual(it.stats.get("cold_res"), 10)
        stats, _ = scorer.parse_mod_lines([{"text": "+5 to Strength"}, None, ""])
        self.assertEqual(stats, {"str": 5})

    def test_pob_range_and_tags(self):
        st, _ = scorer.parse_mod_lines(["{tags:chaos}{range:0.5}+(7-13)% to Chaos Resistance",
                                        "{enchant}{rune}Bonded: +20 to maximum Life",
                                        "+16% to all Elemental Resistances (implicit)",
                                        "+12 to Strength and Dexterity"])
        self.assertEqual(st["chaos_res"], 10)
        self.assertEqual(st["life"], 20)
        self.assertEqual(st["fire_res"], 16)
        self.assertEqual(st["str"], 12)
        self.assertEqual(st["dex"], 12)

    def test_code_roundtrip_with_noise(self):
        with open(BUILD, encoding="utf-8") as f:
            xml = f.read()
        code = scorer.encode_pob_xml(xml)
        self.assertEqual(scorer.load_pob_xml(f"here is my build: {code}  thanks!"), xml)
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("PoB:\n" + code + "\n")
        try:
            self.assertEqual(scorer.load_pob_xml(f.name), xml)
        finally:
            os.unlink(f.name)


class TestScoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.w, cls.bench = ctx()
        cls.items = {i.name: i for i in scorer.load_candidates(
            [os.path.join(SAMPLES, "candidates.txt"), os.path.join(SAMPLES, "trade_fetch.json")])}

    def best(self, name):
        return scorer.best_evaluation(self.p, self.items[name], None, self.w, self.bench)

    def test_clear_upgrade(self):
        r = self.best("Doom Loop")
        self.assertFalse(r.fails)
        self.assertGreater(r.score, 6.5)

    def test_breaks_caps(self):
        r = self.best("Viper Coil")
        self.assertTrue(any("lightning res" in f for f in r.fails))
        self.assertLessEqual(r.score, scorer.CONFIG["fail_cap"])
        self.assertGreater(r.paper_score, 7)  # looks good on paper

    def test_sidegrade(self):
        r = self.best("Brood Cord")
        self.assertFalse(r.fails)
        self.assertTrue(4.25 <= r.score < 5.75, r.score)

    def test_contributions_sum_to_score(self):
        r = self.best("Corpse Cord")
        self.assertAlmostEqual(sum(c.score for c in r.contribs), r.raw_score - 5, places=6)

    def test_spirit_constraint(self):
        it = scorer.parse_item_text("Rarity: Rare\nX\nDastard Armour\n--------\nArmour: 500\n--------\n+150 to maximum Life\n"
                                    "+30% to Fire Resistance\n+30% to Lightning Resistance")
        r = scorer.evaluate(self.p, it, "Body Armour", self.w, self.bench)
        self.assertTrue(any("spirit" in f for f in r.fails))

    def test_spirit_bonus_applied_once_and_used_by_hard_fail(self):
        # build9: Spirit 54, SpiritUnreserved -128 -> 182 reserved; the body armour gives 54 spirit
        p = self.p
        q = scorer.apply_spirit_bonus(p, 100)
        self.assertEqual(q.s("Spirit"), 154)
        self.assertEqual(q.s("SpiritUnreserved"), -28)
        self.assertEqual(q.spirit_reserved, p.spirit_reserved)
        self.assertEqual(p.s("Spirit"), 54)                 # the original is untouched
        q2 = scorer.apply_spirit_bonus(q, 100)               # re-applying sets, never adds twice
        self.assertEqual(q2.s("Spirit"), 154)
        self.assertEqual(scorer.apply_spirit_bonus(q, 40).s("Spirit"), 94)
        it = scorer.parse_item_text("Rarity: Rare\nX\nDastard Armour\n--------\nArmour: 500\n--------\n+150 to maximum Life\n"
                                    "+30% to Fire Resistance\n+30% to Lightning Resistance")
        # enough quest spirit: losing the armour's 54 spirit no longer turns skills off
        rich = scorer.apply_spirit_bonus(p, 200)
        r = scorer.evaluate(rich, it, "Body Armour", self.w, self.bench)
        self.assertFalse(any("spirit" in f for f in r.fails), r.fails)
        r = scorer.evaluate(q, it, "Body Armour", self.w, self.bench)
        self.assertTrue(any("spirit" in f for f in r.fails))

    def test_needs_query(self):
        lines, q = scorer.slot_needs(self.p, "Ring 2", self.bench)
        flt = {f["id"]: f["value"]["min"] for f in q["query"]["stats"][0]["filters"]}
        self.assertEqual(flt["pseudo.pseudo_total_lightning_resistance"], 21)
        self.assertEqual(flt["pseudo.pseudo_total_cold_resistance"], 17)
        self.assertEqual(q["query"]["filters"]["type_filters"]["filters"]["category"]["option"], "accessory.ring")

    def test_needs_detail_prefill_with_reasons(self):
        lines, q, pre = scorer.slot_needs_detail(self.p, "Ring 2", self.bench)
        self.assertEqual((lines, q), scorer.slot_needs(self.p, "Ring 2", self.bench))
        by = {x["stat"]: x for x in pre}
        self.assertEqual(by["light_res"]["min"], 21)
        self.assertEqual(by["light_res"]["group"], "and")
        self.assertIn("keeps lightning at 75% when you swap out your current ring 2", by["light_res"]["why"])
        self.assertEqual(by["chaos_res"]["group"], "count")
        self.assertIn("chaos res", by["chaos_res"]["why"])
        # one prefill entry per filter in the query
        n = sum(len(g["filters"]) for g in q["query"]["stats"])
        self.assertEqual(len(pre), n)
        self.assertTrue(all(x["why"] for x in pre))
        _, _, boots = scorer.slot_needs_detail(self.p, "Boots", self.bench)
        self.assertIn("current boots (they give 18", " ".join(x["why"] for x in boots))


class TestSimilar(unittest.TestCase):
    def test_mock_ninja_json_and_codes_file(self):
        builds = scorer.collect_ref_builds(
            [os.path.join(FIX, "similar_codes.txt")], [os.path.join(FIX, "ninja_character_mock.json")],
            use_store=False, offline=True)
        labels = {b.label for b in builds}
        self.assertIn("youtuber-l92", labels)
        self.assertIn("MockAccount#1234/MockGemling", labels)
        mock = [b for b in builds if b.label.startswith("Mock")][0]
        self.assertIn("/character/MockAccount#1234/MockGemling", mock.link)
        me = scorer.Profile(scorer.load_pob_xml(BUILD))
        agg = scorer.aggregate_similar(me, builds, top=15, min_level=90)
        self.assertEqual(agg["kept"], 2)
        self.assertIn("Ring", agg["slots"])
        self.assertIsNotNone(scorer.slot_examples_text(agg, "Ring 2"))

    def test_url_fallback_message(self):
        orig = scorer._http_get
        scorer._http_get = lambda url, timeout=10: (_ for _ in ()).throw(OSError("blocked"))
        try:
            with self.assertRaises(ValueError) as cm:
                scorer.fetch_pob_from_url("https://pobb.in/abcDEF123")
            self.assertIn("paste the code instead", str(cm.exception))
        finally:
            scorer._http_get = orig

    def test_url_page_with_code(self):
        with open(BUILD, encoding="utf-8") as f:
            xml = f.read()
        code = scorer.encode_pob_xml(xml)
        orig = scorer._http_get
        scorer._http_get = lambda url, timeout=10: f"<html><textarea>{code}</textarea></html>"
        try:
            self.assertEqual(scorer.fetch_pob_from_url("https://pobb.in/abcDEF123"), xml)
        finally:
            scorer._http_get = orig


class TestCLI(unittest.TestCase):
    def test_rank_runs(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = scorer.main(["rank", "--pob", BUILD, os.path.join(SAMPLES, "candidates.txt"),
                              os.path.join(SAMPLES, "trade_fetch.json"), "--brief"])
        self.assertEqual(rc, 0)
        out = buf.getvalue()
        self.assertIn("Detected: Mercenary / Gemling Legionnaire", out)
        self.assertIn("FAIL", out)


if __name__ == "__main__":
    unittest.main()
