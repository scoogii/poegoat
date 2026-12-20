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
