"""Header-driven, *proactive* rate limiting for trade2 (DESIGN.md §3.2).

Server headers (GGG developer docs), sent on every reply:
  X-Rate-Limit-Policy:   trade-search-request-limit         (or trade-fetch-request-limit, ...)
  X-Rate-Limit-Rules:    Ip,Account
  X-Rate-Limit-Ip:       5:10:60,15:60:300                   hits:period_s:penalty_s per window
  X-Rate-Limit-Ip-State: 1:10:0,1:60:0                       current_hits:period_s:active_penalty_s
  Retry-After:           60                                  (on 429)

How `PolicyLimiter` paces (one per policy: search, fetch, data, account):
  * It remembers when it sent each request and counts hits per window itself, so it can wait
    BEFORE a window fills up instead of finding out from a 429.
  * Each window may only be used up to `safety` (default 80%) of its max hits, at least 1.
  * The server's -State header is the truth: if the server counts more hits than we do (another
    tab, a restart, Ask Claude...), the extra hits are added and expire one period later.
  * Active penalties, Retry-After and 429 backoff block the policy until they run out.
  * Three 429s in a row pause the policy for at least 5 minutes (RateLimitHalted).
Before the first reply the limits are unknown, so conservative guesses (DEFAULT_RULES) apply.
"""
from __future__ import annotations

import copy
import math
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, List, Mapping, Optional, Tuple

from .. import applog

MAX_BACKOFF = 300.0
HALT_PAUSE = 300.0
SAFETY = 0.8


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
    """Too many 429s in a row; this policy is paused for a few minutes."""


# Guesses until the first reply tells us the real numbers (community-reported PoE2 values, ❓).
DEFAULT_RULES: Dict[str, Dict[str, List[Window]]] = {
    "search": {"Ip": [Window(5, 10, 60), Window(15, 60, 300), Window(30, 300, 1800)]},
    "fetch": {"Ip": [Window(12, 4, 60), Window(16, 12, 300)]},
    "data": {"Ip": [Window(5, 10, 60)]},
    "account": {"Ip": [Window(3, 10, 60)]},
}
# Minimum gap between two requests of a policy, on top of the windows (a human pace).
MIN_SPACING = {"search": 1.0, "fetch": 0.5, "data": 1.0, "account": 2.0}
LABEL = {"search": "searches", "fetch": "fetches", "data": "data", "account": "account"}


def _period(p: float) -> str:
    return f"{p:g}s" if p < 120 else f"{p / 60:g} min"


