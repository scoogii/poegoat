"""v0.4.1 search flow: lazy fetching, 5-minute cache, cancel, one queue, trade budget, recent searches."""
import json
import threading
import time
import unittest

from helpers import DEMO, Clock, TradeSite, listings
from tradefinder_app.scoring.adapter import ScorerAdapter
from tradefinder_app.service import TradeFinderService
from tradefinder_app.storage import Storage
from tradefinder_app.trade.cancel import Cancelled, CancelToken
from tradefinder_app.trade.transport import WebviewFetchTransport, build_abort_script, build_fetch_script

REQ = {"slot": "ring", "stats": [{"key": "life", "min": 80}]}
SCORER = ScorerAdapter()
BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


def many(n):
    out = []
    for i in range(n):
        it = json.loads(json.dumps(listings()[i % 10]))
        it["id"] = f"id{i:02d}"
        out.append(it)
    return out


def mk(site, run_async=False):
    c = Clock()
    svc = TradeFinderService(Storage(":memory:"), site, SCORER, sleep=c.sleep, clock=c, run_async=run_async)
    svc.save_pob(BUILD)
    return svc, c


def kinds(site):
    return ["search" if "/search/" in p else "fetch" for _, p, _ in site.calls]


class LazyFetchTests(unittest.TestCase):
    def test_first_page_is_one_fetch_then_load_more(self):
        site = TradeSite(many(45))
        svc, c = mk(site)
        job = svc.start_search(REQ)["job_id"]
        st = svc.job_status(job)
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(kinds(site), ["search", "fetch"])            # was: search + 3 fetches
        r = st["result"]
        self.assertEqual((r["fetched"], r["available"], r["cap"], r["can_load_more"]), (10, 20, 20, True))
        self.assertIn("more available", st["message"])
        svc.load_more(job)
        r = svc.job_status(job)["result"]
        self.assertEqual(kinds(site), ["search", "fetch", "fetch"])
        self.assertEqual((r["fetched"], r["can_load_more"]), (20, False))   # default cap 20
        self.assertIn("error", svc.load_more(job))                     # nothing more under the cap

    def test_cap_is_configurable(self):
        site = TradeSite(many(45))
        svc, c = mk(site)
        svc.update_settings({"max_results": 35})
        job = svc.start_search(REQ)["job_id"]
        for _ in range(3):
            svc.load_more(job)
        r = svc.job_status(job)["result"]
        self.assertEqual(r["fetched"], 35)
        self.assertTrue(all(len(p.split("/fetch/")[1].split("?")[0].split(",")) <= 10
                            for _, p, _ in site.calls if "/fetch/" in p))

    def test_same_query_and_page_back_cost_no_requests(self):
        site = TradeSite(many(45))
        svc, c = mk(site)
        j1 = svc.start_search(REQ)["job_id"]
        svc.load_more(j1)
        n = len(site.calls)
        j2 = svc.start_search(REQ)["job_id"]                         # same query again (or a recent search)
        st = svc.job_status(j2)
        self.assertEqual(len(site.calls), n)
        self.assertTrue(st["result"]["cached"])
        svc.load_more(j2)                                              # page 2 was fetched before: cached too
        self.assertEqual(len(site.calls), n)
        self.assertEqual(svc.job_status(j2)["result"]["fetched"], 20)
        c.t += 301                                                     # after 5 minutes: real requests again
        svc.start_search(REQ)
        self.assertEqual(kinds(site)[n:], ["search", "fetch"])

    def test_recent_searches_dedupe_and_cached_flag(self):
        svc, c = mk(TradeSite(many(12)))
        svc.start_search(REQ)
        svc.start_search({"slot": "amulet", "stats": [{"key": "spirit", "min": 30}], "max_price": 2,
                          "currency": "divine"})
        svc.start_search(REQ)
        rec = svc.recent_searches()
        self.assertEqual([r["label"] for r in rec], ["Ring: Life 80+", "Amulet: Spirit 30+ · ≤ 2 div"])
        self.assertTrue(all(r["cached"] for r in rec))
        c.t += 400
        self.assertFalse(svc.recent_searches()[0]["cached"])

    def test_old_defaults_are_migrated(self):
        st = Storage(":memory:")
        self.assertEqual((st.get_settings()["max_results"], st.get_settings()["cache_ttl_s"]), (20, 300))
        st.set_settings({"max_results": 30, "cache_ttl_s": 120, "settings_rev": 1})
        st._migrate_settings()
        self.assertEqual((st.get_settings()["max_results"], st.get_settings()["cache_ttl_s"]), (20, 300))
        st.set_settings({"max_results": 45})
        st._migrate_settings()                                         # runs once: a user's own value stays
        self.assertEqual(st.get_settings()["max_results"], 45)

    def test_budget_in_job_status(self):
        rl = {"x-rate-limit-policy": "trade-search-request-limit", "x-rate-limit-rules": "Ip",
              "x-rate-limit-ip": "5:10:60", "x-rate-limit-ip-state": "3:10:0"}
        svc, c = mk(TradeSite(many(12), rl_headers=rl))
        st = svc.job_status(svc.start_search(REQ)["job_id"])
        self.assertIn("Searches: 3/4 per 10s", st["budget"]["text"])
        self.assertEqual(st["budget"]["policies"]["search"]["policy"], "trade-search-request-limit")


