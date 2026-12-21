"""Cancellation shared by the scheduler, the transports and the service (one token per search)."""
from __future__ import annotations

import threading
from typing import Callable, List, Optional


class Cancelled(Exception):
    """The user cancelled (Cancel button, Esc, a newer search, or Ask Claude's Stop)."""


class CancelToken:
    """A thread-safe "stop now" flag. Can wrap an existing threading.Event (Ask Claude's stop flag)."""

    def __init__(self, event: Optional[threading.Event] = None):
        self._ev = event or threading.Event()
        self._lock = threading.Lock()
        self._callbacks: List[Callable[[], None]] = []
        self.reason = ""

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()

    def cancel(self, reason: str = "cancelled") -> None:
        with self._lock:
            if self._ev.is_set():
                return
            self.reason = reason
            self._ev.set()
            cbs, self._callbacks = self._callbacks, []
        for cb in cbs:
            try:
                cb()
            except Exception:       # a callback (e.g. aborting a webview fetch) must never break cancel()
                pass

    def on_cancel(self, cb: Callable[[], None]) -> None:
        with self._lock:
            if not self._ev.is_set():
                self._callbacks.append(cb)
                return
        cb()

    def wait(self, seconds: float) -> bool:
        """Sleep up to `seconds`; returns True at once when cancelled."""
        return self._ev.wait(max(0.0, seconds))

    def check(self) -> None:
        if self._ev.is_set():
            raise Cancelled(self.reason or "cancelled")

