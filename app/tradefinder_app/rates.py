"""Currency rates (divine / chaos -> exalted): ONE source for the budget filter, the scorer's price
efficiency, the price display and the Ask Claude tools.

Order: manual override (only while "Override" is ticked in Settings) -> live poe.ninja rates the
price check already downloads (core.rates; refreshed with prices) -> the last live rates we saw
(kept in settings as `last_rates`) -> built-in defaults.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

DEFAULTS = {"divine": 100.0, "chaos": 0.1}     # placeholders, only until poe.ninja answered once


class CurrencyRates:
    def __init__(self, get_settings: Callable[[], Dict[str, Any]], set_settings: Callable[[Dict[str, Any]], Any],
                 prices: Any = None):
        self.get_settings, self.set_settings, self.prices = get_settings, set_settings, prices

    def _live(self) -> Optional[Dict[str, Any]]:
        db = getattr(self.prices, "db", None)
        if db is None or not getattr(db, "loaded", False):
            return None
        div, chaos = float(db.ex_per_div or 0), float(db.ex_per_chaos or 0)
        if div <= 0 or chaos <= 0:
            return None
        return {"divine": div, "chaos": chaos, "updated": float(db.updated or time.time()),
                "source": "cache" if getattr(db, "from_cache", False) else "poe.ninja", "league": db.league}

    def get(self) -> Dict[str, Any]:
        s = self.get_settings()
        live = self._live()
        if live:
            last = s.get("last_rates") or {}
            if (last.get("divine"), last.get("chaos"), last.get("updated")) != (live["divine"], live["chaos"], live["updated"]):
                self.set_settings({"last_rates": {k: live[k] for k in ("divine", "chaos", "updated", "league")}})
            auto = live
        elif (s.get("last_rates") or {}).get("divine"):
            lr = s["last_rates"]
            auto = {"divine": float(lr["divine"]), "chaos": float(lr.get("chaos") or DEFAULTS["chaos"]),
                    "updated": lr.get("updated"), "source": "cache", "league": lr.get("league")}
        else:
            auto = {**DEFAULTS, "updated": None, "source": "default", "league": None}
        out = {"auto": dict(auto), "override": bool(s.get("rates_override"))}
        if out["override"]:
            out.update({"divine": float(s.get("divine_to_ex") or auto["divine"]),
                        "chaos": float(s.get("chaos_to_ex") or auto["chaos"]), "source": "override",
                        "updated": None})
        else:
            out.update({"divine": auto["divine"], "chaos": auto["chaos"], "source": auto["source"],
                        "updated": auto["updated"]})
        return out

    def table(self) -> Dict[str, float]:
        g = self.get()
        return {"exalted": 1.0, "divine": g["divine"], "chaos": g["chaos"]}
