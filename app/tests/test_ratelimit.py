"""Proactive, header-driven rate limiting (trade/ratelimit.py) and the one request queue (trade/scheduler.py)."""
import json
import threading
import time
import unittest

from helpers import Clock
from tradefinder_app.trade.cancel import Cancelled, CancelToken
from tradefinder_app.trade.ratelimit import (PolicyLimiter, RateLimitHalted, Window, parse_rate_limit_headers,
                                             parse_retry_after)
from tradefinder_app.trade.scheduler import TradeScheduler, wait_message
from tradefinder_app.trade.transport import HttpResponse

H = {"X-Rate-Limit-Policy": "trade-search-request-limit", "X-Rate-Limit-Rules": "Ip,Account",
     "X-Rate-Limit-Ip": "8:10:60,15:60:120", "X-Rate-Limit-Ip-State": "1:10:0,1:60:0",
     "X-Rate-Limit-Account": "3:5:60", "X-Rate-Limit-Account-State": "1:5:0"}


def hdr(rule="5:10:60", state="1:10:0", policy="trade-search-request-limit", **extra):
    return {"X-Rate-Limit-Policy": policy, "X-Rate-Limit-Rules": "Ip", "X-Rate-Limit-Ip": rule,
            "X-Rate-Limit-Ip-State": state, **extra}


class ParseTests(unittest.TestCase):
    def test_parse(self):
        info = parse_rate_limit_headers(H)
        self.assertEqual(info.policy, "trade-search-request-limit")
        self.assertEqual(list(info.rules), ["Ip", "Account"])
        self.assertEqual(info.rules["Ip"][1], Window(15, 60, 120))
        self.assertEqual(info.states["Account"][0].hits, 1)
        self.assertEqual(info.active_restriction, 0)
        self.assertIsNone(info.retry_after)

    def test_case_insensitive_and_garbage(self):
        info = parse_rate_limit_headers({"x-rate-limit-rules": "ip", "x-rate-limit-ip": "5:10:60,junk,1:2",
                                         "retry-after": "abc"})
        self.assertEqual(len(info.rules["ip"]), 1)
        self.assertIsNone(info.retry_after)
        self.assertEqual(parse_rate_limit_headers({}).rules, {})
        self.assertEqual(parse_retry_after("12"), 12.0)
        self.assertIsNone(parse_retry_after("-3"))


