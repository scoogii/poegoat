import json
import unittest

from helpers import EXAMPLES  # noqa: F401  (sets sys.path)
from tradefinder_app.trade import links
from tradefinder_app.trade.query import (QueryError, SearchRequest, StatWant, build_query, estimate_complexity,
                                         parse_request_text, query_hash)


class BuildQueryTests(unittest.TestCase):
    def test_matches_design_ring_example(self):
        """DESIGN.md §7 ring_simple.json, byte-for-byte as a dict."""
        req = SearchRequest(slot="ring", stats=[StatWant("life", 50), StatWant("chaos_res", 15),
                                                StatWant("lightning_res", 25)], max_price=50)
        expected = json.loads((EXAMPLES / "ring_simple.json").read_text())
        self.assertEqual(build_query(req), expected)

    def test_count_group_currency_and_filters(self):
        req = SearchRequest(slot="ring", stats=[StatWant("fire_res", 20), StatWant("cold_res", 20),
                                                StatWant("lightning_res", 20)],
                            match="count", count_min=2, max_price=50, currency="exalted", exclude_corrupted=True,
                            max_req_level=85, min_item_level=75)
        q = build_query(req)["query"]
        self.assertEqual(q["stats"][0]["type"], "count")
        self.assertEqual(q["stats"][0]["value"], {"min": 2})
        self.assertEqual(q["filters"]["trade_filters"]["filters"]["price"], {"max": 50, "option": "exalted"})
        self.assertEqual(q["filters"]["misc_filters"]["filters"]["corrupted"], {"option": "false"})
        self.assertEqual(q["filters"]["req_filters"]["filters"]["lvl"], {"max": 85})
        self.assertEqual(q["filters"]["type_filters"]["filters"]["ilvl"], {"min": 75})
        self.assertEqual(q["status"]["option"], "securable")

    def test_not_instant_and_any_rarity(self):
        q = build_query(SearchRequest(slot="boots", stats=[StatWant("move_speed", 25)], instant_only=False,
                                      rarity="any"))["query"]
        self.assertEqual(q["status"]["option"], "available")
        self.assertNotIn("rarity", q["filters"]["type_filters"]["filters"])
        self.assertEqual(q["filters"]["type_filters"]["filters"]["category"]["option"], "armour.boots")
        self.assertNotIn("trade_filters", q["filters"])     # no price -> no price filter

    def test_explicit_only_uses_explicit_ids(self):
        q = build_query(SearchRequest(slot="helmet", stats=[StatWant("life", 80), StatWant("es", 50)],
                                      explicit_only=True))["query"]
        ids = [f["id"] for f in q["stats"][0]["filters"]]
        self.assertEqual(ids, ["explicit.stat_3299347043", "pseudo.pseudo_total_energy_shield"])  # ES has no explicit id

    def test_validation_errors(self):
        bad = [SearchRequest(slot="nope"), SearchRequest(slot="ring", stats=[StatWant("bogus", 1)]),
               SearchRequest(slot="ring", stats=[StatWant("life", 1), StatWant("life", 2)]),
               SearchRequest(slot="ring", max_price=0), SearchRequest(slot="ring", stats=[StatWant("life", 10, 5)]),
               SearchRequest(slot="ring", stats=[StatWant("life", 1)], match="count", count_min=3),
               SearchRequest(slot="ring", currency="gold")]
        for r in bad:
            with self.assertRaises(QueryError, msg=r):
                build_query(r)

    def test_complexity_limit(self):
        from tradefinder_app.trade.stats import STATS
        many = [StatWant(k, 1) for k in STATS]           # 26 stats * 4 = 104 + filters -> still ok
        self.assertLess(estimate_complexity(build_query(SearchRequest(slot="ring", stats=many))), 200)
        import tradefinder_app.trade.query as q
        old = q.MAX_COMPLEXITY
        q.MAX_COMPLEXITY = 20
        try:
            with self.assertRaises(QueryError):
                build_query(SearchRequest(slot="ring", stats=many))
        finally:
            q.MAX_COMPLEXITY = old

    def test_from_dict_ui_payload(self):
        r = SearchRequest.from_dict({"slot": "ring", "stats": [{"key": "life", "min": "60"}, {"key": "chaos_res", "min": None},
                                                               {"key": "dex", "min": 5, "enabled": False}],
                                     "max_price": "40", "currency": "", "count_min": "2", "max_req_level": ""})
        self.assertEqual([(s.key, s.min) for s in r.stats], [("life", 60), ("chaos_res", None)])
        self.assertEqual(r.max_price, 40)
        self.assertIsNone(r.currency)
        self.assertIsNone(r.max_req_level)

    def test_query_hash_stable(self):
        body = build_query(SearchRequest(slot="ring", stats=[StatWant("life", 50)]))
        self.assertEqual(query_hash(body, "L"), query_hash(json.loads(json.dumps(body)), "L"))
        self.assertNotEqual(query_hash(body, "L"), query_hash(body, "Standard"))


