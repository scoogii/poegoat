"""One queue for every pathofexile.com request: Trade Finder, Ask Claude, account sync, leagues.

* Requests run strictly one at a time, first come first served, so two searches (or a UI search
  and an Ask Claude tool call) can never race past the limiter together.
* Each request belongs to a policy (search / fetch / data / account) with its own PolicyLimiter,
  all owned by this one scheduler, so their state lives for the whole app session.
* Every wait is cancellable: a cancelled token leaves the queue at once, interrupts a
  rate-limit wait, and aborts an in-flight webview fetch (transport gets the token).
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .cancel import Cancelled, CancelToken
from .ratelimit import LABEL, PolicyLimiter, RateLimitHalted, Window
from .transport import HttpResponse, Transport

WaitFn = Callable[[float, str, str], None]          # (seconds_left, reason, kind)
KINDS = ("search", "fetch", "data", "account")


class TradeScheduler:
    def __init__(self, transport: Transport, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Optional[Callable[[float], None]] = None, safety: float = 0.8,
                 rules: Optional[Dict[str, Dict[str, List[Window]]]] = None,
                 min_spacing: Optional[Dict[str, float]] = None):
        self.transport = transport
        self.clock = clock
        self._sleep = sleep                          # tests: fake sleep that advances a fake clock
        self.limiters: Dict[str, PolicyLimiter] = {
            k: PolicyLimiter(k, (rules or {}).get(k), safety=safety, clock=clock,
                             min_spacing=(min_spacing or {}).get(k)) for k in KINDS}
        self._cv = threading.Condition()
        self._queue: List[object] = []
        self._busy = False
        self.waiting: Optional[Dict[str, Any]] = None    # {kind, seconds, reason} while a wait is running
        self.in_flight: Optional[str] = None
        self.sent = 0

    def limiter(self, kind: str) -> PolicyLimiter:
        return self.limiters[kind]

    # ---------------------------------------------------------------- waiting
    def _pause(self, seconds: float, token: CancelToken) -> None:
        if self._sleep is None:
            token.wait(seconds)
        else:
            self._sleep(seconds)
        token.check()

    def _take_turn(self, ticket: object, token: CancelToken) -> None:
        with self._cv:
            self._queue.append(ticket)
            try:
                while self._queue[0] is not ticket or self._busy:
                    token.check()                     # a cancelled request leaves the queue unsent
                    self._cv.wait(0.05)
                token.check()
            except Cancelled:
                self._queue.remove(ticket)
                self._cv.notify_all()
                raise
            self._busy = True

    def _release(self, ticket: object) -> None:
        with self._cv:
            self._busy = False
            if ticket in self._queue:
                self._queue.remove(ticket)
            self._cv.notify_all()

    # ---------------------------------------------------------------- the one way to call the site
    def request(self, kind: str, method: str, path: str, body: Optional[dict] = None, *,
                token: Optional[CancelToken] = None, on_wait: Optional[WaitFn] = None) -> HttpResponse:
        """Send one request when its policy allows it. Retries 429s after the server's wait.

        Raises Cancelled, RateLimitHalted or TransportError. Other statuses are returned."""
        token = token or CancelToken()
        lim = self.limiters[kind]
        ticket = object()
        self._take_turn(ticket, token)
        try:
            while True:
                lim.check_halt()
                while True:
                    wait, why = lim.wait_time()
                    if wait <= 0:
                        break
                    self.waiting = {"kind": kind, "seconds": round(wait, 1), "reason": why}
                    if on_wait:
                        on_wait(wait, why, kind)
                    self._pause(min(wait, 1.0), token)
                self.waiting = None
                token.check()
                lim.note_sent()
                self.sent += 1
                self.in_flight = kind
                try:
                    resp = self.transport.request(method, path, body, cancel=token)
                finally:
                    self.in_flight = None
                lim.update(resp.status, resp.headers)
                token.check()                         # cancelled while in flight: drop the reply
                if resp.status == 429:
                    lim.check_halt()                  # paused after repeated 429s -> RateLimitHalted
                    continue                          # wait out Retry-After / penalty, then retry
                return resp
        finally:
            self.waiting = None
            self._release(ticket)

    # ---------------------------------------------------------------- the "trade budget" for the UI
    def budget(self) -> Dict[str, Any]:
        snaps = {k: self.limiters[k].snapshot() for k in ("search", "fetch")}
        parts = []
        s = snaps["search"]
        t = s["tightest"]
        if s["level"] == "paused":
            parts.append("Searches paused")
        elif t:
            parts.append(f"Searches: {t['used']}/{t['allowed']} per {_per(t['period'])}")
        f = snaps["fetch"]
        ft = f["tightest"]
        if f["level"] in ("ok",):
            parts.append("fetches ok")
        elif f["level"] == "paused":
            parts.append("fetches paused")
        elif ft:
            parts.append(f"fetches {ft['used']}/{ft['allowed']} per {_per(ft['period'])}")
        worst = max((v["level"] for v in snaps.values()), key=_LEVELS.index)
        return {"text": " · ".join(parts), "level": worst, "policies": snaps, "waiting": self.waiting,
                "queued": max(0, len(self._queue) - (1 if self._busy else 0)), "in_flight": self.in_flight}


_LEVELS = ["ok", "busy", "full", "penalty", "paused"]


def _per(period: float) -> str:
    return f"{period:g}s" if period < 120 else f"{period / 60:g} min"


def wait_message(seconds: float, reason: str, kind: str) -> str:
    """Status line for a wait. Only penalties/429s are called 'rate limited'."""
    n = max(1, int(seconds + 0.999))
    what = {"search": "search", "fetch": "listings"}.get(kind, LABEL.get(kind, kind))
    if reason in ("retry", "penalty"):
        return f"Rate limited by the trade site, waiting {n}s"
    if reason == "window":
        return f"Pacing to stay under the trade limit: next {what} in {n}s"
    return f"Next {what} in {n}s"


__all__ = ["TradeScheduler", "Cancelled", "CancelToken", "RateLimitHalted", "wait_message"]
