"""v0.4.3 trade-site style filters: stat groups (and / count / not), max values, type / requirement /
trade filters, base type and unique name, the "Any" category, item-search names and tooltip mod sections."""
import json
import tempfile
import unittest
from pathlib import Path

from helpers import DEMO, TradeSite, listings
from tradefinder_app.assistant.tools import TRADE_SLOTS
from tradefinder_app.context import build_context
from tradefinder_app.scoring.adapter import ScorerAdapter
from tradefinder_app.service import describe_request, mod_sections, restrictive_filters
from tradefinder_app.trade.match import check_listing
from tradefinder_app.trade.query import QueryError, SearchRequest, build_query, parse_request_text
from tradefinder_app.trade.stats import STATS, item_index
from tradefinder_app.ui.api import Api
from tradefinder_app.ui.demo_server import DemoTransport

BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


def req(**kw):
    return SearchRequest.from_dict({"slot": "ring", **kw})


def ctx(transport):
    c = build_context(transport, Path(tempfile.mkdtemp(prefix="tf-filters-")), intervals={"search": 0, "fetch": 0, "data": 0})
    c.trade.save_pob(BUILD)
    return c


class StatGroupTests(unittest.TestCase):
    def test_groups_map_to_query_groups_in_order(self):
        r = req(groups=[{"type": "and"}, {"type": "count", "min": 2}, {"type": "not"}],
                stats=[{"key": "life", "min": 80, "max": 150, "group": 0},
                       {"key": "fire_res", "min": 20, "group": 1}, {"key": "cold_res", "min": 20, "group": 1},
                       {"key": "lightning_res", "group": 1},
                       {"key": "chaos_res", "max": 5, "group": 2}])
        g = build_query(r)["query"]["stats"]
        self.assertEqual([x["type"] for x in g], ["and", "count", "not"])
        self.assertEqual(g[0]["filters"][0]["value"], {"min": 80, "max": 150})
        self.assertEqual(g[1]["value"], {"min": 2})
        self.assertEqual(len(g[1]["filters"]), 3)
        self.assertNotIn("value", g[1]["filters"][2])                 # no min/max: any value
        self.assertEqual(g[2]["filters"][0]["value"], {"max": 5})

    def test_disabled_rows_and_empty_groups_are_left_out(self):
        r = req(groups=[{"type": "and"}, {"type": "not"}, {"type": "and"}],
                stats=[{"key": "life", "min": 50, "group": 0}, {"key": "mana", "group": 1, "enabled": False},
                       {"key": "str", "min": 5, "group": 2}])
        g = build_query(r)["query"]["stats"]
        self.assertEqual([x["type"] for x in g], ["and", "and"])

    def test_no_stats_at_all_sends_one_empty_and_group(self):
        self.assertEqual(build_query(req(groups=[{"type": "and"}]))["query"]["stats"], [{"type": "and", "filters": []}])

    def test_count_group_needs_a_sensible_minimum(self):
        two = [{"key": "life", "group": 0}, {"key": "mana", "group": 0}]
        for bad in (None, 0, 3):
            with self.assertRaises(QueryError):
                build_query(req(groups=[{"type": "count", "min": bad}], stats=two))
        build_query(req(groups=[{"type": "count", "min": 2}], stats=two))

    def test_same_stat_in_two_groups_is_fine_but_not_twice_in_one(self):
        build_query(req(groups=[{"type": "and"}, {"type": "not"}],
                        stats=[{"key": "life", "min": 50, "group": 0}, {"key": "life", "min": 200, "group": 1}]))
        with self.assertRaises(QueryError):
            build_query(req(groups=[{"type": "and"}], stats=[{"key": "life", "group": 0}, {"key": "life", "group": 0}]))

    def test_bad_group_type_or_index(self):
        with self.assertRaises(QueryError):
            build_query(req(groups=[{"type": "weighted"}], stats=[{"key": "life", "group": 0}]))
        with self.assertRaises(QueryError):
            build_query(req(groups=[{"type": "and"}], stats=[{"key": "life", "group": 3}]))

    def test_min_larger_than_max(self):
        with self.assertRaises(QueryError):
            build_query(req(groups=[{"type": "and"}], stats=[{"key": "life", "min": 90, "max": 10, "group": 0}]))

    def test_legacy_requests_still_build_the_same(self):
        legacy = {"slot": "ring", "stats": [{"key": "life", "min": 50}, {"key": "chaos_res", "min": 10, "optional": True}]}
        g = build_query(SearchRequest.from_dict(legacy))["query"]["stats"]
        self.assertEqual([(x["type"], x.get("value")) for x in g], [("and", None), ("count", {"min": 1})])

    def test_round_trip_keeps_groups(self):
        r = req(groups=[{"type": "count", "min": 1}], stats=[{"key": "life", "min": 5, "group": 0}])
        again = SearchRequest.from_dict(json.loads(json.dumps(r.to_dict())))
        self.assertEqual(build_query(again), build_query(r))


