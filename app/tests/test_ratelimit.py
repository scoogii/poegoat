import unittest

from helpers import Clock
from tradefinder_app.trade.ratelimit import (RateLimiter, RateLimitHalted, parse_rate_limit_headers,
                                             parse_retry_after)

H = {"X-Rate-Limit-Policy": "trade-search-request-limit", "X-Rate-Limit-Rules": "Ip,Account",
     "X-Rate-Limit-Ip": "8:10:60,15:60:120", "X-Rate-Limit-Ip-State": "1:10:0,1:60:0",
     "X-Rate-Limit-Account": "3:5:60", "X-Rate-Limit-Account-State": "1:5:0"}


class ParseTests(unittest.TestCase):
    def test_parse(self):
        info = parse_rate_limit_headers(H)
        self.assertEqual(info.policy, "trade-search-request-limit")
        self.assertEqual(list(info.rules), ["Ip", "Account"])
        self.assertEqual(info.rules["Ip"][1].max_hits, 15)
        self.assertEqual(info.rules["Ip"][1].period, 60)
        self.assertEqual(info.rules["Ip"][1].restriction, 120)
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


class LimiterTests(unittest.TestCase):
    def mk(self, interval=5.0):
        c = Clock()
        return RateLimiter("t", interval, clock=c, sleep=c.sleep), c

    def test_min_interval(self):
        rl, c = self.mk(5)
        rl.acquire()
        self.assertEqual(c.slept, [])
        waits = []
        rl.acquire(on_wait=waits.append)
        self.assertAlmostEqual(sum(c.slept), 5.0)
        self.assertEqual(waits[0], 5.0)          # status callback sees "waiting 5s"

    def test_header_pacing_tighter_than_default(self):
        rl, c = self.mk(1)
        rl.record_response(200, {"X-Rate-Limit-Rules": "Ip", "X-Rate-Limit-Ip": "4:12:60", "X-Rate-Limit-Ip-State": "1:12:0"})
        self.assertAlmostEqual(rl.interval, 4.0)     # 12s / (4-1 safety) hits

    def test_near_full_window_blocks_for_period(self):
        rl, c = self.mk(1)
        rl.acquire()
        rl.record_response(200, {"X-Rate-Limit-Rules": "Ip", "X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "7:10:0"})
        self.assertGreaterEqual(rl.wait_time(), 10)

    def test_active_restriction(self):
        rl, c = self.mk(1)
        rl.record_response(200, {"X-Rate-Limit-Rules": "Ip", "X-Rate-Limit-Ip": "8:10:60", "X-Rate-Limit-Ip-State": "2:10:45"})
        self.assertAlmostEqual(rl.wait_time(), 45)

    def test_429_retry_after_backoff_and_halt(self):
        rl, c = self.mk(1)
        rl.record_response(429, {"Retry-After": "30"})
        self.assertAlmostEqual(rl.wait_time(), 30)
        c.t += 30
        rl.record_response(429, {})                  # no header: exponential backoff 10*2^1
        self.assertAlmostEqual(rl.wait_time(), 20)
        c.t += 20
        rl.record_response(429, {})
        self.assertTrue(rl.halted)
        with self.assertRaises(RateLimitHalted):
            rl.acquire()

    def test_success_resets_429_count(self):
        rl, c = self.mk(1)
        rl.record_response(429, {"Retry-After": "1"})
        rl.record_response(200, {})
        self.assertEqual(rl.consecutive_429, 0)


if __name__ == "__main__":
    unittest.main()
