"""poe.ninja PoE2 prices: same endpoints and parsing as PoE2PriceCheck.ahk.

  GET {API}/economy/leagues                                     -> [{id, name}, ...] (first = current)
  GET {API}/economy/exchange/current/overview?league=&type=T    -> currency-like, by name
  GET {API}/economy/stash/current/item/overview?league=&type=T  -> uniques, by name + base
Divine is the primary currency in both; values are converted to exalted via core.rates.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from .parser import ParsedItem

NINJA_API = "https://poe.ninja/poe2/api"
USER_AGENT = "PoeGoat/0.2 (personal PoE2 price overlay; python urllib)"
FALLBACK_LEAGUE = "Conquerors of Wraeclast"
EXCHANGE_TYPES = ["Currency", "Fragments", "Abyss", "UncutGems", "LineageSupportGems", "Essences", "SoulCores",
                  "Idols", "Runes", "Ritual", "Expedition", "Delirium", "Breach", "Verisium", "Forgemarks",
                  "Talismans"]
UNIQUE_TYPES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks", "UniqueCharms",
                "UniqueJewels", "UniqueSanctumRelics", "UniqueTablets"]
GEAR_CLASS_RX = re.compile(
    r"Bows|Crossbows|Wands|Staves|Quarterstaves|Sceptres|Maces|Swords|Axes|Daggers|Claws|Spears|Flails|Talismans|"
    r"Foci|Shields|Bucklers|Targes|Helmets|Gloves|Boots|Body Armours|Rings|Amulets|Belts|Quivers|Jewels|Charms|"
    r"Flasks|Waystones|Tablet|Relics|Traps", re.I)


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u2019", "'")).strip().lower()


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


@dataclass
class PriceDB:
    league: str = ""
    updated: float = 0.0
    loaded: bool = False
    from_cache: bool = False
    ex_per_div: float = 0.0
    ex_per_chaos: float = 0.0
    exchange: Dict[str, dict] = field(default_factory=dict)
    u_by_name: Dict[str, dict] = field(default_factory=dict)
    u_by_name_base: Dict[str, dict] = field(default_factory=dict)
    u_by_base: Dict[str, Dict[str, dict]] = field(default_factory=dict)
    rows: List[list] = field(default_factory=list)   # raw rows for the cache file

    # -- building ---------------------------------------------------------
    def add_exchange(self, name: str, ex: float, vol: float, cat: str) -> None:
        self.rows.append(["X", name, "", ex, vol, cat, False])
        k = norm(name)
        if not k or ex <= 0:
            return
        if k in self.exchange and self.exchange[k]["vol"] >= vol:
            return
        self.exchange[k] = {"name": name, "ex": ex, "vol": vol, "cat": cat}

    def add_unique(self, name: str, base: str, ex: float, listings: float, corrupted: bool, cat: str) -> None:
        self.rows.append(["U", name, base, ex, listings, cat, corrupted])
        k = norm(name)
        if not k or ex <= 0:
            return
        e = {"name": name, "base": base, "ex": ex, "count": listings, "corrupted": corrupted, "cat": cat}
        _upsert(self.u_by_name, k, e)
        if base:
            _upsert(self.u_by_name_base, k + "|" + norm(base), e)
            _upsert(self.u_by_base.setdefault(norm(base), {}), k, e)

    # -- lookups ------------------------------------------------------------
    def find_exchange(self, name: str) -> Optional[dict]:
        return self.exchange.get(norm(name)) if norm(name) else None

    def find_unique(self, name: str, base: str) -> Optional[dict]:
        k = norm(name)
        if not k:
            return None
        return self.u_by_name_base.get(k + "|" + norm(base)) or self.u_by_name.get(k)

    # -- cache file (JSON in the app data folder) -------------------------------
    def to_cache(self) -> dict:
        return {"v": 1, "league": self.league, "updated": self.updated, "ex_per_div": self.ex_per_div,
                "ex_per_chaos": self.ex_per_chaos, "rows": self.rows}

    @classmethod
    def load_cache(cls, d: dict) -> "PriceDB":
        db = cls(league=d["league"], updated=d["updated"], ex_per_div=d["ex_per_div"], ex_per_chaos=d["ex_per_chaos"])
        for kind, name, base, ex, vol, cat, corrupted in d.get("rows", []):
            if kind == "X":
                db.add_exchange(name, ex, vol, cat)
            else:
                db.add_unique(name, base, ex, vol, corrupted, cat)
        db.loaded = db.ex_per_div > 0 and db.ex_per_chaos > 0 and bool(db.exchange or db.u_by_name)
        db.from_cache = True
        return db


def _upsert(m: Dict[str, dict], k: str, e: dict) -> None:
    """Prefer non-corrupted, then the entry with the most listings."""
    old = m.get(k)
    if old is None or (old["corrupted"] and not e["corrupted"]) or \
            (old["corrupted"] == e["corrupted"] and e["count"] > old["count"]):
        m[k] = e


def units_per_primary(core: dict, cur: str) -> float:
    primary = str(core.get("primary", "divine")).lower()
    if cur == primary:
        return 1.0
    rates = core.get("rates")
    r = _num(rates.get(cur)) if isinstance(rates, dict) else None
    return r if r and r > 0 else 0.0


def update_rates(db: PriceDB, core: dict) -> None:
    ex_pp, div_pp, chaos_pp = (units_per_primary(core, c) for c in ("exalted", "divine", "chaos"))
    if not db.ex_per_div and ex_pp > 0 and div_pp > 0:
        db.ex_per_div = ex_pp / div_pp
    if not db.ex_per_chaos and ex_pp > 0 and chaos_pp > 0:
        db.ex_per_chaos = ex_pp / chaos_pp


def ingest_exchange(db: PriceDB, j: Any, cat: str) -> int:
    if not isinstance(j, dict):
        raise ValueError("unexpected JSON")
    core = j.get("core") if isinstance(j.get("core"), dict) else {}
    ex_pp = units_per_primary(core, "exalted")
    if not ex_pp > 0:
        raise ValueError("no exalted rate")
    update_rates(db, core)
    names: Dict[str, str] = {}
    for src in (core, j):
        for it in src.get("items") or []:
            if isinstance(it, dict) and str(it.get("id", "")):
                names[str(it["id"])] = it.get("name", "")
    count, seen = 0, set()
    for line in j.get("lines") or []:
        if not isinstance(line, dict):
            continue
        i, v = str(line.get("id", "")), _num(line.get("primaryValue"))
        if not i or v is None or v <= 0 or not names.get(i):
            continue
        db.add_exchange(names[i], v * ex_pp, _num(line.get("volumePrimaryValue")) or 0.0, cat)
        seen.add(i)
        count += 1
    for it in core.get("items") or []:     # core currencies may not have their own line
        if not isinstance(it, dict):
            continue
        i = str(it.get("id", ""))
        upp = units_per_primary(core, i)
        if i and i not in seen and upp > 0:
            db.add_exchange(it.get("name", ""), ex_pp / upp, 0.0, cat)
    return count


def ingest_uniques(db: PriceDB, j: Any, cat: str) -> int:
    if not isinstance(j, dict):
        raise ValueError("unexpected JSON")
    core = j.get("core") if isinstance(j.get("core"), dict) else {}
    ex_pp = units_per_primary(core, "exalted")
    if not ex_pp > 0:
        if db.ex_per_div > 0 and str(core.get("primary", "divine")).lower() == "divine":
            ex_pp = db.ex_per_div
        else:
            raise ValueError("no exalted rate")
    update_rates(db, core)
    count = 0
    for line in j.get("lines") or []:
        if not isinstance(line, dict):
            continue
        name, v = line.get("name", ""), _num(line.get("primaryValue"))
        if not name or v is None or v <= 0:
            continue
        db.add_unique(name, line.get("baseType", "") or "", v * ex_pp, _num(line.get("listingCount")) or 0.0,
                      line.get("corrupted") is True, cat)
        count += 1
    return count


# ---------------------------------------------------------------------------
# HTTP with ETag caching
# ---------------------------------------------------------------------------
class NinjaFetcher:
    """GET with If-None-Match; a 304 reuses the previous body. `opener` is injectable for tests."""

    def __init__(self, opener: Optional[Callable[[urllib.request.Request, float], Any]] = None):
        self.etags: Dict[str, str] = {}
        self.raw: Dict[str, str] = {}
        self.opener = opener or (lambda req, timeout: urllib.request.urlopen(req, timeout=timeout))

    def forget(self) -> None:
        self.etags.clear()
        self.raw.clear()

    def get(self, url: str) -> Tuple[Any, Optional[str]]:
        """Returns (status, body or None)."""
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        if url in self.etags and url in self.raw:
            req.add_header("If-None-Match", self.etags[url])
        try:
            with self.opener(req, 30) as resp:
                status = getattr(resp, "status", 200)
                body = resp.read().decode("utf-8")
                etag = resp.headers.get("ETag") if getattr(resp, "headers", None) else None
        except urllib.error.HTTPError as e:
            if e.code == 304 and url in self.raw:
                return 304, self.raw[url]
            return e.code, None
        except Exception as e:  # network error / timeout
            return f"network error: {e.__class__.__name__}", None
        if status == 304 and url in self.raw:
            return 304, self.raw[url]
        if status != 200 or not body:
            return status, None
        if etag:
            self.etags[url], self.raw[url] = etag, body
        return status, body


def resolve_league(setting: str, fetcher: NinjaFetcher) -> str:
    want = (setting or "").strip()
    is_auto = want.lower() in ("", "auto")
    status, body = fetcher.get(f"{NINJA_API}/economy/leagues")
    lst: Any = None
    if body:
        try:
            lst = json.loads(body)
            if isinstance(lst, dict):
                lst = lst.get("leagues", lst.get("economyLeagues"))
        except ValueError:
            lst = None
    if isinstance(lst, list) and lst:
        if is_auto:
            if isinstance(lst[0], dict) and lst[0].get("id"):
                return lst[0]["id"]
        else:
            for lg in lst:
                if isinstance(lg, dict) and want.lower() in (str(lg.get("id", "")).lower(), str(lg.get("name", "")).lower()):
                    return lg.get("id", want)
    return FALLBACK_LEAGUE if is_auto else want


def download_prices(league_setting: str, fetcher: NinjaFetcher, previous: Optional[PriceDB] = None,
                    sleep: Callable[[float], None] = time.sleep) -> Tuple[Optional[PriceDB], List[str]]:
    """Returns (db or None, problems). Polite: 250 ms between calls."""
    league = resolve_league(league_setting, fetcher)
    if previous and previous.loaded and previous.league != league:
        fetcher.forget()
    db = PriceDB(league=league)
    ok, failed = 0, []
    q = "?league=" + urllib.parse.quote(league, safe="") + "&type="
    for path, types, ingest in (("/economy/exchange/current/overview", EXCHANGE_TYPES, ingest_exchange),
                                ("/economy/stash/current/item/overview", UNIQUE_TYPES, ingest_uniques)):
        for cat in types:
            status, body = fetcher.get(NINJA_API + path + q + cat)
            if body is None:
                failed.append(f"{cat} ({status})")
            else:
                try:
                    ingest(db, json.loads(body), cat)
                    ok += 1
                except ValueError as e:
                    failed.append(f"{cat} ({e})")
            sleep(0.25)
    if ok > 0 and db.ex_per_div > 0 and db.ex_per_chaos > 0:
        db.loaded, db.updated = True, time.time()
        return db, failed
    return None, failed


# ---------------------------------------------------------------------------
# Formatting (same rules as the AHK tooltip)
# ---------------------------------------------------------------------------
def format_num(n: float) -> str:
    if n >= 100:
        s = f"{round(n):d}"
    elif n >= 10:
        s = f"{n:.1f}"
    elif n >= 0.01:
        s = f"{n:.2f}"
    elif n > 0:
        return "<0.01"
    else:
        return "0"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    ip, _, fp = s.partition(".")
    ip = f"{int(ip):,}"
    return ip + ("." + fp if fp else "")


@dataclass
class PriceResult:
    kind: str                    # unique | unid | exchange | gear | gem | none | error | notloaded
    title: str
    lines: List[str] = field(default_factory=list)
    footer: str = ""
    ex: Optional[float] = None   # value of one item in exalted (for history)

    @property
    def text(self) -> str:
        return "\n".join([self.title] + self.lines + ([self.footer] if self.footer else []))

    def to_dict(self) -> dict:
        return {"kind": self.kind, "title": self.title, "lines": self.lines, "footer": self.footer, "ex": self.ex,
                "text": self.text}


def price_line(db: PriceDB, ex: float) -> str:
    if db.ex_per_div > 0 and db.ex_per_chaos > 0:
        return f"{format_num(ex / db.ex_per_div)} div | {format_num(ex / db.ex_per_chaos)} chaos | {format_num(ex)} ex"
    return f"{format_num(ex)} ex"


def footer(db: PriceDB, now: Optional[float] = None) -> str:
    age = ""
    if db.updated:
        mins = int(((now or time.time()) - db.updated) // 60)
        age = "just now" if mins < 1 else f"{mins} min ago"
    return f"poe.ninja · {db.league} · {age}" + (" (cached)" if db.from_cache else "")


def price_item(item: ParsedItem, db: PriceDB, now: Optional[float] = None) -> PriceResult:
    if not item.rarity:
        return PriceResult("none", "Not a PoE item (no 'Rarity:' line found).")
    rarity = item.rarity
    label = item.name or item.base_type
    ft = footer(db, now)
    if rarity == "Unique":
        if item.unidentified or len(item.names) == 1:
            return _unid(item.base_type, db, ft)
        e = db.find_unique(item.name, item.base_type)
        if not e:
            return PriceResult("none", label, ["No price found"], ft)
        lines = [f"low confidence: only {int(e['count'])} listings"] if 0 < e["count"] < 5 else []
        return PriceResult("unique", f"{label} — {price_line(db, e['ex'])}", lines, ft, e["ex"])
    cands = [item.name] + ([item.base_type] if rarity in ("Rare", "Normal") else [])
    for c in cands:
        e = db.find_exchange(c)
        if e:
            lines = [f"Stack of {format_num(item.stack)}: {price_line(db, e['ex'] * item.stack)}"] if item.stack > 1 else []
            return PriceResult("exchange", f"{c} — {price_line(db, e['ex'])}", lines, ft, e["ex"])
    if rarity in ("Rare", "Magic") or (rarity == "Normal" and GEAR_CLASS_RX.search(item.item_class or "")):
        return PriceResult("gear", f"{rarity} item — no fixed price.",
                           ["Use Trade Finder in the app, Exiled Exchange 2, or the trade site."])
    if rarity == "Gem":
        return PriceResult("gem", label, ["No price found (poe.ninja only tracks uncut and lineage gems)"], ft)
    return PriceResult("none", label, ["No price found"], ft)


def _unid(base: str, db: PriceDB, ft: str) -> PriceResult:
    m = db.u_by_base.get(norm(base))
    if not m:
        return PriceResult("none", f"Unidentified {base}", ["No price found"], ft)
    lst = sorted(m.values(), key=lambda e: -e["ex"])
    lines = [f"{e['name']} — {price_line(db, e['ex'])}" for e in lst[:5]]
    if len(lst) > 5:
        lines.append(f"… and {len(lst) - 5} more")
    return PriceResult("unid", f"Unidentified {base} — could be:", lines, ft, lst[0]["ex"])