class PolicyLimiterTests(unittest.TestCase):
    def mk(self, rules=None, spacing=0.0):
        c = Clock()
        return PolicyLimiter("search", rules or {"Ip": [Window(5, 10, 60)]}, min_spacing=spacing, clock=c), c

    def test_paces_before_the_limit_at_80_percent(self):
        lim, c = self.mk()
        self.assertEqual(lim.allowed(Window(5, 10, 60)), 4)          # 80% of 5
        for _ in range(4):
            self.assertEqual(lim.wait_time()[0], 0)
            lim.note_sent()
            c.t += 1
        w, why = lim.wait_time()                                      # 5th would reach the server's max-1
        self.assertEqual(why, "window")
        self.assertAlmostEqual(w, 6.0)                                # first hit (t=1000) expires at 1010
        c.t += w
        self.assertEqual(lim.wait_time()[0], 0)

    def test_tiny_window_still_allows_one(self):
        lim, _ = self.mk({"Ip": [Window(1, 5, 60)]})
        self.assertEqual(lim.allowed(Window(1, 5, 60)), 1)
        self.assertEqual(lim.wait_time()[0], 0)

    def test_min_spacing(self):
        lim, c = self.mk(spacing=1.5)
        lim.note_sent()
        self.assertEqual(lim.wait_time(), (1.5, "pace"))

    def test_server_rules_replace_guesses_and_state_adds_unseen_hits(self):
        lim, c = self.mk()
        lim.note_sent()
        lim.update(200, hdr(rule="8:10:60,15:60:120", state="6:10:0,6:60:0"))   # 5 hits we didn't make
        self.assertTrue(lim.from_server)
        self.assertEqual(lim.rules["Ip"], [Window(8, 10, 60), Window(15, 60, 120)])
        self.assertEqual(lim.used("Ip", Window(8, 10, 60)), 6)
        w, why = lim.wait_time()                                       # 6 used, 6 allowed (80% of 8)
        self.assertEqual(why, "window")
        self.assertAlmostEqual(w, 10)
        c.t += 10
        self.assertEqual(lim.used("Ip", Window(8, 10, 60)), 0)         # the extra hits expire with the window

    def test_active_penalty_blocks(self):
        lim, _ = self.mk()
        lim.update(200, hdr(state="2:10:45"))
        self.assertEqual(lim.wait_time(), (45, "penalty"))
        self.assertEqual(lim.level(), "penalty")

    def test_429_honours_retry_after_then_backs_off_then_pauses(self):
        lim, c = self.mk()
        lim.update(429, {"Retry-After": "4"})
        self.assertEqual(lim.wait_time(), (4, "retry"))                # first 429: exactly Retry-After
        c.t += 4
        lim.update(429, {})                                            # again, no header: 10*2^1
        self.assertAlmostEqual(lim.wait_time()[0], 20)
        c.t += 20
        lim.update(429, {"Retry-After": "30"})
        self.assertTrue(lim.halted)
        with self.assertRaises(RateLimitHalted) as cm:
            lim.check_halt()
        self.assertIn("paused searches for 5 min", str(cm.exception))
        c.t += 301
        lim.check_halt()                                               # the pause runs out by itself

    def test_success_resets(self):
        lim, _ = self.mk()
        lim.update(429, {"Retry-After": "1"})
        lim.update(200, {})
        self.assertEqual(lim.consecutive_429, 0)

    def test_transitions_are_logged_without_bodies(self):
        lim, c = self.mk()
        with self.assertLogs("poegoat", level="INFO") as logs:
            lim.update(200, hdr(rule="5:10:60", state="3:10:0"))
            lim.update(429, hdr(rule="5:10:60", state="5:10:60", **{"Retry-After": "60"}))
        text = "\n".join(logs.output)
        self.assertIn("server rules trade-search-request-limit Ip: 5/10s", text)
        self.assertIn("ok -> busy", text)
        self.assertIn("429 #1, waiting 60s", text)
        self.assertNotIn("{", text.split("rules")[-1])                  # no JSON bodies


class Site:
    """Fake trade site for the scheduler: scripted replies per kind, optional hook per request."""
    def __init__(self, replies=None):
        self.replies = replies or {}
        self.calls = []
        self.hook = None

    def request(self, method, path, body=None, cancel=None):
        kind = "search" if "/search/" in path else "fetch"
        self.calls.append(kind)
        if self.hook:
            self.hook(kind, cancel)
        q = self.replies.get(kind) or [HttpResponse(200, hdr(), "{}")]
        return q.pop(0) if len(q) > 1 else q[0]


