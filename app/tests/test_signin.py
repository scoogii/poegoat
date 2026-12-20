"""Sign-in window state machine with a fake pywebview window (no display needed)."""
import json
import unittest

import helpers  # noqa: F401  (sets sys.path)
from tradefinder_app.trade.transport import TransportError, WebviewFetchTransport
from tradefinder_app.ui.signin import START_URL, SigninController, classify


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self):
        """Like pywebview's Event.set: True if any handler returned False (= cancel)."""
        return any(h() is False for h in self.handlers)


class FakeEvents:
    def __init__(self):
        self.closing, self.closed, self.shown = FakeEvent(), FakeEvent(), FakeEvent()


class FakeWindow:
    """Plays pathofexile.com: `page` is what status_script would report."""
    def __init__(self, hidden):
        self.hidden = hidden
        self.events = FakeEvents()
        self.calls = []
        self.page = {"host": "www.pathofexile.com", "path": "/login", "href": "https://www.pathofexile.com/login",
                     "title": "Login", "challenge": False, "logout_link": False, "token_cookie": False}
        self.probe = None           # what the next probe returns once started
        self.destroyed = False
        self.cookies_cleared = False

    def show(self):
        self.calls.append("show")
        self.hidden = False

    def hide(self):
        self.calls.append("hide")
        self.hidden = True

    def load_url(self, url):
        self.calls.append(("load_url", url))

    def clear_cookies(self):
        self.cookies_cleared = True

    def evaluate_js(self, script):
        if "__poegoatAuth" in script:
            d = dict(self.page)
            d["probe"] = self.probe          # as if the probe finished at once
            d["probe_age"] = 0.0 if self.probe else None
            return json.dumps(d)
        if "logout" in script:
            self.calls.append("logout_link")
            return "link"
        if "__tradefinder" in script and "fetch(" in script:
            return "started"
        if "__tradefinder" in script:
            return json.dumps({"done": True, "status": 200, "headers": {}, "body": "{}"})
        return None

    # helper: the user closes with X
    def click_x(self):
        cancelled = self.events.closing.fire()
        if not cancelled:
            self.destroyed = True
            self.events.closed.fire()
        return cancelled


SIGNED_IN_PROBE = {"status": 200, "type": "basic", "url": "https://www.pathofexile.com/my-account",
                   "redirected": False, "cf": "", "at": 1}
SIGNED_OUT_PROBE = {"status": 0, "type": "opaqueredirect", "url": "https://www.pathofexile.com/my-account",
                    "redirected": False, "cf": "", "at": 1}


def make():
    created, events = [], []
    def create(hidden):
        w = FakeWindow(hidden)
        created.append(w)
        return w
    c = SigninController(create, on_change=lambda st, ev: events.append((st["state"], ev)),
                         run_later=lambda fn: fn(), sleep=lambda s: None)
    return c, created, events


class TestClassify(unittest.TestCase):
    page = {"host": "www.pathofexile.com", "path": "/my-account"}

    def test_probe_is_authoritative(self):
        self.assertEqual(classify({**self.page, "probe": SIGNED_IN_PROBE}, "signed_out"), "signed_in")
        self.assertEqual(classify({**self.page, "probe": SIGNED_OUT_PROBE, "logout_link": True}, "signed_in"),
                         "signed_out")

    def test_fallbacks_and_special_pages(self):
        self.assertEqual(classify({**self.page, "probe": None, "token_cookie": True}, "loading"), "signed_in")
        self.assertEqual(classify({"host": "www.pathofexile.com", "path": "/login"}, "loading"), "signed_out")
        self.assertEqual(classify({"host": "accounts.google.com", "path": "/"}, "signed_out"), "off_site")
        self.assertEqual(classify({**self.page, "challenge": True}, "signed_in"), "challenge")
        self.assertEqual(classify({**self.page, "probe": {**SIGNED_IN_PROBE, "status": 403, "cf": "challenge"}},
                                  "signed_out"), "challenge")
        self.assertEqual(classify(None, "loading"), "loading")
        self.assertEqual(classify(None, "signed_in"), "signed_in")


