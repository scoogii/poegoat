"""trade2 client: search + fetch through a Transport, with polite rate limiting."""
from __future__ import annotations

import json
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .ratelimit import (DEFAULT_DATA_INTERVAL, DEFAULT_FETCH_INTERVAL, DEFAULT_SEARCH_INTERVAL, RateLimiter,
                        RateLimitHalted)
from .transport import HttpResponse, Transport, TransportError

FETCH_BATCH = 10            # API maximum per fetch call
DEFAULT_MAX_RESULTS = 30    # polite cap per search (3 fetch calls)
HARD_MAX_RESULTS = 50


class TradeApiError(RuntimeError):
    def __init__(self, message: str, status: int = 0, kind: str = "api"):
        super().__init__(message)
        self.status, self.kind = status, kind


@dataclass
class SearchResult:
    id: str
    ids: List[str]
    total: int
    inexact: bool = False


StatusFn = Callable[[str, Optional[float]], None]   # (message, seconds_waiting or None)


def _looks_like_cloudflare(resp: HttpResponse) -> bool:
    t = (resp.text or "")[:4000].lower()
    return "cloudflare" in t or "just a moment" in t or "cf-chl" in t or resp.headers.get("cf-mitigated") == "challenge"


def _api_message(resp: HttpResponse) -> str:
    try:
        err = (resp.json() or {}).get("error") or {}
        return str(err.get("message") or "")
    except (ValueError, AttributeError):
        return ""


class TradeClient:
    def __init__(self, transport: Transport, league: str, *, status: Optional[StatusFn] = None,
                 search_limiter: Optional[RateLimiter] = None, fetch_limiter: Optional[RateLimiter] = None,
                 data_limiter: Optional[RateLimiter] = None):
        self.transport = transport
        self.league = league
        self.status = status or (lambda msg, wait=None: None)
        self.search_limiter = search_limiter or RateLimiter("search", DEFAULT_SEARCH_INTERVAL)
        self.fetch_limiter = fetch_limiter or RateLimiter("fetch", DEFAULT_FETCH_INTERVAL)
        self.data_limiter = data_limiter or RateLimiter("data", DEFAULT_DATA_INTERVAL)

    # ------------------------------------------------------------------
    def _call(self, limiter: RateLimiter, method: str, path: str, body: Optional[dict] = None) -> Any:
        while True:
            limiter.acquire(on_wait=lambda s: self.status(f"Rate limited, waiting {int(s + 0.999)}s", s))
            resp = self.transport.request(method, path, body)
            limiter.record_response(resp.status, resp.headers)
            if resp.status == 200:
                try:
                    return resp.json()
                except ValueError as e:
                    raise TradeApiError(f"Unexpected non-JSON reply from trade site: {e}", 200, "api") from e
            if resp.status == 429:
                if limiter.halted:
                    raise RateLimitHalted("The trade site keeps saying 'too many requests'. Stopped for now; "
                                          "wait a few minutes and restart the app.")
                self.status("Rate limited by the trade site, backing off", limiter.wait_time())
                continue   # acquire() above waits out Retry-After / backoff
            msg = _api_message(resp)
            if resp.status == 403 and _looks_like_cloudflare(resp):
                raise TradeApiError("Cloudflare check needed: switch to the sign-in window, complete the check, "
                                    "then search again.", 403, "cloudflare")
            if resp.status in (401, 403):
                raise TradeApiError(msg or "Not signed in (or the session expired). Sign in again in the "
                                    "sign-in window.", resp.status, "auth")
            if resp.status == 400:
                raise TradeApiError(f"The trade site rejected the query: {msg or resp.text[:200]}", 400, "query")
            if resp.status == 404:
                raise TradeApiError(f"Not found (check the league name): {msg or path}", 404, "query")
            raise TradeApiError(f"Trade site error {resp.status}: {msg or resp.text[:200]}", resp.status, "api")

    # ------------------------------------------------------------------
    def search(self, body: Dict[str, Any]) -> SearchResult:
        self.status("Searching…", None)
        path = f"/api/trade2/search/poe2/{urllib.parse.quote(self.league)}"
        data = self._call(self.search_limiter, "POST", path, body) or {}
        return SearchResult(id=str(data.get("id", "")), ids=list(data.get("result") or []),
                            total=int(data.get("total") or 0), inexact=bool(data.get("inexact")))

    def fetch(self, search: SearchResult, max_results: int = DEFAULT_MAX_RESULTS) -> List[Dict[str, Any]]:
        n = max(0, min(int(max_results), HARD_MAX_RESULTS))
        ids = search.ids[:n]
        out: List[Dict[str, Any]] = []
        for i in range(0, len(ids), FETCH_BATCH):
            batch = ids[i:i + FETCH_BATCH]
            self.status(f"Fetching listings {i + 1}–{i + len(batch)} of {len(ids)}…", None)
            path = f"/api/trade2/fetch/{','.join(batch)}?query={urllib.parse.quote(search.id)}"
            data = self._call(self.fetch_limiter, "GET", path) or {}
            out.extend(r for r in (data.get("result") or []) if r)
        return out

    def leagues(self) -> List[Dict[str, Any]]:
        data = self._call(self.data_limiter, "GET", "/api/trade2/data/leagues") or {}
        res = data.get("result") or []
        return [l for l in res if l.get("realm", "poe2") == "poe2"] or res


__all__ = ["TradeClient", "TradeApiError", "SearchResult", "RateLimitHalted", "TransportError",
           "DEFAULT_MAX_RESULTS", "FETCH_BATCH"]