class SchedulerTests(unittest.TestCase):
    def mk(self, site, rules=None):
        c = Clock()
        return TradeScheduler(site, clock=c, sleep=c.sleep, min_spacing={"search": 0, "fetch": 0},
                              rules=rules or {"search": {"Ip": [Window(5, 10, 60)]}, "fetch": {"Ip": [Window(10, 4, 60)]}}), c

    def test_waits_proactively_instead_of_hitting_429(self):
        site = Site()
        s, c = self.mk(site)
        waits = []
        for _ in range(6):
            s.request("search", "POST", "/api/trade2/search/poe2/x", {}, on_wait=lambda w, r, k: waits.append((r, k)))
        self.assertEqual(len(site.calls), 6)
        self.assertTrue(waits and all(r == "window" and k == "search" for r, k in waits))
        self.assertGreaterEqual(sum(c.slept), 10)        # 4 per 10 s: the 5th and 6th waited for the window

    def test_policies_are_separate_but_share_one_queue(self):
        s, c = self.mk(Site())
        for _ in range(4):
            s.request("search", "POST", "/api/trade2/search/poe2/x", {})
        s.request("fetch", "GET", "/api/trade2/fetch/a?query=Q")     # search window full, fetch is free
        self.assertEqual(c.slept, [])
        b = s.budget()
        self.assertEqual(b["policies"]["search"]["level"], "full")
        self.assertIn("Searches: 4/4 per 10s", b["text"])

    def test_429_retry_after_is_honoured_then_retried(self):
        site = Site({"search": [HttpResponse(429, hdr(state="1:10:4", **{"Retry-After": "4"}), "{}"),
                                HttpResponse(200, hdr(), '{"id":"Q"}')]})
        s, c = self.mk(site)
        msgs = []
        r = s.request("search", "POST", "/api/trade2/search/poe2/x", {}, on_wait=lambda w, why, k: msgs.append(
            wait_message(w, why, k)))
        self.assertEqual(r.status, 200)
        self.assertEqual(site.calls, ["search", "search"])
        self.assertGreaterEqual(sum(c.slept), 4)
        self.assertTrue(msgs[0].startswith("Rate limited by the trade site, waiting 4s"))

    def test_repeated_429_pauses(self):
        site = Site({"search": [HttpResponse(429, {}, "{}")]})
        s, c = self.mk(site)
        with self.assertRaises(RateLimitHalted):
            s.request("search", "POST", "/api/trade2/search/poe2/x", {})
        self.assertEqual(len(site.calls), 3)

    def test_pacing_waits_are_not_called_rate_limited(self):
        self.assertEqual(wait_message(2.2, "pace", "fetch"), "Next listings in 3s")
        self.assertTrue(wait_message(5, "window", "search").startswith("Pacing to stay under the trade limit"))

    # ---------------------------------------------------------------- cancel
    def test_cancel_during_rate_limit_wait(self):
        site = Site()
        s, c = self.mk(site)
        for _ in range(4):
            s.request("search", "POST", "/api/trade2/search/poe2/x", {})
        tok = CancelToken()

        def sleep(sec):          # the user presses Cancel two seconds into a ~10 s wait
            c.sleep(sec)
            if sum(c.slept) >= 2:
                tok.cancel()
        s._sleep = sleep
        with self.assertRaises(Cancelled):
            s.request("search", "POST", "/api/trade2/search/poe2/x", {}, token=tok)
        self.assertEqual(len(site.calls), 4)                  # the waiting request was never sent
        self.assertLess(sum(c.slept), 4)
        self.assertIsNone(s.waiting)
        s._sleep = c.sleep
        s.request("fetch", "GET", "/api/trade2/fetch/a?query=Q")   # the queue is free again

    def test_cancelled_request_leaves_the_queue_unsent(self):
        gate, release = threading.Event(), threading.Event()
        site = Site()
        site.hook = lambda kind, cancel: (gate.set(), release.wait(5)) if kind == "search" else None
        s = TradeScheduler(site, min_spacing={"search": 0, "fetch": 0})
        t = threading.Thread(target=lambda: s.request("search", "POST", "/api/trade2/search/poe2/x", {}))
        t.start()
        gate.wait(5)                                           # a search is in flight
        tok = CancelToken()
        err = []
        t2 = threading.Thread(target=lambda: err.append(self._catch(lambda: s.request(
            "fetch", "GET", "/api/trade2/fetch/a?query=Q", token=tok))))
        t2.start()
        time.sleep(0.1)
        self.assertEqual(s.budget()["queued"], 1)
        t0 = time.monotonic()
        tok.cancel()
        t2.join(2)
        self.assertLess(time.monotonic() - t0, 0.5)            # leaves the queue promptly
        self.assertIsInstance(err[0], Cancelled)
        release.set()
        t.join(5)
        self.assertEqual(site.calls, ["search"])               # the cancelled fetch was dropped

    @staticmethod
    def _catch(fn):
        try:
            fn()
        except Exception as e:
            return e
        return None

    def test_cancel_token_callbacks(self):
        tok, hits = CancelToken(), []
        tok.on_cancel(lambda: hits.append(1))
        tok.cancel("x")
        tok.cancel("y")
        tok.on_cancel(lambda: hits.append(2))                  # registered late: runs at once
        self.assertEqual((hits, tok.reason), ([1, 2], "x"))
        with self.assertRaises(Cancelled):
            tok.check()
        ev = threading.Event()
        CancelToken(ev).cancel()
        self.assertTrue(ev.is_set())                            # wraps Ask Claude's stop flag


if __name__ == "__main__":
    unittest.main()