class PolicyLimiter:
    """Paces one rate-limit policy. Not thread-safe on its own: TradeScheduler serialises calls."""

    def __init__(self, kind: str, rules: Optional[Dict[str, List[Window]]] = None, *, safety: float = SAFETY,
                 min_spacing: Optional[float] = None, max_consecutive_429: int = 3,
                 clock: Callable[[], float] = time.monotonic):
        self.kind = kind
        self.policy: Optional[str] = None
        self.rules: Dict[str, List[Window]] = copy.deepcopy(rules if rules is not None else DEFAULT_RULES.get(kind, {}))
        self.from_server = False
        self.safety = safety
        self.min_spacing = MIN_SPACING.get(kind, 1.0) if min_spacing is None else float(min_spacing)
        self.max_consecutive_429 = max_consecutive_429
        self.clock = clock
        self.sent: Deque[float] = deque(maxlen=512)
        self.extra: Dict[Tuple[str, float], List[float]] = {}   # server-counted hits we didn't make: expiry times
        self.blocked_until = 0.0
        self.block_reason = ""
        self.consecutive_429 = 0
        self.halted_until = 0.0
        self.server_state: Dict[str, List[WindowState]] = {}
        self._level = "ok"

    # ---------------------------------------------------------------- counting
    def allowed(self, w: Window) -> int:
        return max(1, int(math.floor(w.max_hits * self.safety + 1e-9)))

    def _expiries(self, rule: str, w: Window, now: float) -> List[float]:
        ex = [t + w.period for t in self.sent if t + w.period > now]
        ex += [e for e in self.extra.get((rule, w.period), []) if e > now]
        return sorted(ex)

    def used(self, rule: str, w: Window, now: Optional[float] = None) -> int:
        return len(self._expiries(rule, w, self.clock() if now is None else now))

    @property
    def halted(self) -> bool:
        return self.clock() < self.halted_until

    # ---------------------------------------------------------------- decisions
    def wait_time(self, now: Optional[float] = None) -> Tuple[float, str]:
        """(seconds to wait before the next request, reason). reason: '', pace, window, penalty, retry."""
        now = self.clock() if now is None else now
        best, why = 0.0, ""
        if self.blocked_until > now:
            best, why = self.blocked_until - now, self.block_reason or "penalty"
        for rule, windows in self.rules.items():
            for w in windows:
                ex = self._expiries(rule, w, now)
                over = len(ex) - self.allowed(w) + 1
                if over > 0 and ex[over - 1] - now > best:
                    best, why = ex[over - 1] - now, "window"
        if self.sent and self.sent[-1] + self.min_spacing - now > best:
            best, why = self.sent[-1] + self.min_spacing - now, "pace"
        return max(0.0, best), why if best > 0 else ""

    def check_halt(self) -> None:
        left = self.halted_until - self.clock()
        if left > 0:
            raise RateLimitHalted(f"The trade site said 'too many requests' {self.consecutive_429} times in a row, "
                                  f"so PoeGoat paused {LABEL.get(self.kind, self.kind)} for "
                                  f"{math.ceil(left / 60)} min to protect your account. Try again after that.")

    def note_sent(self, now: Optional[float] = None) -> None:
        self.sent.append(self.clock() if now is None else now)

    # ---------------------------------------------------------------- feedback
    def update(self, status: int, headers: Mapping[str, str], now: Optional[float] = None) -> RateLimitInfo:
        now = self.clock() if now is None else now
        info = parse_rate_limit_headers(headers)
        if info.policy:
            self.policy = info.policy
        if info.rules and any(info.rules.values()):
            changed = info.rules != self.rules or not self.from_server
            self.rules = {r: ws for r, ws in info.rules.items() if ws}
            self.from_server = True
            if changed:
                applog.log.info("rate limit %s: server rules %s %s", self.kind, self.policy or "?",
                                self._fmt_rules())
        # Reconcile with the server's own count (it is the truth).
        self.server_state = info.states
        for rule, states in info.states.items():
            for st in states:
                w = next((x for x in self.rules.get(rule, []) if x.period == st.period), None)
                if w is None:
                    continue
                have = self.used(rule, w, now)
                if st.hits > have:
                    lst = [e for e in self.extra.get((rule, w.period), []) if e > now]
                    lst += [now + w.period] * (st.hits - have)
                    self.extra[(rule, w.period)] = lst
        block, reason = 0.0, ""
        if info.active_restriction > 0:
            block, reason = info.active_restriction, "penalty"
        if status == 429:
            self.consecutive_429 += 1
            told = max(info.retry_after or 0.0, info.active_restriction)
            backoff = min(MAX_BACKOFF, 10.0 * (2 ** (self.consecutive_429 - 1)))
            # Honour Retry-After/penalty; without either (or when it keeps happening) back off exponentially.
            wait = told if told and self.consecutive_429 == 1 else max(told, backoff)
            block, reason = max(block, wait), "retry"
            applog.log.info("rate limit %s: 429 #%d, waiting %ss (retry-after %s, penalty %ss)", self.kind,
                            self.consecutive_429, math.ceil(wait), info.retry_after, info.active_restriction)
            if self.consecutive_429 >= self.max_consecutive_429:
                self.halted_until = now + max(HALT_PAUSE, wait)
                applog.log.info("rate limit %s: paused for %ss after %d 429s in a row", self.kind,
                                math.ceil(self.halted_until - now), self.consecutive_429)
        else:
            if info.retry_after:
                block, reason = max(block, info.retry_after), "retry"
            if 200 <= status < 300:
                self.consecutive_429 = 0
                self.halted_until = 0.0
        if block > 0 and now + block > self.blocked_until:
            self.blocked_until, self.block_reason = now + math.ceil(block), reason
        self._log_transition(now)
        return info

    def reset_halt(self) -> None:
        self.halted_until = 0.0
        self.consecutive_429 = 0

    # ---------------------------------------------------------------- reporting
    def _fmt_rules(self) -> str:
        return "; ".join(f"{r}: " + ", ".join(f"{w.max_hits}/{_period(w.period)}" for w in ws)
                         for r, ws in self.rules.items())

    def windows(self, now: Optional[float] = None) -> List[Dict[str, object]]:
        now = self.clock() if now is None else now
        out = []
        for rule, ws in self.rules.items():
            for w in ws:
                out.append({"rule": rule, "period": w.period, "max": w.max_hits, "allowed": self.allowed(w),
                            "used": self.used(rule, w, now)})
        return out

    def level(self, now: Optional[float] = None) -> str:
        """ok | busy (a window ≥ half used) | full (must wait for a window) | penalty | paused."""
        now = self.clock() if now is None else now
        if now < self.halted_until:
            return "paused"
        if self.blocked_until > now:
            return "penalty"
        ws = self.windows(now)
        if any(w["used"] >= w["allowed"] for w in ws):
            return "full"
        if any(w["used"] * 2 >= w["allowed"] and w["used"] > 0 for w in ws):
            return "busy"
        return "ok"

    def _log_transition(self, now: float) -> None:
        lvl = self.level(now)
        if lvl != self._level:
            used = ", ".join(f"{w['rule']} {w['used']}/{w['allowed']} per {_period(float(w['period']))}"
                             for w in self.windows(now))
            applog.log.info("rate limit %s: %s -> %s (%s)", self.kind, self._level, lvl, used or "no rules")
            self._level = lvl

    def snapshot(self, now: Optional[float] = None) -> Dict[str, object]:
        now = self.clock() if now is None else now
        ws = self.windows(now)
        tight = max(ws, key=lambda w: (w["used"] / w["allowed"], -w["period"]), default=None)
        wait, why = self.wait_time(now)
        return {"kind": self.kind, "policy": self.policy, "level": self.level(now), "known": self.from_server,
                "windows": ws, "tightest": tight, "wait_s": round(wait, 1), "wait_reason": why,
                "consecutive_429": self.consecutive_429}
