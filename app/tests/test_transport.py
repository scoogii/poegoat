import json
import unittest

from helpers import Clock
from tradefinder_app.trade.transport import (TransportError, WebviewFetchTransport, build_fetch_script,
                                             build_poll_script)


class FakeWindow:
    """Mimics pywebview Window.evaluate_js for the start/poll protocol."""
    def __init__(self, result=None, origin_ok=True, polls_before_done=2, vanish=False):
        self.result = result or {"done": True, "status": 200, "headers": {"X-Rate-Limit-Rules": "Ip"}, "body": '{"id":"Q"}'}
        self.origin_ok, self.polls, self.vanish = origin_ok, polls_before_done, vanish
        self.scripts = []

    def evaluate_js(self, script):
        self.scripts.append(script)
        if "fetch(" in script:
            return "started" if self.origin_ok else "wrong_origin"
        if self.vanish:
            return json.dumps({"missing": True})
        if self.polls > 0:
            self.polls -= 1
            return json.dumps({"done": False})
        return json.dumps(self.result)


class TransportTests(unittest.TestCase):
    def test_script_is_same_origin_and_allowlisted(self):
        s = build_fetch_script("abc", "POST", "/api/trade2/search/poe2/Standard", {"query": {}})
        self.assertIn('fetch("/api/trade2/search/poe2/Standard"', s)
        self.assertIn('"credentials": "same-origin"', s)
        self.assertIn("pathofexile", s)
        self.assertNotIn("cookie", s.lower())
        for bad in ("/api/trade2/whisper", "https://evil.example/api/trade2/search/x", "/login"):
            with self.assertRaises(ValueError):
                build_fetch_script("abc", "GET", bad, None)
        self.assertIn("delete S[id]", build_poll_script("abc"))

    def test_roundtrip(self):
        c = Clock()
        w = FakeWindow()
        r = WebviewFetchTransport(lambda: w, sleep=c.sleep, clock=c).request("POST", "/api/trade2/search/poe2/x", {})
        self.assertEqual(r.status, 200)
        self.assertEqual(r.headers["x-rate-limit-rules"], "Ip")          # lower-cased
        self.assertEqual(r.json(), {"id": "Q"})

    def test_errors(self):
        c = Clock()
        cases = [(lambda: None, "not open"), (lambda: FakeWindow(origin_ok=False), "not on pathofexile.com"),
                 (lambda: FakeWindow(vanish=True), "navigated"),
                 (lambda: FakeWindow(result={"done": True, "error": "TypeError: Failed to fetch"}), "Failed to fetch"),
                 (lambda: FakeWindow(polls_before_done=10_000), "No answer")]
        for get, msg in cases:
            w = get()
            t = WebviewFetchTransport(lambda w=w: w, timeout=5, sleep=c.sleep, clock=c)
            with self.assertRaises(TransportError) as cm:
                t.request("GET", "/api/trade2/data/leagues")
            self.assertIn(msg, str(cm.exception))


if __name__ == "__main__":
    unittest.main()
