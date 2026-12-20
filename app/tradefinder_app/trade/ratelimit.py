"""Header-driven, conservative rate limiting for trade2 (DESIGN.md §3.2).

Server headers (GGG developer docs):
  X-Rate-Limit-Policy:  trade-search-request-limit
  X-Rate-Limit-Rules:   Ip,Account
  X-Rate-Limit-Ip:      8:10:60,15:60:120        hits:period_s:restriction_s, ...
  X-Rate-Limit-Ip-State: 1:10:0,1:60:0           current_hits:period_s:active_restriction_s, ...
  Retry-After:          60                        (on 429)

Policy: never go faster than `min_interval` (default: one request every few seconds),
never use the last slot of any window, honour Retry-After / active restrictions, back off
exponentially on repeated 429s and stop for the session after `max_consecutive_429`.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional

DEFAULT_SEARCH_INTERVAL = 6.0
DEFAULT_FETCH_INTERVAL = 4.0
DEFAULT_DATA_INTERVAL = 10.0
MAX_BACKOFF = 300.0


@dataclass(frozen=True)
class Window:
    max_hits: int
    period: float
    restriction: float


@dataclass(frozen=True)
class WindowState:
    hits: int
    period: float
    active_restriction: float


@dataclass
class RateLimitInfo:
    policy: Optional[str] = None
    rules: Dict[str, List[Window]] = field(default_factory=dict)
    states: Dict[str, List[WindowState]] = field(default_factory=dict)
    retry_after: Optional[float] = None

    @property
    def active_restriction(self) -> float:
        return max([s.active_restriction for ss in self.states.values() for s in ss] or [0.0])


def _lower(headers: Mapping[str, str]) -> Dict[str, str]:
    return {str(k).lower(): str(v) for k, v in (headers or {}).items()}


def _triples(value: str) -> List[tuple]:
    out = []
    for part in (value or "").split(","):
        bits = part.strip().split(":")
        if len(bits) != 3:
            continue
        try:
            out.append(tuple(float(b) for b in bits))
        except ValueError:
            continue
    return out


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    try:
        v = float(str(value).strip())
        return v if v >= 0 else None
    except ValueError:
        return None   # HTTP-date form: not used by GGG; ignore and fall back to backoff


def parse_rate_limit_headers(headers: Mapping[str, str]) -> RateLimitInfo:
    h = _lower(headers)
    info = RateLimitInfo(policy=h.get("x-rate-limit-policy"), retry_after=parse_retry_after(h.get("retry-after")))
    rules = [r.strip() for r in h.get("x-rate-limit-rules", "").split(",") if r.strip()]
    for rule in rules:
        key = rule.lower()
        info.rules[rule] = [Window(int(a), b, c) for a, b, c in _triples(h.get(f"x-rate-limit-{key}", ""))]
        info.states[rule] = [WindowState(int(a), b, c) for a, b, c in _triples(h.get(f"x-rate-limit-{key}-state", ""))]
    return info


class RateLimitHalted(RuntimeError):
    """Too many 429s in a row; we stop sending requests for this session."""


class RateLimiter:
    def __init__(self, name: str, min_interval: float, *, safety_margin: int = 1, max_consecutive_429: int = 3,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.name = name
        self.min_interval = float(min_interval)
        self.safety_margin = safety_margin
        self.max_consecutive_429 = max_consecutive_429
        self.clock, self.sleep = clock, sleep
        self.last_request: Optional[float] = None
        self.blocked_until = 0.0
        self.interval = self.min_interval
        self.consecutive_429 = 0
        self.halted = False
        self.last_info: Optional[RateLimitInfo] = None

    # -- decisions ---------------------------------------------------------
    def wait_time(self) -> float:
        now = self.clock()
        waits = [self.blocked_until - now]
        if self.last_request is not None:
            waits.append(self.last_request + self.interval - now)
        return max(0.0, *waits)

    def acquire(self, on_wait: Optional[Callable[[float], None]] = None) -> None:
        """Block until a request may be sent. Calls on_wait(seconds_left) about once a second."""
        if self.halted:
            raise RateLimitHalted(f"{self.name}: stopped after {self.consecutive_429} rate-limit errors in a row")
        while True:
            w = self.wait_time()
            if w <= 0:
                break
            if on_wait:
                on_wait(w)
            self.sleep(min(1.0, w))
        self.last_request = self.clock()

    # -- feedback ----------------------------------------------------------
    def record_response(self, status: int, headers: Mapping[str, str]) -> RateLimitInfo:
        now = self.clock()
        info = parse_rate_limit_headers(headers)
        self.last_info = info
        block = 0.0

        # Pace: never faster than the tightest server window allows (period / hits), nor min_interval.
        tight = [w.period / max(1, w.max_hits - self.safety_margin) for ws in info.rules.values() for w in ws
                 if w.max_hits > 0]
        self.interval = max([self.min_interval] + tight)

        # Don't use the last slot of any window: wait out the window instead.
        for rule, states in info.states.items():
            limits = info.rules.get(rule, [])
            for st in states:
                lim = next((w for w in limits if w.period == st.period), None)
                if lim and st.hits >= lim.max_hits - self.safety_margin:
                    block = max(block, st.period)
        block = max(block, info.active_restriction)

        if status == 429:
            self.consecutive_429 += 1
            backoff = min(MAX_BACKOFF, 10.0 * (2 ** (self.consecutive_429 - 1)))
            block = max(block, info.retry_after or 0.0, backoff)
            if self.consecutive_429 >= self.max_consecutive_429:
                self.halted = True
        else:
            if info.retry_after:
                block = max(block, info.retry_after)
            if 200 <= status < 300:
                self.consecutive_429 = 0
        if block > 0:
            self.blocked_until = max(self.blocked_until, now + math.ceil(block))
        return info

    def reset_halt(self) -> None:
        self.halted = False
        self.consecutive_429 = 0
