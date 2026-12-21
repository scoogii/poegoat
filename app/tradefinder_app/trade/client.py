"""trade2 client: search + fetch, every request queued through the one TradeScheduler."""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from .cancel import Cancelled, CancelToken
from .ratelimit import RateLimitHalted
from .scheduler import TradeScheduler, wait_message
from .transport import HttpResponse, TransportError

FETCH_BATCH = 10            # API maximum per fetch call
FIRST_PAGE = 10             # fetched straight after a search (one fetch call)
DEFAULT_MAX_RESULTS = 20    # default cap per search: 10 now, 10 more on "Load more"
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
    def __init__(self, scheduler: TradeScheduler, league: str, *, status: Optional[StatusFn] = None,
                 token: Optional[CancelToken] = None, on_wait_reason: Optional[Callable[[str, str], None]] = None):
        self.scheduler = scheduler
        self.league = league
        self.status = status or (lambda msg, wait=None: None)
        self.token = token or CancelToken()
        self._reason = on_wait_reason or (lambda reason, kind: None)

    def _on_wait(self, seconds: float, reason: str, kind: str) -> None:
        self._reason(reason, kind)
        self.status(wait_message(seconds, reason, kind), seconds)

    # ------------------------------------------------------------------
    def _call(self, kind: str, method: str, path: str, body: Optional[dict] = None) -> Any:
        resp = self.scheduler.request(kind, method, path, body, token=self.token, on_wait=self._on_wait)
        if resp.status == 200:
            try:
                return resp.json()
            except ValueError as e:
                raise TradeApiError(f"Unexpected non-JSON reply from trade site: {e}", 200, "api") from e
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
        data = self._call("search", "POST", path, body) or {}
        return SearchResult(id=str(data.get("id", "")), ids=list(data.get("result") or []),
                            total=int(data.get("total") or 0), inexact=bool(data.get("inexact")))

    def fetch_batch(self, search_id: str, ids: List[str]) -> List[Dict[str, Any]]:
        """One fetch call (≤ 10 ids)."""
        if not ids:
            return []
        if len(ids) > FETCH_BATCH:
            raise ValueError("at most 10 ids per fetch")
        path = f"/api/trade2/fetch/{','.join(ids)}?query={urllib.parse.quote(search_id)}"
        data = self._call("fetch", "GET", path) or {}
        return [r for r in (data.get("result") or []) if r]

    def fetch(self, search: SearchResult, max_results: int = FIRST_PAGE) -> List[Dict[str, Any]]:
        n = max(0, min(int(max_results), HARD_MAX_RESULTS))
        ids = search.ids[:n]
        out: List[Dict[str, Any]] = []
        for i in range(0, len(ids), FETCH_BATCH):
            batch = ids[i:i + FETCH_BATCH]
            self.status(f"Fetching listings {i + 1}–{i + len(batch)}…", None)
            out.extend(self.fetch_batch(search.id, batch))
        return out

    def leagues(self) -> List[Dict[str, Any]]:
        data = self._call("data", "GET", "/api/trade2/data/leagues") or {}
        res = data.get("result") or []
        return [l for l in res if l.get("realm", "poe2") == "poe2"] or res


__all__ = ["TradeClient", "TradeApiError", "SearchResult", "RateLimitHalted", "TransportError", "Cancelled",
           "DEFAULT_MAX_RESULTS", "FETCH_BATCH", "FIRST_PAGE"]
