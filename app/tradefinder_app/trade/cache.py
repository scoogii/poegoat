"""5-minute in-memory cache: search ids per query and fetched listings per listing id.

The same query again, "Load more" after a page-back, or a recent search re-run within the TTL
costs no trade requests at all.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_TTL = 300.0


class SearchCache:
    def __init__(self, ttl: float = DEFAULT_TTL, clock: Callable[[], float] = time.monotonic):
        self.ttl = float(ttl)
        self.clock = clock
        self._lock = threading.Lock()
        self._searches: Dict[str, Tuple[float, Any]] = {}
        self._listings: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    def _fresh(self, at: float) -> bool:
        return self.ttl > 0 and self.clock() - at < self.ttl

    def get_search(self, qhash: str) -> Optional[Any]:
        with self._lock:
            hit = self._searches.get(qhash)
            if hit and self._fresh(hit[0]):
                return hit[1]
            self._searches.pop(qhash, None)
            return None

    def search_age(self, qhash: str) -> Optional[float]:
        with self._lock:
            hit = self._searches.get(qhash)
            return self.clock() - hit[0] if hit and self._fresh(hit[0]) else None

    def put_search(self, qhash: str, result: Any) -> None:
        with self._lock:
            self._searches[qhash] = (self.clock(), result)

    def get_listings(self, ids: List[str]) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
        """(found by id, missing ids in order)."""
        found: Dict[str, Dict[str, Any]] = {}
        missing: List[str] = []
        with self._lock:
            for i in ids:
                hit = self._listings.get(i)
                if hit and self._fresh(hit[0]):
                    found[i] = hit[1]
                else:
                    self._listings.pop(i, None)
                    missing.append(i)
        return found, missing

    def put_listings(self, listings: List[Dict[str, Any]]) -> None:
        now = self.clock()
        with self._lock:
            for l in listings:
                if isinstance(l, dict) and l.get("id"):
                    self._listings[str(l["id"])] = (now, l)
            if len(self._listings) > 2000:                     # keep memory bounded
                for k, _ in sorted(self._listings.items(), key=lambda kv: kv[1][0])[:500]:
                    self._listings.pop(k, None)

    def clear(self) -> None:
        with self._lock:
            self._searches.clear()
            self._listings.clear()
