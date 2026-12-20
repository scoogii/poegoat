"""Sign-in window state machine (GUI-free, unit-tested with a fake window: tests/test_signin.py).

Why this exists (the v0.3.0 bug): sign-in status was only computed when the page asked (every 15 s),
from a guessed DOM selector (a "logout" link), and nothing ever hid the window after a successful
login. Closing the window with X destroyed it and set the window reference to None, so the app
reported "Not signed in" and trade searches had no window to run in, even though the login
cookies were still in the WebView2 profile. At startup there was no window at all, so a saved
login was never noticed either.

Now:
  * One sign-in window for the whole session. It is created hidden at startup (when the setting
    `signin_check_at_startup` is on), so a login saved in the persistent WebView2 profile
    (%LOCALAPPDATA%\\PoeGoat\\webview-profile) is detected without the user doing anything.
  * A background thread calls `tick()` every ~2 s. Each tick runs one small evaluate_js in that
    window that reads location/title and, when due, starts a same-origin probe:
        fetch('/my-account', {redirect: 'manual', credentials: 'same-origin'})
    Signed out, the site redirects to /login (the fetch sees an 'opaqueredirect'); signed in it
    answers 200. 🟡 That redirect is how the site behaves for other account pages; not verified live.
    As fallbacks, a visible "Log out" link or a POETOKEN cookie *name* (Sidekick's signal; the
    value never leaves the page) also count as signed in.
  * When the probe flips to signed-in while the user has the window open for sign-in and the page
    has left /login, the window is hidden (not destroyed) and the UI gets a "Signed in" toast.
  * Clicking X never destroys it: the `closing` handler hides it and returns False (pywebview
    cancels the close), so the session and the trade transport survive. Only quitting the app
    closes it for real.
  * "Open sign-in window" re-shows the same window. "Sign out" clears the site's session.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Dict, Optional

SITE = "https://www.pathofexile.com"
START_URL = SITE + "/my-account"     # signed out: the site sends you to /login
PROBE_PATH = "/my-account"
TICK_S = 2.0
PROBE_EVERY_ACTIVE_S = 6.0           # while the user is signing in
PROBE_EVERY_IDLE_S = 300.0           # once signed in / in the background

STATES = ("none", "loading", "signed_out", "challenge", "off_site", "signed_in", "error")


def status_script(want_probe: bool) -> str:
    """One evaluate_js per tick, returning a JSON string. Starts a probe if asked, or if this page has
    none yet (a navigation resets window.__poegoatAuth), unless one is already running."""
    return (
        "(function(){"
        "var A=(window.__poegoatAuth=window.__poegoatAuth||{});"
        "var host=location.hostname,ok=/(^|\\.)pathofexile\\.com$/.test(host);"
        f"if(({'true' if want_probe else 'false'}||!A.probe)&&ok&&!A.running){{A.running=true;"
        f"fetch({json.dumps(PROBE_PATH)},{{credentials:'same-origin',redirect:'manual',cache:'no-store',"
        "headers:{'X-Powered-By':'poegoat'}})"
        ".then(function(r){A.probe={status:r.status,type:r.type,url:r.url,redirected:r.redirected,"
        "cf:(r.headers.get('cf-mitigated')||''),at:Date.now()};})"
        ".catch(function(e){A.probe={error:String(e),at:Date.now()};})"
        ".then(function(){A.running=false;});}"
        "var t=document.title||'',b=document.body;"
        "var chal=/just a moment|attention required|verify you are human/i.test(t)||"
        "!!document.querySelector('#challenge-form,#challenge-stage,.cf-turnstile,iframe[src*=\"challenges.cloudflare\"]');"
        "return JSON.stringify({href:location.origin+location.pathname,host:host,path:location.pathname,"
        "title:t.slice(0,80),challenge:chal,ready:document.readyState,"
        "logout_link:!!document.querySelector('a[href*=\"logout\"]'),"
        "token_cookie:/(^|;\\s*)POETOKEN=/.test(document.cookie),"
        "probe:A.probe||null,probe_age:A.probe?(Date.now()-A.probe.at)/1000:null,probing:!!A.running});"
        "})()"
    )


SIGNOUT_SCRIPT = ("(function(){var a=document.querySelector('a[href*=\"logout\"]');"
                  "if(a){location.href=a.href;return 'link';}return 'none';})()")


def _as_obj(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def classify(d: Optional[Dict[str, Any]], previous: str) -> str:
    """Page report -> state. Pure function (tested directly)."""
    if not isinstance(d, dict):
        return "loading" if previous in ("none", "loading") else previous
    host = str(d.get("host") or "")
    if not (host == "pathofexile.com" or host.endswith(".pathofexile.com")):
        return "off_site"
    if d.get("challenge"):
        return "challenge"
    p = d.get("probe") or {}
    if p and not p.get("error"):
        if p.get("cf") == "challenge":
            return "challenge"
        status, typ, url = int(p.get("status") or 0), str(p.get("type") or ""), str(p.get("url") or "")
        if typ == "opaqueredirect" or status in (301, 302, 303, 307, 401) or "/login" in url:
            return "signed_out"                        # authoritative "no"
        if status == 200:
            return "signed_in"                         # authoritative "yes"
        if status == 403:
            return "challenge"
    if d.get("logout_link") or d.get("token_cookie"):
        return "signed_in"
    if str(d.get("path") or "").startswith("/login"):
        return "signed_out"
    return previous if previous in ("signed_in", "signed_out") else "signed_out"


MESSAGES = {
    "none": "Not signed in",
    "loading": "Checking sign-in…",
    "signed_out": "Not signed in",
    "challenge": "Verification needed",
    "off_site": "Sign-in window is off-site",
    "signed_in": "Signed in",
    "error": "Sign-in window not responding",
}


class SigninController:
    """Owns the one sign-in window. `create_window(hidden)` returns a pywebview-like window with
    show(), hide(), load_url(), evaluate_js(), clear_cookies() and events.closing / events.closed."""

    def __init__(self, create_window: Callable[[bool], Any], *, on_change: Callable[[Dict[str, Any], Optional[str]], None] = None,
                 clock: Callable[[], float] = time.monotonic, run_later: Callable[[Callable[[], None]], None] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self._create = create_window
        self.on_change = on_change or (lambda status, event: None)
        self.clock = clock
        self.sleep = sleep
        self.run_later = run_later or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.window = None
        self.visible = False
        self.state = "none"
        self.url = ""
        self.awaiting_login = False       # the user opened the window to sign in
        self.quitting = False
        self.last_report: Optional[Dict[str, Any]] = None
        self._last_probe_url = None
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ------------------------------------------------------------------ window lifecycle
    def get_window(self):
        """For the trade transport: the window exists (hidden or not) for the whole session."""
        return self.window

    def _ensure(self, hidden: bool) -> Any:
        with self._lock:
            if self.window is None:
                self.window = self._create(hidden)
                self.visible = not hidden
                self.state = "loading"
                ev = getattr(self.window, "events", None)
                if ev is not None:
                    ev.closing += self._on_closing
                    ev.closed += self._on_closed
            return self.window

    def start_hidden(self) -> Dict[str, Any]:
        """Startup check: load the site invisibly so a saved login is detected."""
        self._ensure(hidden=True)
        return self.status()

    def open(self) -> Dict[str, Any]:
        """The 'Open sign-in window' button: re-show the one window (create it if needed)."""
        with self._lock:
            existed = self.window is not None
            win = self._ensure(hidden=False)
            self.awaiting_login = self.state != "signed_in"
            self.visible = True
        if existed:
            win.show()
        self._notify(None)
        return self.status()

    def hide(self) -> None:
        with self._lock:
            win, self.visible = self.window, False
        if win is not None:
            try:
                win.hide()
            except Exception:
                pass

    def _on_closing(self, *_args) -> bool:
        """pywebview `closing` handler. Returning False cancels the close (keeps the session)."""
        if self.quitting:
            return True
        with self._lock:
            self.visible = False
            self.awaiting_login = False
        self.run_later(self.hide)        # hide outside the WinForms FormClosing callback
        self._notify(None)
        return False

    def _on_closed(self, *_args) -> None:
        """Only reached when the app quits (or pywebview closed it anyway): forget the window."""
        with self._lock:
            self.window, self.visible, self.state = None, False, "none"
        self._notify(None)

    def shutdown(self) -> None:
        self.quitting = True
        self._stop.set()

    def sign_out(self) -> Dict[str, Any]:
        win = self.window
        if win is None:
            return self.status()
        try:
            win.evaluate_js(SIGNOUT_SCRIPT)         # the site's own logout link ends the server session
        except Exception:
            pass
        self.sleep(1.5)
        try:
            win.clear_cookies()                    # and the profile forgets the login for sure
        except Exception:
            pass
        try:
            win.load_url(START_URL)
        except Exception:
            pass
        with self._lock:
            self.state, self.last_report, self._last_probe_url = "signed_out", None, None
        self._notify("signed_out")
        return self.status()

    # ------------------------------------------------------------------ polling
    def _probe_due(self) -> bool:
        r = self.last_report or {}
        if not r.get("probe"):
            return True
        if r.get("href") != self._last_probe_url:
            return True                            # navigated since the last probe
        age = r.get("probe_age")
        every = PROBE_EVERY_ACTIVE_S if (self.visible and self.state != "signed_in") else PROBE_EVERY_IDLE_S
        return age is None or age >= every

    def tick(self) -> Dict[str, Any]:
        win = self.window
        if win is None:
            return self.status()
        want = self._probe_due()
        try:
            report = _as_obj(win.evaluate_js(status_script(want)))
        except Exception:
            report = None
        event = None
        with self._lock:
            before = self.state
            if isinstance(report, dict):
                self.last_report = report
                self.url = str(report.get("href") or "")
                if want and report.get("probe"):
                    self._last_probe_url = report.get("href")
            elif before not in ("none", "loading"):
                report = self.last_report        # transient (page navigating): keep the last verdict
            self.state = classify(report, before if before != "none" else "loading")
            path = str((report or {}).get("path") or "")
            left_login = not path.startswith("/login")
            if self.state == "signed_in" and before != "signed_in":
                event = "signed_in"
                if self.visible and self.awaiting_login and left_login:
                    self.awaiting_login = False
                    event = "signed_in_hidden"
            elif self.state == "signed_out" and before == "signed_in":
                event = "signed_out"
            elif self.state == "challenge" and before != "challenge" and not self.visible:
                event = "challenge"
        if event == "signed_in_hidden":
            self.hide()
        if event or self.state != before:
            self._notify(event)
        return self.status()

    def run_poller(self, interval: float = TICK_S) -> None:
        def loop():
            while not self._stop.is_set():
                try:
                    self.tick()
                except Exception:
                    pass
                self._stop.wait(interval)
        threading.Thread(target=loop, daemon=True, name="signin-poller").start()

    # ------------------------------------------------------------------ status
    def status(self) -> Dict[str, Any]:
        st = self.state
        return {"open": self.window is not None, "visible": self.visible, "state": st,
                "logged_in": st == "signed_in", "on_site": st not in ("off_site", "none"),
                "url": self.url, "message": MESSAGES.get(st, st)}

    def _notify(self, event: Optional[str]) -> None:
        try:
            self.on_change(self.status(), event)
        except Exception:
            pass
