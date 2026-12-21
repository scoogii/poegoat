"""HTTP transports for trade2 calls.

The real transport (`WebviewFetchTransport`) runs `fetch()` *inside the logged-in
pathofexile.com webview page* through `window.evaluate_js`. That makes each call a
same-origin request carrying the user's own cookies, Cloudflare clearance and IP — the
Sidekick-style approach — while this process never sees or stores a cookie value.

How a call works (robust across pywebview versions, no Promise support needed):
  1. evaluate_js(start script): kicks off fetch(), stores {status, headers, body} in
     window.__tradefinder[<id>] when done, returns "started" immediately.
  2. evaluate_js(poll script) every ~250 ms until the slot is filled, then deletes it.
If the page navigates in between, the slot disappears and we report that clearly.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Protocol

from .cancel import Cancelled, CancelToken

SITE_HOST_RX = r"(^|\.)pathofexile\.com$"
# Read-only endpoints the app may call from the sign-in page. Nothing that buys, whispers or travels.
ALLOWED_PREFIXES = ("/api/trade2/search/", "/api/trade2/fetch/", "/api/trade2/data/",
                    "/character-window/get-characters", "/character-window/get-items")
EXTRA_HEADERS = {"X-Powered-By": "poegoat"}   # honest identification, as Sidekick does


@dataclass
class HttpResponse:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)   # lower-cased names
    text: str = ""

    def __post_init__(self):
        # pywebview's evaluate_js may hand back an already-parsed JSON body: keep `text` a string.
        if self.text is None:
            self.text = ""
        elif isinstance(self.text, (dict, list)):
            self.text = json.dumps(self.text)
        elif not isinstance(self.text, str):
            self.text = str(self.text)
        try:
            self.status = int(self.status or 0)
        except (TypeError, ValueError):
            self.status = 0
        self.headers = {str(k).lower(): str(v) for k, v in (self.headers or {}).items()}

    def json(self) -> Any:
        return json.loads(self.text) if self.text else None


class TransportError(RuntimeError):
    """The request could not be made at all (window closed, wrong page, JS error, timeout)."""


class Transport(Protocol):
    def request(self, method: str, path: str, body: Optional[dict] = None,
                cancel: Optional[CancelToken] = None) -> HttpResponse: ...


def build_fetch_script(req_id: str, method: str, path: str, body: Optional[dict]) -> str:
    """JS that starts a same-origin fetch and parks the result in window.__tradefinder[req_id]."""
    if not path.startswith(ALLOWED_PREFIXES):
        raise ValueError(f"Only {', '.join(ALLOWED_PREFIXES)} paths may be requested")
    headers = dict(EXTRA_HEADERS)
    opts: Dict[str, Any] = {"method": method.upper(), "credentials": "same-origin", "headers": headers}
    if body is not None:
        headers["Content-Type"] = "application/json"
        opts["body"] = json.dumps(body, separators=(",", ":"))
    # Each request gets its own AbortController, kept in window.__tradefinder.__ctl[id] so
    # build_abort_script() can stop it (Cancel / Esc / a newer search).
    return (
        "(function(){"
        "var S=(window.__tradefinder=window.__tradefinder||{});var C=(S.__ctl=S.__ctl||{});"
        f"var id={json.dumps(req_id)};"
        f"if(!new RegExp({json.dumps(SITE_HOST_RX)}).test(location.hostname)){{"
        "S[id]={done:true,error:'wrong_origin',where:location.href};return 'wrong_origin';}"
        "var ctl=(typeof AbortController!=='undefined')?new AbortController():null;if(ctl)C[id]=ctl;"
        f"var o={json.dumps(opts)};if(ctl)o.signal=ctl.signal;"
        "S[id]={done:false};"
        f"fetch({json.dumps(path)},o)"
        ".then(function(r){var h={};r.headers.forEach(function(v,k){h[k.toLowerCase()]=v;});"
        "return r.text().then(function(t){delete C[id];S[id]={done:true,status:r.status,headers:h,body:t};});})"
        ".catch(function(e){delete C[id];S[id]={done:true,error:(e&&e.name==='AbortError')?'aborted':String(e)};});"
        "return 'started';})()"
    )


def build_abort_script(req_id: str) -> str:
    """JS that aborts one in-flight request and forgets it (safe if it already finished)."""
    return (
        "(function(){var S=window.__tradefinder||{};var C=S.__ctl||{};"
        f"var id={json.dumps(req_id)};var c=C[id];delete C[id];delete S[id];"
        "if(c){try{c.abort();}catch(e){}return 'aborted';}return 'gone';})()"
    )


def build_poll_script(req_id: str) -> str:
    return (
        "(function(){var S=window.__tradefinder||{};"
        f"var id={json.dumps(req_id)};var r=S[id];"
        "if(!r)return JSON.stringify({missing:true});"
        "if(!r.done)return JSON.stringify({done:false});"
        "delete S[id];return JSON.stringify(r);})()"
    )


def _as_obj(v: Any) -> Any:
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


class WebviewFetchTransport:
    """Runs fetch() in the sign-in webview. `get_window` returns the pywebview Window or None."""

    def __init__(self, get_window: Callable[[], Any], timeout: float = 30.0, poll: float = 0.25,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.get_window, self.timeout, self.poll = get_window, timeout, poll
        self.sleep, self.clock = sleep, clock

    def request(self, method: str, path: str, body: Optional[dict] = None,
                cancel: Optional[CancelToken] = None) -> HttpResponse:
        if cancel is not None:
            cancel.check()
        win = self.get_window()
        if win is None:
            raise TransportError("The Path of Exile sign-in window is not open. Click 'Sign in' first.")
        req_id = uuid.uuid4().hex
        try:
            started = _as_obj(win.evaluate_js(build_fetch_script(req_id, method, path, body)))
        except Exception as e:   # pywebview raises JavascriptException / generic errors
            raise TransportError(f"Could not run the request in the sign-in window: {e}") from e
        if started == "wrong_origin":
            raise TransportError("The sign-in window is not on pathofexile.com. "
                                 "Go back to www.pathofexile.com in that window and try again.")
        deadline = self.clock() + self.timeout
        while True:
            if cancel is not None and cancel.cancelled:
                self._abort(win, req_id)
                raise Cancelled(cancel.reason or "cancelled")
            try:
                r = _as_obj(win.evaluate_js(build_poll_script(req_id)))
            except Exception as e:
                raise TransportError(f"Lost contact with the sign-in window: {e}") from e
            if isinstance(r, dict) and r.get("missing"):
                raise TransportError("The sign-in page reloaded or navigated during the request. Try again.")
            if isinstance(r, dict) and r.get("done"):
                if r.get("error"):
                    raise TransportError(f"Browser fetch failed: {r['error']}")
                hdrs = r.get("headers") if isinstance(r.get("headers"), dict) else {}
                return HttpResponse(r.get("status", 0), hdrs, r.get("body"))
            if self.clock() > deadline:
                self._abort(win, req_id)
                raise TransportError(f"No answer from pathofexile.com after {self.timeout:.0f}s")
            if cancel is not None and self.sleep is time.sleep:
                cancel.wait(self.poll)                    # wakes up at once on cancel
            else:
                self.sleep(self.poll)

    @staticmethod
    def _abort(win: Any, req_id: str) -> None:
        try:
            win.evaluate_js(build_abort_script(req_id))
        except Exception:      # the window may be gone; nothing left to abort then
            pass


class FakeTransport:
    """Scripted transport for tests: routes (method, path-prefix) to a queue of HttpResponses."""

    def __init__(self):
        self.routes: list = []   # (method, prefix, [responses])
        self.calls: list = []

    def add(self, method: str, prefix: str, *responses: HttpResponse) -> "FakeTransport":
        self.routes.append((method.upper(), prefix, list(responses)))
        return self

    def request(self, method: str, path: str, body: Optional[dict] = None,
                cancel: Optional[CancelToken] = None) -> HttpResponse:
        self.calls.append((method.upper(), path, body))
        for m, prefix, queue in self.routes:
            if m == method.upper() and path.startswith(prefix) and queue:
                return queue.pop(0) if len(queue) > 1 else queue[0]
        raise TransportError(f"FakeTransport: no route for {method} {path}")