class ParseTextTests(unittest.TestCase):
    def test_typical_request(self):
        r, notes = parse_request_text("ring with 80 life, chaos res 15, lightning 25 under 50 ex instant")
        self.assertEqual(r.slot, "ring")
        self.assertEqual([(s.key, s.min) for s in r.stats], [("life", 80), ("chaos_res", 15), ("lightning_res", 25)])
        self.assertEqual(r.max_price, 50)
        self.assertIsNone(r.currency)
        self.assertTrue(r.instant_only)

    def test_divine_and_boots(self):
        r, _ = parse_request_text("boots ms 30 life 70 max 2 div not corrupted")
        self.assertEqual(r.slot, "boots")
        self.assertEqual(r.currency, "divine")
        self.assertEqual(r.max_price, 2)
        self.assertTrue(r.exclude_corrupted)
        self.assertEqual({s.key: s.min for s in r.stats}, {"move_speed": 30, "life": 70})

    def test_unknown_words_reported(self):
        r, notes = parse_request_text("amulet spirit 30 plus banana")
        self.assertEqual(r.slot, "amulet")
        self.assertTrue(any("banana" in n for n in notes))


class ParserSynonymTests(unittest.TestCase):
    def p(self, text):
        r, notes = parse_request_text(text)
        return r, {s.key: s.min for s in r.stats}, notes

    def test_spec_example_no_numbers(self):
        r, st, notes = self.p("ring with life and chaos res under 50 ex")
        self.assertEqual((r.slot, st, r.max_price, r.currency, notes), ("ring", {"life": None, "chaos_res": None},
                                                                      50, None, []))

    def test_units_and_symbols(self):
        r, st, _ = self.p("Ring 2: +80 maximum life, 30% chaos resistance, budget 1,5 divines")
        self.assertEqual((r.target_slot, st, r.max_price, r.currency), ("Ring 2", {"life": 80, "chaos_res": 30},
                                                                        1.5, "divine"))
        _, st, _ = self.p("helm 90+ hp, light res>=30")
        self.assertEqual(st, {"life": 90, "lightning_res": 30})
        r, st, _ = self.p("gloves with life ≥ 60 and dex at least 20 for 15c")
        self.assertEqual((st, r.max_price, r.currency), ({"life": 60, "dex": 20}, 15, "chaos"))

    def test_currency_spellings(self):
        for text, price, cur in [("belt 30ex", 30, None), ("belt under 2 d", 2, "divine"),
                                 ("belt for 3 exalted orbs", 3, None), ("belt max 1 divine orb", 1, "divine"),
                                 ("belt below 40 chaos orbs", 40, "chaos"), ("belt 2.5 divs", 2.5, "divine")]:
            r, _, _ = self.p(text)
            self.assertEqual((r.max_price, r.currency), (price, cur), text)
        _, st, _ = self.p("belt 80 dex")                          # "d" is not read out of "dex"
        self.assertEqual(st, {"dex": 80})

    def test_synonyms(self):
        cases = {"amu with 1 proj and spirit 30": ("amulet", {"proj_levels": 1, "spirit": 30}),
                 "boots movespeed 25, energy shield 60": ("boots", {"move_speed": 25, "es": 60}),
                 "body armor 150 health, cold resist 30": ("body", {"life": 150, "cold_res": 30}),
                 "gauntlets armour 100, all res 10": ("gloves", {"armour_flat": 100, "all_ele_res_mod": 10}),
                 "necklace 2 open suffixes": ("amulet", {"empty_suffix": 2})}
        for text, (slot, stats) in cases.items():
            r, st, _ = self.p(text)
            self.assertEqual((r.slot, st), (slot, stats), text)

    def test_match_ilvl_flags(self):
        r, st, _ = self.p("helmet life 80, at least 2 of fire res, cold res, lightning res, ilvl 80, uncorrupted, rare")
        self.assertEqual((r.match, r.count_min, r.min_item_level, r.exclude_corrupted, r.rarity),
                         ("count", 2, 80, True, "nonunique"))
        self.assertEqual(set(st), {"life", "fire_res", "cold_res", "lightning_res"})
        r, _, _ = self.p("second ring 50 life")
        self.assertEqual(r.target_slot, "Ring 2")

    def test_optional_stats_go_in_a_count_group_and_target_slot_is_not_sent(self):
        req = SearchRequest(slot="ring", target_slot="Ring 2", stats=[StatWant("life", 80),
                            StatWant("chaos_res", 10, optional=True), StatWant("str", 10, optional=True)])
        q = build_query(req)["query"]
        self.assertEqual([g["type"] for g in q["stats"]], ["and", "count"])
        self.assertEqual(q["stats"][1]["value"], {"min": 1})
        self.assertNotIn("Ring 2", json.dumps(q))
        with self.assertRaises(QueryError):
            build_query(SearchRequest(slot="ring", target_slot="Ring 3"))