class CancelTests(unittest.TestCase):
    """Cancel during the search request, during a fetch batch and during a rate-limit wait."""

    def test_cancel_during_search_request(self):
        site = TradeSite(many(12))
        svc, c = mk(site)
        site.on_request = lambda m, p, tok: svc.cancel_search() if "/search/" in p else None
        st = svc.job_status(svc.start_search(REQ)["job_id"])
        self.assertEqual(st["state"], "cancelled")
        self.assertEqual(st["message"], "Search cancelled")
        self.assertEqual(kinds(site), ["search"])                      # no fetch after the cancel
        self.assertIsNone(st["result"])

    def test_cancel_during_fetch_keeps_scored_results(self):
        site = TradeSite(many(45))
        svc, c = mk(site)
        svc.update_settings({"max_results": 30})
        job = svc.start_search(REQ)["job_id"]                          # page 1 scored
        site.on_request = lambda m, p, tok: svc.cancel_search(job) if "/fetch/" in p else None
        svc.load_more(job)
        st = svc.job_status(job)
        self.assertEqual(st["state"], "cancelled")
        self.assertTrue(st["result"]["cancelled"])
        self.assertEqual(st["result"]["fetched"], 10)                  # the first page's results stay
        self.assertIn("showing the", st["message"])

    def test_cancel_during_rate_limit_wait_returns_promptly(self):
        rl = {"x-rate-limit-rules": "Ip", "x-rate-limit-ip": "5:60:60", "x-rate-limit-ip-state": "4:60:0"}
        site = TradeSite(many(12), rl_headers=rl)
        svc = TradeFinderService(Storage(":memory:"), site, SCORER, run_async=True)   # real clock + threads
        svc.save_pob(BUILD)
        svc.scheduler.limiter("search").update(200, rl)                # the search window is full: ~60 s wait
        job = svc.start_search(REQ)["job_id"]
        for _ in range(100):
            if svc.job_status(job).get("wait_reason") == "window":
                break
            time.sleep(0.02)
        st = svc.job_status(job)
        self.assertEqual(st["wait_reason"], "window")
        self.assertIn("Pacing", st["message"])
        t0 = time.monotonic()
        self.assertEqual(svc.cancel_search(job)["state"], "cancelled")  # the API answers at once
        time.sleep(0.3)
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(site.calls, [])                                # the search was never sent
        self.assertIsNone(svc.scheduler.waiting)

    def test_new_search_cancels_the_old_one(self):
        site = TradeSite(many(12))
        release = threading.Event()
        site.on_request = lambda m, p, tok: (release.wait(5), tok and tok.check())
        svc = TradeFinderService(Storage(":memory:"), site, SCORER, run_async=True)
        svc.save_pob(BUILD)
        j1 = svc.start_search(REQ)["job_id"]
        time.sleep(0.1)
        j2 = svc.start_search({"slot": "amulet", "stats": []})["job_id"]
        self.assertEqual(svc.job_status(j1)["state"], "cancelled")
        release.set()
        for _ in range(200):
            if svc.job_status(j2)["state"] != "running":
                break
            time.sleep(0.02)
        self.assertEqual(svc.job_status(j2)["state"], "done")
        self.assertEqual(svc.job_status(j1)["state"], "cancelled")

    def test_ask_claude_search_obeys_its_stop_flag(self):
        site = TradeSite(many(12))
        svc, c = mk(site)
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            svc.run_search(REQ, token=CancelToken(stop))
        self.assertEqual(site.calls, [])


class FakeWin:
    def __init__(self):
        self.scripts = []

    def evaluate_js(self, s):
        self.scripts.append(s)
        return "started" if "fetch(" in s else ("aborted" if ".abort()" in s else json.dumps({"done": False}))


