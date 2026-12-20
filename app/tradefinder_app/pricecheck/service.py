"""Price check service: keeps a PriceDB fresh and answers check(text). GUI- and OS-free."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .ninja import NinjaFetcher, PriceDB, PriceResult, download_prices, price_item
from .parser import parse_item

CACHE_MAX_AGE_S = 6 * 3600
RETRY_AFTER_FAIL_S = 120
MIN_REFRESH_MIN = 10


class PriceCheckService:
    def __init__(self, cache_path: Path, settings: Callable[[], Dict[str, Any]],
                 fetcher: Optional[NinjaFetcher] = None, history_sink: Optional[Callable[[dict], None]] = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cache_path = Path(cache_path)
        self.settings = settings
        self.fetcher = fetcher or NinjaFetcher()
        self.history_sink = history_sink
        self.sleep = sleep
        self.db = PriceDB()
        self.refreshing = False
        self.last_error = ""
        self.last_attempt = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.hotkey_state: Dict[str, Any] = {"active": False, "key": None, "message": "Not started"}
        self._load_cache()

    # -------------------------------------------------------------- cache
    def _load_cache(self) -> None:
        try:
            d = json.loads(self.cache_path.read_text(encoding="utf-8"))
            want = str(self.settings().get("pricecheck_league") or "auto").strip()
            if want.lower() not in ("", "auto") and want != d.get("league"):
                return
            if time.time() - float(d.get("updated", 0)) > CACHE_MAX_AGE_S:
                return
            db = PriceDB.load_cache(d)
            if db.loaded:
                self.db = db
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save_cache(self, db: PriceDB) -> None:
        try:
            self.cache_path.write_text(json.dumps(db.to_cache()), encoding="utf-8")
        except OSError:
            pass

    # -------------------------------------------------------------- refresh
    def refresh(self) -> bool:
        with self._lock:
            if self.refreshing:
                return False
            self.refreshing = True
        self.last_attempt = time.time()
        try:
            league = str(self.settings().get("pricecheck_league") or "auto")
            db, failed = download_prices(league, self.fetcher, self.db, sleep=self.sleep)
            if db:
                self.db = db                          # atomic swap: checks never see a half-built DB
                self.last_error = ("Some categories unavailable: " + ", ".join(failed[:6])) if failed else ""
                self._save_cache(db)
                return True
            self.last_error = f"Could not download prices for league '{league}'" + \
                              (" — " + ", ".join(failed[:4]) if failed else "")
            return False
        except Exception as e:
            self.last_error = f"Price download failed: {e}"
            return False
        finally:
            self.refreshing = False

    def start_background(self) -> None:
        def loop():
            while not self._stop.is_set():
                ok = self.refresh()
                mins = max(MIN_REFRESH_MIN, int(self.settings().get("refresh_minutes") or 30))
                self._wake.wait(mins * 60 if ok else RETRY_AFTER_FAIL_S)
                self._wake.clear()
        threading.Thread(target=loop, daemon=True, name="ninja-refresh").start()

    def refresh_soon(self) -> None:
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    # -------------------------------------------------------------- checks
    def not_loaded_result(self) -> PriceResult:
        lines = []
        if self.refreshing:
            lines.append("downloading from poe.ninja…")
        if self.last_error:
            lines.append(self.last_error)
        return PriceResult("notloaded", "Prices not loaded yet", lines)

    def check_text(self, text: str, record: bool = True) -> PriceResult:
        if not self.db.loaded:
            return self.not_loaded_result()
        if not (text or "").strip():
            return PriceResult("error", "No item text copied. Hover an item and try again.")
        item = parse_item(text)
        res = price_item(item, self.db)
        if record and self.history_sink and item.rarity:
            self.history_sink({"ts": time.time(), "item": item.name or item.base_type, "rarity": item.rarity,
                               "kind": res.kind, "title": res.title, "lines": res.lines, "ex": res.ex,
                               "stack": item.stack, "league": self.db.league})
        return res

    def status(self) -> Dict[str, Any]:
        db = self.db
        return {"loaded": db.loaded, "league": db.league, "updated": db.updated or None, "from_cache": db.from_cache,
                "ex_per_div": db.ex_per_div, "ex_per_chaos": db.ex_per_chaos, "n_exchange": len(db.exchange),
                "n_uniques": len(db.u_by_name), "refreshing": self.refreshing, "last_error": self.last_error,
                "hotkey": dict(self.hotkey_state)}