class TestSigninController(unittest.TestCase):
    def test_login_is_detected_and_window_hides_itself(self):
        c, created, events = make()
        st = c.open()
        self.assertTrue(st["visible"])
        w = created[0]
        w.probe = SIGNED_OUT_PROBE
        self.assertEqual(c.tick()["state"], "signed_out")
        # the user logs in: the site redirects to /my-account and the probe answers 200
        w.page.update(path="/my-account", href="https://www.pathofexile.com/my-account")
        w.probe = SIGNED_IN_PROBE
        st = c.tick()
        self.assertTrue(st["logged_in"])
        self.assertFalse(st["visible"])
        self.assertIn("hide", w.calls)
        self.assertIn(("signed_in", "signed_in_hidden"), events)
        self.assertFalse(w.destroyed)

    def test_not_hidden_while_still_on_login_page(self):
        c, created, _ = make()
        c.open()
        w = created[0]
        w.probe = SIGNED_IN_PROBE                 # e.g. cookie already valid, page not redirected yet
        st = c.tick()
        self.assertTrue(st["logged_in"])
        self.assertTrue(st["visible"])
        self.assertNotIn("hide", w.calls)

    def test_close_button_hides_and_keeps_session(self):
        c, created, events = make()
        c.open()
        w = created[0]
        w.page.update(path="/my-account")
        w.probe = SIGNED_IN_PROBE
        c.visible = False   # pretend the user already saw it
        c.tick()
        c.open()
        self.assertTrue(w.click_x())             # close was cancelled
        self.assertFalse(w.destroyed)
        self.assertIn("hide", w.calls)
        st = c.status()
        self.assertTrue(st["logged_in"])
        self.assertTrue(st["open"])
        self.assertFalse(st["visible"])
        # the trade transport still has its window
        t = WebviewFetchTransport(c.get_window, sleep=lambda s: None)
        self.assertEqual(t.request("GET", "/api/trade2/data/leagues").status, 200)

    def test_reopen_reuses_the_same_window(self):
        c, created, _ = make()
        c.open()
        created[0].click_x()
        c.open()
        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].calls.count("show"), 1)
        self.assertTrue(c.status()["visible"])

    def test_startup_check_detects_saved_login_without_showing(self):
        c, created, events = make()
        c.start_hidden()
        w = created[0]
        self.assertTrue(w.hidden)
        w.page.update(path="/my-account")
        w.probe = SIGNED_IN_PROBE
        st = c.tick()
        self.assertTrue(st["logged_in"])
        self.assertNotIn("hide", w.calls)       # it was never shown
        self.assertIn(("signed_in", "signed_in"), events)

    def test_quitting_lets_the_window_close(self):
        c, created, _ = make()
        c.open()
        c.shutdown()
        self.assertFalse(created[0].click_x())
        self.assertTrue(created[0].destroyed)
        self.assertEqual(c.status()["state"], "none")
        with self.assertRaises(TransportError):
            WebviewFetchTransport(c.get_window).request("GET", "/api/trade2/data/leagues")

    def test_sign_out(self):
        c, created, events = make()
        c.start_hidden()
        w = created[0]
        w.page.update(path="/my-account")
        w.probe = SIGNED_IN_PROBE
        c.tick()
        st = c.sign_out()
        self.assertEqual(st["state"], "signed_out")
        self.assertTrue(w.cookies_cleared)
        self.assertIn("logout_link", w.calls)
        self.assertIn(("load_url", START_URL), w.calls)
        self.assertEqual(events[-1], ("signed_out", "signed_out"))

    def test_status_change_is_pushed_immediately(self):
        c, created, events = make()
        c.start_hidden()
        created[0].probe = SIGNED_OUT_PROBE
        c.tick()
        self.assertEqual(events[-1][0], "signed_out")
        created[0].page["challenge"] = True
        c.tick()
        self.assertEqual(events[-1], ("challenge", "challenge"))

    def test_probe_rate(self):
        c, created, _ = make()
        c.start_hidden()
        w = created[0]
        w.page.update(path="/my-account")
        w.probe = SIGNED_IN_PROBE
        c.tick()
        # signed in + hidden: the next probe is due only after the idle interval
        c.last_report["probe_age"] = 30
        self.assertFalse(c._probe_due())
        c.last_report["probe_age"] = 400
        self.assertTrue(c._probe_due())


if __name__ == "__main__":
    unittest.main()
