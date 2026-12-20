"""Search -> fetch -> score -> rank with mocked trade2 JSON and the REAL scorer (build9.xml)."""
import json
import unittest

from helpers import DEMO, Clock, TradeSite, listings
from tradefinder_app.scoring.adapter import ScorerAdapter, ScoreResult
from tradefinder_app.service import Row, TradeFinderService, rank_rows
from tradefinder_app.storage import Storage
from tradefinder_app.trade.client import TradeApiError, TradeClient
from tradefinder_app.trade.ratelimit import RateLimiter, RateLimitHalted
from tradefinder_app.trade.transport import HttpResponse

REQ = {"slot": "ring", "stats": [{"key": "life", "min": 80}, {"key": "chaos_res", "min": 10}], "max_price": 50}


def mk_service(site, scorer=None):
    c = Clock()
    svc = TradeFinderService(Storage(":memory:"), site, scorer or ScorerAdapter(), sleep=c.sleep, clock=c,
                             run_async=False)
    return svc, c


def row(score, price, idx="2026-12-20T10:00:00Z", lid="x"):
    return Row(0, lid, "", "", "Rare", None, False, None, None, price, "", idx, [], score, "", "", [], [], None, "")


class RankTests(unittest.TestCase):
    def test_order(self):
        rows = [row(None, 1, lid="unscored"), row(5.0, 10, lid="mid"), row(8.0, 100, lid="best"),
                row(8.0, 20, lid="best-cheaper"), row(5.0, None, lid="mid-noprice"),
                row(5.0, 10, idx="2026-12-20T11:00:00Z", lid="mid-newer")]
        out = [r.listing_id for r in rank_rows(rows)]
        self.assertEqual(out, ["best-cheaper", "best", "mid-newer", "mid", "mid-noprice", "unscored"])
        self.assertEqual([r.rank for r in rank_rows(rows)], [1, 2, 3, 4, 5, 6])


class BudgetTests(unittest.TestCase):
    def test_budget_conversion(self):
        from tradefinder_app.service import budget_in_ex
        from tradefinder_app.trade.query import SearchRequest
        rates = {"exalted": 1.0, "divine": 150.0, "chaos": 12.5}
        self.assertIsNone(budget_in_ex(SearchRequest(slot="ring"), rates))
        self.assertEqual(budget_in_ex(SearchRequest(slot="ring", max_price=50), rates), 50)
        self.assertEqual(budget_in_ex(SearchRequest(slot="ring", max_price=2, currency="divine"), rates), 300)
        self.assertIsNone(budget_in_ex(SearchRequest(slot="ring", max_price=2, currency="mirror"), rates))

    def test_filter_drops_over_budget_and_flags_unknown(self):
        from tradefinder_app.service import filter_budget
        rows = [row(9.0, 300, lid="over"), row(5.0, 50, lid="edge"), row(5.0, 50.9, lid="rate-drift"),
                row(4.0, None, lid="unknown"), row(3.0, 10, lid="cheap")]
        rows[3].price_amount, rows[3].price_currency = 3, "regal"
        kept, dropped = filter_budget(rows, 50)
        self.assertEqual([r.listing_id for r in kept], ["edge", "rate-drift", "unknown", "cheap"])
        self.assertEqual(dropped, 1)
        self.assertIn("couldn't convert 3 regal", kept[2].reasons[0])
        self.assertEqual(filter_budget(rows, None), (rows, 0))

    def test_ranking_never_shows_over_budget_even_if_site_returns_it(self):
        """The mocked site ignores the price filter; the client must still drop pricey listings."""
        svc, c = mk_service(TradeSite(listings()), ScorerAdapter())
        svc.save_pob((DEMO / "build9.xml").read_text(encoding="utf-8"))
        res = svc.run_search({**REQ, "max_price": 2, "currency": "divine"})   # budget 200 ex at default 100/div
        self.assertTrue(all(r["price_ex"] <= 200 * 1.02 for r in res["rows"]))
        self.assertIn("Dread Coil", [r["name"] for r in res["rows"]])        # exactly 2 div is within budget
        res = svc.run_search({**REQ, "max_price": 5})
        self.assertEqual({r["name"] for r in res["rows"]}, {"Ember Grip", "Hollow Turn"})


class FilterMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parse = staticmethod(ScorerAdapter().mod_parser())
        cls.by_name = {l["item"]["name"]: l for l in listings()}

    def q(self, *groups):
        return {"query": {"stats": list(groups)}}

    def test_and_group_pseudo_totals(self):
        from tradefinder_app.trade.match import check_listing
        q = self.q({"type": "and", "filters": [{"id": "pseudo.pseudo_total_life", "value": {"min": 80}},
                                               {"id": "pseudo.pseudo_total_chaos_resistance", "value": {"min": 10}}]})
        self.assertEqual(check_listing(q, self.by_name["Doom Loop"], self.parse), [])   # 9 implicit + 18 explicit chaos
        self.assertEqual(check_listing(q, self.by_name["Grim Band"], self.parse),
                         ["Chaos Resistance 0 (needs ≥ 10)"])
        self.assertEqual(len(check_listing(q, self.by_name["Ember Grip"], self.parse)), 2)

    def test_explicit_ids_ignore_implicits(self):
        from tradefinder_app.trade.match import check_listing
        q = self.q({"type": "and", "filters": [{"id": "explicit.stat_2923486259", "value": {"min": 20}}]})
        self.assertTrue(check_listing(q, self.by_name["Doom Loop"], self.parse))       # explicit chaos is only 18
        q2 = self.q({"type": "and", "filters": [{"id": "pseudo.pseudo_total_chaos_resistance", "value": {"min": 20}}]})
        self.assertEqual(check_listing(q2, self.by_name["Doom Loop"], self.parse), [])  # 9 + 18 = 27

    def test_count_max_disabled_and_unknown(self):
        from tradefinder_app.trade.match import check_listing
        res3 = [{"id": f"pseudo.pseudo_total_{e}_resistance", "value": {"min": 25}} for e in ("fire", "cold", "lightning")]
        q = self.q({"type": "count", "value": {"min": 2}, "filters": res3})
        self.assertEqual(check_listing(q, self.by_name["Grim Band"], self.parse), [])   # cold 35 + lightning 37
        self.assertEqual(check_listing(q, self.by_name["Viper Coil"], self.parse), ["only 1 of the 'at least 2' stats"])
        self.assertEqual(check_listing(q, self.by_name["Viper Coil"], self.parse, groups=("and",)), [])
        q = self.q({"type": "and", "filters": [{"id": "pseudo.pseudo_total_life", "value": {"max": 100}}]})
        self.assertTrue(check_listing(q, self.by_name["Doom Loop"], self.parse))       # 131 > max 100
        q = self.q({"type": "and", "filters": [{"id": "pseudo.pseudo_total_life", "value": {"min": 999}, "disabled": True},
                                               {"id": "pseudo.pseudo_total_energy_shield", "value": {"min": 999}},
                                               {"id": "explicit.stat_unknown", "value": {"min": 1}}]})
        self.assertEqual(check_listing(q, self.by_name["Doom Loop"], self.parse), [])   # unknown -> never fails

    def test_demo_mock_applies_stat_filters(self):
        from tradefinder_app.trade.query import SearchRequest, StatWant, build_query
        from tradefinder_app.ui.demo_server import DemoTransport
        t = DemoTransport(first_search_429=False, parse_lines=self.parse)
        body = build_query(SearchRequest(slot="ring", stats=[StatWant("life", 80), StatWant("chaos_res", 10)], max_price=50))
        ids = json.loads(t.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        names = {t.by_id[i]["item"]["name"] for i in ids}
        self.assertEqual(names, {"Doom Loop", "Viper Coil", "Storm Knot", "Rune Spiral"})
        body = build_query(SearchRequest(slot="ring", stats=[StatWant("fire_res", 25), StatWant("cold_res", 25),
                                                             StatWant("lightning_res", 25)], match="count", count_min=3))
        ids = json.loads(t.request("POST", "/api/trade2/search/poe2/x", body).text)["result"]
        self.assertEqual({t.by_id[i]["item"]["name"] for i in ids}, {"Cinder Whorl"})   # Grim Band: fire 22 < 25

    def test_rank_puts_mismatch_last(self):
        a, b = row(9.9, 1, lid="mismatch"), row(None, 5, lid="unscored")
        a.filter_mismatch = ["Chaos Resistance 0 (needs ≥ 10)"]
        self.assertEqual([r.listing_id for r in rank_rows([a, b, row(2.0, 3, lid="low")])], ["low", "unscored", "mismatch"])


class ClientTests(unittest.TestCase):
    def test_batches_and_cap(self):
        items = []
        for i in range(45):
            it = json.loads(json.dumps(listings()[i % 10]))
            it["id"] = f"id{i:02d}"
            items.append(it)
        site = TradeSite(items)
        c = Clock()
        cl = TradeClient(site, "Conquerors of Wraeclast", search_limiter=RateLimiter("s", 6, clock=c, sleep=c.sleep),
                         fetch_limiter=RateLimiter("f", 4, clock=c, sleep=c.sleep))
        sr = cl.search({"query": {}})
        got = cl.fetch(sr, 30)
        self.assertEqual(len(got), 30)
        fetches = [p for m, p, b in site.calls if "/fetch/" in p]
        self.assertEqual(len(fetches), 3)
        self.assertTrue(fetches[0].endswith("?query=Q1"))
        self.assertEqual(site.calls[0][1], "/api/trade2/search/poe2/Conquerors%20of%20Wraeclast")
        self.assertAlmostEqual(sum(c.slept), 8.0)      # 2 waits of 4s between 3 fetch batches

    def test_429_then_success(self):
        rl = {"x-rate-limit-rules": "Ip", "x-rate-limit-ip": "8:10:60", "x-rate-limit-ip-state": "1:10:0"}
        ok = HttpResponse(200, rl, json.dumps({"id": "Q", "result": ["a"], "total": 1}))
        site = TradeSite(listings(), [HttpResponse(429, {"retry-after": "7"}, "{}"), ok])
        c = Clock()
        msgs = []
        cl = TradeClient(site, "L", status=lambda m, w=None: msgs.append((m, w)),
                         search_limiter=RateLimiter("s", 1, clock=c, sleep=c.sleep))
        self.assertEqual(cl.search({}).ids, ["a"])
        self.assertGreaterEqual(sum(c.slept), 10)     # max(retry-after 7, backoff 10)
        self.assertTrue(any(m.startswith("Rate limited, waiting") for m, _ in msgs))

    def test_repeated_429_halts(self):
        site = TradeSite(listings(), [HttpResponse(429, {}, "{}")])
        c = Clock()
        cl = TradeClient(site, "L", search_limiter=RateLimiter("s", 1, clock=c, sleep=c.sleep))
        with self.assertRaises(RateLimitHalted):
            cl.search({})
        self.assertEqual(len(site.calls), 3)

    def test_error_kinds(self):
        cases = [(HttpResponse(403, {}, "<html>Just a moment... cloudflare</html>"), "cloudflare"),
                 (HttpResponse(401, {}, '{"error":{"message":"Logging in will increase this limit"}}'), "auth"),
                 (HttpResponse(400, {}, '{"error":{"code":2,"message":"Query is too complex."}}'), "query"),
                 (HttpResponse(500, {}, "oops"), "api")]
        for resp, kind in cases:
            c = Clock()
            cl = TradeClient(TradeSite(listings(), [resp]), "L", search_limiter=RateLimiter("s", 0, clock=c, sleep=c.sleep))
            with self.assertRaises(TradeApiError) as cm:
                cl.search({})
            self.assertEqual(cm.exception.kind, kind, resp.text)


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scorer = ScorerAdapter()
        cls.build = (DEMO / "build9.xml").read_text(encoding="utf-8")

    def test_scorer_integrates(self):
        self.assertEqual(self.scorer.mode, "internal", self.scorer.error)

    def test_end_to_end_ranked_with_real_scorer(self):
        site = TradeSite(listings())
        svc, c = mk_service(site, self.scorer)
        svc.save_pob(self.build)
        res = svc.run_search(REQ)
        rows = res["rows"]
        self.assertEqual(len(rows), 8)
        # TradeSite ignores stat filters, so the client-side check must flag and sink the misses
        bad = {r["name"] for r in rows if r["filter_mismatch"]}
        self.assertEqual(bad, {"Grim Band", "Cinder Whorl", "Hollow Turn", "Ember Grip"})
        self.assertEqual(res["filter_mismatches"], 4)
        n_ok = len(rows) - len(bad)
        self.assertFalse(any(r["filter_mismatch"] for r in rows[:n_ok]))      # all mismatches sorted last
        for part in (rows[:n_ok], rows[n_ok:]):
            scores = [r["score"] for r in part]
            self.assertEqual(scores, sorted(scores, reverse=True))
        grim = next(r for r in rows if r["name"] == "Grim Band")
        self.assertEqual(grim["reasons"][0], "Doesn't match filter: Chaos Resistance 0 (needs ≥ 10)")
        top = {r["name"]: r for r in rows}
        self.assertGreater(top["Doom Loop"]["score"], 7)                # README worked example: 7.7
        self.assertEqual(top["Viper Coil"]["verdict"], "hard fail")       # README: breaks the res caps
        self.assertTrue(any(x.startswith("FAIL:") for x in top["Viper Coil"]["reasons"]))
        self.assertNotIn("Dread Coil", top)                               # 2 div ≈ 200 ex > 50 ex budget
        self.assertNotIn("Woe Circle", top)                               # 1 div ≈ 100 ex > 50 ex budget
        self.assertEqual(res["over_budget_dropped"], 2)
        self.assertTrue(all(r["price_ex"] <= 50 for r in rows))
        self.assertIn("link_b64", svc.preview(REQ))
        self.assertIn("%22account%22", rows[0]["open_link"])            # per-listing link narrowed to seller

    def test_tokens_stripped_and_cache_reused(self):
        site = TradeSite(listings())
        svc, c = mk_service(site, self.scorer)
        svc.save_pob(self.build)
        svc.run_search(REQ)
        n = len(site.calls)
        res = svc.run_search(REQ)
        self.assertTrue(res["cached"])
        self.assertEqual(len(site.calls), n)                              # no new requests
        raw = svc.storage.db.execute("SELECT raw_json FROM listings").fetchall()
        self.assertTrue(raw)
        self.assertFalse(any("token" in r[0].lower() for r in raw))

    def test_stub_scorer_sorts_by_price(self):
        class NoScorer(ScorerAdapter):
            def __init__(self):
                self.mod, self.mode, self.error, self._profiles = None, "stub", "scorer.py missing", {}
        svc, c = mk_service(TradeSite(listings()), NoScorer())
        res = svc.run_search(REQ)
        self.assertTrue(all(r["score"] is None for r in res["rows"]))
        prices = [r["price_ex"] for r in res["rows"]]
        self.assertEqual(prices, sorted(prices))
        self.assertIn("scorer.py missing", res["rows"][0]["reasons"][0])

    def test_native_interface_is_preferred(self):
        class Native:
            CONFIG = {"currency_to_exalted": {}}
            @staticmethod
            def build_profile(pob):
                return "P"
            @staticmethod
            def score_listing(profile, listing_json, slot=None):
                return {"score": 12, "reasons": ["r"], "verdict": "great"}
        a = ScorerAdapter(Native())
        self.assertEqual(a.mode, "native")
        r = a.score_listing(a.build_profile("x"), {}, None)
        self.assertIsInstance(r, ScoreResult)
        self.assertEqual(r.score, 10.0)                                   # clamped to 0-10

    def test_job_runs_and_reports_errors(self):
        svc, c = mk_service(TradeSite(listings(), [HttpResponse(403, {}, "Just a moment...")]), self.scorer)
        job = svc.start_search(REQ)
        st = svc.job_status(job["job_id"])
        self.assertEqual(st["state"], "error")
        self.assertEqual(st["error_kind"], "cloudflare")
        self.assertIn("error", svc.start_search({"slot": "nope"}))


if __name__ == "__main__":
    unittest.main()