class WebviewAbortTests(unittest.TestCase):
    def test_fetch_script_keeps_a_controller_per_request(self):
        js = build_fetch_script("r1", "GET", "/api/trade2/fetch/a?query=Q", None)
        self.assertIn("new AbortController()", js)
        self.assertIn("S.__ctl=S.__ctl||{}", js)
        self.assertIn("o.signal=ctl.signal", js)
        ab = build_abort_script("r1")
        self.assertIn('C[id];delete C[id];delete S[id]', ab)
        self.assertIn("c.abort()", ab)

    def test_cancel_aborts_the_in_flight_fetch(self):
        w, c, tok = FakeWin(), Clock(), CancelToken()

        def sleep(s):
            c.sleep(s)
            if len(w.scripts) >= 3:
                tok.cancel()
        t = WebviewFetchTransport(lambda: w, sleep=sleep, clock=c)
        with self.assertRaises(Cancelled):
            t.request("GET", "/api/trade2/fetch/a?query=Q", cancel=tok)
        self.assertIn(".abort()", w.scripts[-1])
        self.assertLess(sum(c.slept), 1.0)

    def test_cancelled_before_start_sends_nothing(self):
        w, tok = FakeWin(), CancelToken()
        tok.cancel()
        with self.assertRaises(Cancelled):
            WebviewFetchTransport(lambda: w).request("GET", "/api/trade2/data/leagues", cancel=tok)
        self.assertEqual(w.scripts, [])


if __name__ == "__main__":
    unittest.main()


class KeepCapsTests(unittest.TestCase):
    """v0.4.0: ring, life 80, lightning 20, chaos 15, 2 ex -> every result failed 'cold res would be 58%'."""
    USER = {"slot": "ring", "stats": [{"key": "life", "min": 80}, {"key": "lightning_res", "min": 20},
                                      {"key": "chaos_res", "min": 15}], "max_price": 2}

    def test_keep_caps_adds_the_missing_res(self):
        svc, c = mk(TradeSite(many(12)))
        r = svc.run_search({**self.USER, "keep_caps": True})
        self.assertEqual([a["label"] for a in r["caps_added"]], ["Cold res ≥ 17", "Lightning res ≥ 21"])
        ids = {f["id"]: f["value"]["min"] for g in r["query"]["query"]["stats"] for f in g["filters"]}
        self.assertEqual(ids["pseudo.pseudo_total_cold_resistance"], 17)
        self.assertEqual(ids["pseudo.pseudo_total_lightning_resistance"], 21)     # raised from 20
        self.assertIn("keeps cold at 75%", r["caps_added"][0]["why"])
        off = svc.run_search(self.USER)
        self.assertEqual(off["caps_added"], [])

    def test_target_slot_decides_which_caps(self):
        svc, c = mk(TradeSite(many(12)))
        r = svc.run_search({"slot": "ring", "target_slot": "Ring 1", "stats": [], "keep_caps": True})
        self.assertEqual({a["key"]: a["min"] for a in r["caps_added"]}, {"cold_res": 27, "lightning_res": 29})

    def test_all_failing_results_offer_a_one_click_fix(self):
        viper = [l for l in listings() if l["item"]["name"] == "Viper Coil"]
        svc, c = mk(TradeSite(viper))
        r = svc.run_search({**self.USER, "max_price": None})
        self.assertTrue(r["rows"] and all(x["fails"] for x in r["rows"]))
        fix = r["cap_fix"]
        self.assertIn("None of these keep your res capped. Add", fix["text"])
        self.assertTrue(any(s["key"] == "cold_res" for s in fix["stats"]))
        self.assertTrue(r["rows"][0]["replaces"].startswith("Ring "))

    def test_budget_currency_default_is_exalted_equivalent(self):
        from tradefinder_app.trade.query import SearchRequest, build_query
        q = build_query(SearchRequest.from_dict({"slot": "ring", "max_price": 2, "currency": ""}))
        self.assertEqual(q["query"]["filters"]["trade_filters"]["filters"]["price"], {"max": 2})   # no option
        q = build_query(SearchRequest.from_dict({"slot": "ring", "max_price": 2, "currency": "exalted"}))
        self.assertEqual(q["query"]["filters"]["trade_filters"]["filters"]["price"]["option"], "exalted")


class DiagnosticsTests(unittest.TestCase):
    def test_rate_limit_state_is_in_diagnostics_and_log(self):
        import tempfile
        from pathlib import Path
        from tradefinder_app.ui.api import Api
        from tradefinder_app.ui.demo_server import build_demo_context
        ctx = build_demo_context(Path(tempfile.mkdtemp(prefix="tf-diag-")), claude=False)
        ctx.trade.transport.latency = 0
        try:
            ctx.trade.run_search(REQ)
            text = Api(ctx).call("diagnostics")["data"]
            self.assertIn('"trade_limits"', text)
            self.assertIn("Ip 1/4 (max 5) per 10s", text)
            self.assertIn("rate limit search: server rules trade-search-request-limit", text)   # INFO log line
            self.assertNotIn("DemoQ1d", text)                                                    # no bodies
        finally:
            ctx.close()