class StatIdPerSlotTests(unittest.TestCase):
    """Ids checked against Exiled-Exchange-2 renderer/public/data/en/stats.ndjson (commit a025aeb), whose
    "resolve" entries pick a different (local) id on some item classes."""

    def ids(self, slot, *keys):
        q = build_query(SearchRequest(slot=slot, stats=[StatWant(k, 1) for k in keys]))["query"]
        return [f["id"] for f in q["stats"][0]["filters"]]

    def test_projectile_levels_is_one_id_everywhere(self):
        for slot in ("amulet", "crossbow", "bow", "quiver"):
            self.assertEqual(self.ids(slot, "proj_levels"), ["explicit.stat_1202301673"], slot)

    def test_spirit_is_local_on_body_armour_only(self):
        self.assertEqual(self.ids("body", "spirit"), ["explicit.stat_2704225257"])
        for slot in ("amulet", "sceptre", "helmet"):
            self.assertEqual(self.ids(slot, "spirit"), ["explicit.stat_3981240776"], slot)

    def test_flat_armour_is_local_on_armour_pieces(self):
        self.assertEqual(self.ids("helmet", "armour_flat"), ["explicit.stat_3484657501"])
        self.assertEqual(self.ids("body", "armour_flat"), ["explicit.stat_3484657501"])
        self.assertEqual(self.ids("belt", "armour_flat"), ["explicit.stat_809229260"])

    def test_added_fire_on_weapons_is_the_local_mod(self):
        """The user's crossbow search 'added fire attacks 150+' returned 0: weapons roll the local mod."""
        self.assertEqual(self.ids("crossbow", "added_fire_attacks"), ["explicit.stat_709508406"])
        self.assertEqual(self.ids("crossbow", "added_fire_local"), ["explicit.stat_709508406"])
        self.assertEqual(self.ids("ring", "added_fire_attacks"), ["explicit.stat_1573130764"])
        self.assertEqual(self.ids("gloves", "added_fire_attacks"), ["explicit.stat_1573130764"])

    def test_weapon_listing_is_read_back_with_the_local_id(self):
        from helpers import listings
        from tradefinder_app.scoring.adapter import ScorerAdapter
        from tradefinder_app.trade.match import stat_value
        item = {"explicitMods": ["Adds 101 to 166 Fire Damage", "+4 to Level of all Projectile Skills"]}
        parse = ScorerAdapter().mod_parser()
        self.assertEqual(stat_value(item, "explicit.stat_709508406", parse), 133.5)
        self.assertEqual(stat_value(item, "explicit.stat_1202301673", parse), 4)


class LinkTests(unittest.TestCase):
    def test_links(self):
        body = json.loads((EXAMPLES / "ring_simple.json").read_text())
        a = links.link_q(body, "Conquerors of Wraeclast")
        self.assertTrue(a.startswith("https://www.pathofexile.com/trade2/search/poe2/Conquerors%20of%20Wraeclast?q=%7B"))
        b = links.link_b64(body["query"], "Conquerors of Wraeclast")
        self.assertEqual(links.decode_b64_link(b), body["query"])
        self.assertEqual(b, links.link_b64(body["query"], "Conquerors of Wraeclast"))  # mtime=0 -> deterministic

    def test_listing_link_adds_account_without_mutating(self):
        body = json.loads((EXAMPLES / "ring_simple.json").read_text())
        url = links.listing_link(body, "Standard", "Seller#1", fmt="b64")
        q = links.decode_b64_link(url)
        self.assertEqual(q["filters"]["trade_filters"]["filters"]["account"], {"input": "Seller#1"})
        self.assertNotIn("account", body["query"]["filters"]["trade_filters"]["filters"])


if __name__ == "__main__":
    unittest.main()