class OtherFilterTests(unittest.TestCase):
    def test_type_filters(self):
        f = build_query(req(rarity="rare", min_item_level=75, max_item_level=82, min_quality=10))["query"]["filters"]
        t = f["type_filters"]["filters"]
        self.assertEqual(t["rarity"], {"option": "rare"})
        self.assertEqual(t["ilvl"], {"min": 75, "max": 82})
        self.assertEqual(t["quality"], {"min": 10})
        with self.assertRaises(QueryError):
            build_query(req(min_item_level=80, max_item_level=70))
        with self.assertRaises(QueryError):
            build_query(req(min_quality=40))

    def test_corrupted_yes_no_any_and_the_old_flag(self):
        misc = lambda **kw: build_query(req(**kw))["query"]["filters"].get("misc_filters")
        self.assertIsNone(misc())
        self.assertIsNone(misc(corrupted="any"))
        self.assertEqual(misc(corrupted=True)["filters"]["corrupted"], {"option": "true"})
        self.assertEqual(misc(corrupted=False)["filters"]["corrupted"], {"option": "false"})
        self.assertEqual(misc(exclude_corrupted=True)["filters"]["corrupted"], {"option": "false"})
        self.assertTrue(req(corrupted=False).exclude_corrupted)

    def test_price_range_currency_and_collapse(self):
        t = build_query(req(min_price=2, max_price=50, currency="divine", collapse=True))["query"]["filters"]["trade_filters"]["filters"]
        self.assertEqual(t["price"], {"min": 2, "max": 50, "option": "divine"})
        self.assertEqual(t["collapse"], {"option": "true"})
        t = build_query(req(min_price=3))["query"]["filters"]["trade_filters"]["filters"]
        self.assertEqual(t["price"], {"min": 3})
        self.assertNotIn("trade_filters", build_query(req(currency="exalted_equivalent"))["query"]["filters"])
        with self.assertRaises(QueryError):
            build_query(req(min_price=60, max_price=50))

    def test_base_type_and_unique_name(self):
        q = build_query(req(base_type=" Amethyst Ring ", name="Ventor's Gamble", rarity="unique"))["query"]
        self.assertEqual((q["type"], q["name"]), ("Amethyst Ring", "Ventor's Gamble"))
        q = build_query(req(base_type="", name=None))["query"]
        self.assertNotIn("type", q)
        self.assertNotIn("name", q)
        with self.assertRaises(QueryError):
            build_query(req(base_type="x" * 200))

    def test_any_category(self):
        with self.assertRaises(QueryError) as e:
            build_query(SearchRequest.from_dict({"slot": "any"}))
        self.assertIn("category", str(e.exception))
        q = build_query(SearchRequest.from_dict({"slot": "any", "base_type": "Amethyst Ring"}))["query"]
        self.assertNotIn("category", q["filters"]["type_filters"]["filters"])
        build_query(SearchRequest.from_dict({"slot": "any", "stats": [{"key": "life", "min": 100}]}))
        self.assertNotIn("any", TRADE_SLOTS)                 # Ask Claude always names a slot

    def test_quick_request_resets_groups_and_names(self):
        base = req(groups=[{"type": "not"}], stats=[{"key": "life", "group": 0}], base_type="Amethyst Ring")
        r, _ = parse_request_text("ring 60 life, chaos 10", base)
        self.assertEqual((r.groups, r.base_type), ([], None))
        self.assertEqual([s.key for s in r.stats], ["life", "chaos_res"])
        build_query(r)


class DescribeTests(unittest.TestCase):
    def test_recent_label_shows_ranges_not_and_item(self):
        r = req(groups=[{"type": "and"}, {"type": "not"}], base_type="Amethyst Ring",
                stats=[{"key": "life", "min": 80, "max": 120, "group": 0}, {"key": "mana", "max": 20, "group": 0},
                       {"key": "chaos_res", "group": 1}])
        self.assertEqual(describe_request(r), "Ring (Amethyst Ring): Life 80–120, Mana ≤20, no Chaos res")
        self.assertEqual(describe_request(SearchRequest.from_dict({"slot": "any", "name": "Headhunter"})),
                         "Headhunter: any stats")

    def test_zero_hints_skip_not_groups(self):
        r = req(groups=[{"type": "and"}, {"type": "not"}],
                stats=[{"key": "life", "min": 80, "group": 0}, {"key": "chaos_res", "group": 1}])
        hints = restrictive_filters(r)
        self.assertTrue(any(h.startswith("Maximum Life ≥ 80") for h in hints))
        self.assertIn("excluded: Chaos res", hints)
        self.assertFalse(any(h.startswith("Chaos Resistance") for h in hints))


class MatchNotGroupTests(unittest.TestCase):
    def test_not_group_rejects_items_that_have_the_stat(self):
        parse = ScorerAdapter().mod_parser()
        doom = listings()[0]                                         # has life, cold/lightning/chaos res
        q = lambda key, rng=None: build_query(req(groups=[{"type": "not"}], stats=[{"key": key, "group": 0, **(rng or {})}]))
        self.assertTrue(check_listing(q("life"), doom, parse))
        self.assertFalse(check_listing(q("fire_res"), doom, parse))       # it has none: 0 never counts
        self.assertFalse(check_listing(q("life", {"min": 500}), doom, parse))

    def test_demo_site_filters_by_base_and_name(self):
        t = DemoTransport(latency=0)
        body = build_query(req(base_type="Amethyst Ring"))
        ids = json.loads(t.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        self.assertTrue(ids)
        self.assertTrue(all(t.by_id[i]["item"]["baseType"] == "Amethyst Ring" for i in ids))
        body = build_query(req(name="Doom Loop"))
        ids = json.loads(t.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        self.assertEqual([t.by_id[i]["item"]["name"] for i in ids], ["Doom Loop"])


class KeepCapsWithGroupsTests(unittest.TestCase):
    def test_caps_go_into_an_and_group(self):
        c = ctx(TradeSite(listings()))
        r = c.trade.run_search({"slot": "ring", "target_slot": "Ring 1", "keep_caps": True,
                                "groups": [{"type": "not"}, {"type": "count", "min": 1}],
                                "stats": [{"key": "mana", "group": 0}, {"key": "lightning_res", "min": 5, "group": 1},
                                          {"key": "life", "group": 1}]})
        self.assertTrue(r["caps_added"])
        sent = r["query"]["query"]["stats"]
        self.assertEqual([g["type"] for g in sent], ["not", "count", "and"])
        light = STATS["lightning_res"].pseudo_id
        and_ids = [f["id"] for f in sent[2]["filters"]]
        self.assertIn(light, and_ids)                                  # moved out of the count group
        self.assertNotIn(light, [f["id"] for f in sent[1]["filters"]])
        self.assertEqual(sent[1]["value"], {"min": 1})
        c.close()


class TargetSlotScoringTests(unittest.TestCase):
    def test_rings_are_scored_against_the_slot_picked_in_fill_from_build(self):
        c = ctx(TradeSite(listings()))
        for target in ("Ring 1", "Ring 2"):
            r = c.trade.run_search({"slot": "ring", "target_slot": target, "stats": []}, use_cache=False)
            self.assertEqual({x["scored_slot"] for x in r["rows"] if x["score"] is not None}, {target})
            self.assertTrue(all(x["replaces"].startswith(target) for x in r["rows"] if x["replaces"]))
        c.close()


class ItemNamesTests(unittest.TestCase):
    def test_item_index(self):
        idx = item_index({"Amethyst Ring": "Ring", "Heavy Belt": "Belt", "Ultimate Life Flask": "Flask",
                          "Engraved Crossbow": "Crossbow"},
                         [{"name": "Headhunter", "base": "Heavy Belt"}, {"name": "headhunter", "base": "Heavy Belt"},
                          {"name": "Some Flask", "base": "Ultimate Life Flask"}, {"name": "", "base": "Heavy Belt"}])
        self.assertEqual([b["name"] for b in idx["bases"]], ["Amethyst Ring", "Engraved Crossbow", "Heavy Belt"])
        self.assertEqual(idx["bases"][1]["slot"], "crossbow")
        self.assertEqual(idx["uniques"], [{"name": "Headhunter", "base": "Heavy Belt", "slot": "belt"}])

    def test_api_lists_scorer_bases(self):
        c = ctx(TradeSite(listings()))
        r = Api(c).call("item_names")
        self.assertTrue(r["ok"], r)
        names = {b["name"]: b["slot"] for b in r["data"]["bases"]}
        self.assertEqual(names.get("Amethyst Ring"), "ring")
        self.assertGreater(len(names), 1000)
        c.close()


class TooltipSectionTests(unittest.TestCase):
    def test_sections_follow_the_tooltip(self):
        item = {"implicitMods": ["+9% to [Resistances|Chaos Resistance]"], "runeMods": [{"text": "+10% to Cold Resistance"}],
                "explicitMods": ["+131 to maximum [Life|Life]"], "craftedMods": ["+5 to Strength"]}
        flat, sec = mod_sections(item)
        self.assertEqual([s["kind"] for s in sec], ["implicit", "rune", "explicit"])
        self.assertEqual(sec[0]["lines"], [{"text": "+9% to Chaos Resistance", "tag": "implicit"}])
        self.assertEqual([l["tag"] for l in sec[2]["lines"]], ["", "crafted"])
        self.assertIn("+5 to Strength (crafted)", flat)

    def test_rows_carry_sections_and_level(self):
        c = ctx(TradeSite(listings()))
        r = c.trade.run_search({"slot": "ring", "stats": []})
        row = next(x for x in r["rows"] if x["name"] == "Doom Loop")
        self.assertEqual(row["req_level"], 70)
        self.assertEqual([s["kind"] for s in row["mod_sections"]], ["implicit", "explicit"])
        c.close()


if __name__ == "__main__":
    unittest.main()
