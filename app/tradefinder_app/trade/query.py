"""Build trade2 search bodies ({query, sort}) from a simple, validated request.

Shapes follow DESIGN.md §1.2 / §7 (EE2 TradeRequest interface, PoB2 generator).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .stats import SLOT_ALIASES, SLOTS, STAT_ALIASES, STATS, resolve_stat
from . import weights as W

MAX_COMPLEXITY = 200          # trade site limit (PoB2 comment)
COST_PER_STAT = 4             # PoB2 budget per stat filter
COST_PER_FILTER = 3           # PoB2 budget per extra (non-stat) filter
VALID_CURRENCIES = {None, "exalted", "chaos", "divine", "aug", "transmute", "regal", "vaal", "annul",
                    "alch", "mirror", "exalted_divine"}
RARITIES = {"any", "nonunique", "normal", "magic", "rare", "unique"}
GROUP_TYPES = ("and", "count", "not")     # form groups; the weighted group comes from SearchRequest.weights
SORTS = ("cheapest", "best")              # best = weighted sum of the build's stats (Path of Building style)
MAX_NAME = 80
TARGET_SLOTS = {"Helmet", "Body Armour", "Gloves", "Boots", "Belt", "Amulet", "Ring 1", "Ring 2", "Weapon 1",
                "Weapon 2"}


class QueryError(ValueError):
    """The request cannot be turned into a valid trade query."""


@dataclass
class StatWant:
    key: str
    min: Optional[float] = None
    max: Optional[float] = None
    optional: bool = False                  # "nice to have": goes in a count group (at least one of them)
    group: int = 0                          # index into SearchRequest.groups (only used when groups are given)


@dataclass
class StatGroup:
    """One stat filter group, like the trade site's: and / count (at least `min`) / not."""
    type: str = "and"
    min: Optional[int] = None               # count groups only


@dataclass
class WeightWant:
    """One stat of a "best for my build" search: importance on a readable scale (1.0 = average)."""
    key: str
    weight: float


@dataclass
class SearchRequest:
    slot: str
    stats: List[StatWant] = field(default_factory=list)
    max_price: Optional[float] = None
    currency: Optional[str] = None          # None = "Exalted Orb Equivalent" (omit option)
    instant_only: bool = True               # status "securable" = instant buyout (Merchant tab)
    rarity: str = "nonunique"
    exclude_corrupted: bool = False
    match: str = "all"                      # "all" = and-group, "count" = at least `count_min` of them
    count_min: int = 1
    explicit_only: bool = False             # use explicit.* ids (ignore runes/implicits) where available
    min_item_level: Optional[int] = None
    max_req_level: Optional[int] = None     # don't show gear you can't wear yet
    min_pdps: Optional[float] = None        # weapons: at least this much physical damage per second
    ignore_build: bool = False              # for another character: no scores, res caps or weights from the build
    target_slot: Optional[str] = None       # scorer slot to compare with, e.g. "Ring 2" (not sent to the site)
    keep_caps: bool = False                 # add the res minimums that keep your caps (service expands it)
    # v0.4.3 trade-site style filters. When `groups` is empty, stats use the older match/optional model.
    groups: List[StatGroup] = field(default_factory=list)
    base_type: Optional[str] = None         # query.type, e.g. "Amethyst Ring"
    name: Optional[str] = None              # query.name, a unique's name, e.g. "Headhunter"
    max_item_level: Optional[int] = None
    min_quality: Optional[int] = None
    corrupted: Optional[bool] = None        # None = any, False = not corrupted, True = corrupted only
    min_price: Optional[float] = None
    collapse: bool = False                  # "Collapse listings by account"
    # v0.4.5 "Best for my build": sort by a weighted sum of stats (statgroup.0 desc) instead of price.
    sort: str = "cheapest"                  # "cheapest" | "best"
    weights: List[WeightWant] = field(default_factory=list)   # importance per stat (best only)
    weights_auto: bool = True               # the service derives weights from the build; `weights` override/extend
    weight_min: Optional[float] = None      # minimum weighted total (site units); None = none

    def __post_init__(self) -> None:
        if self.corrupted is None and self.exclude_corrupted:
            self.corrupted = False
        self.exclude_corrupted = self.corrupted is False

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "SearchRequest":
        d = dict(d or {})
        stats = []
        for s in d.pop("stats", []) or []:
            if isinstance(s, StatWant):
                stats.append(s)
            elif s.get("enabled", True):
                stats.append(StatWant(key=s["key"], min=_num(s.get("min")), max=_num(s.get("max")),
                                      optional=bool(s.get("optional")), group=int(s.get("group") or 0)))
        groups = []
        for g in d.pop("groups", None) or []:
            if isinstance(g, StatGroup):
                groups.append(g)
            else:
                mn = _num(g.get("min"))
                groups.append(StatGroup(type=str(g.get("type") or "and"), min=None if mn is None else int(mn)))
        weights = _weights_from(d.pop("weights", None))
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        if "weight_min" in known:
            known["weight_min"] = _num(known["weight_min"])
        if known.get("sort") in (None, "", "price"):
            known["sort"] = "cheapest"
        if "weights_auto" in known:
            known["weights_auto"] = known["weights_auto"] not in (False, "false", 0, "0")
        for k in ("max_price", "min_price", "min_pdps"):
            if k in known:
                known[k] = _num(known[k])
        for k in ("base_type", "name"):
            if k in known:
                known[k] = (str(known[k]).strip() or None) if known[k] is not None else None
        if known.get("corrupted") in ("", "any"):
            known["corrupted"] = None
        elif isinstance(known.get("corrupted"), str):
            known["corrupted"] = known["corrupted"].lower() in ("true", "yes", "1")
        for k in ("min_item_level", "max_req_level", "max_item_level", "min_quality"):
            if k in known and known[k] not in (None, ""):
                known[k] = int(float(known[k]))
            elif k in known:
                known[k] = None
        if known.get("target_slot") in ("",):
            known["target_slot"] = None
        if known.get("currency") in ("", "exalted_equivalent"):
            known["currency"] = None
        if "count_min" in known:
            known["count_min"] = int(float(known["count_min"] or 1))
        return cls(stats=stats, groups=groups, weights=weights, **known)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    # ---- stat groups
    def group_type(self, s: StatWant) -> str:
        """'and' / 'count' / 'not' for a stat (the legacy model: optional = a count group)."""
        if not self.groups:
            return "count" if s.optional or self.match == "count" else "and"
        return self.groups[s.group].type if 0 <= s.group < len(self.groups) else "and"

    def and_group(self) -> int:
        """Index of the first "and" group, adding one if there is none (keep_caps adds stats there)."""
        for i, g in enumerate(self.groups):
            if g.type == "and":
                return i
        self.groups.append(StatGroup("and"))
        return len(self.groups) - 1

    def wanted(self) -> List[StatWant]:
        """Stats a listing should have (everything except "not" groups)."""
        return [s for s in self.stats if self.group_type(s) != "not"]


def _weights_from(v: Any) -> List[WeightWant]:
    """[{key, weight}] or {key: weight} -> [WeightWant] (weight 0 or empty = drop that stat)."""
    if not v:
        return []
    items = v.items() if isinstance(v, dict) else [(w.key, w.weight) if isinstance(w, WeightWant)
                                                    else (w.get("key"), w.get("weight")) for w in v]
    out = []
    for k, w in items:
        w = _num(w)
        if w is None:
            continue
        out.append(WeightWant(key=str(k), weight=float(w)))
    return out


def _num(v: Any) -> Optional[float]:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise QueryError(f"Not a number: {v!r}")
    return int(f) if f.is_integer() else f


def _range(mn: Optional[float], mx: Optional[float]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if mn is not None:
        out["min"] = mn
    if mx is not None:
        out["max"] = mx
    return out


def validate(req: SearchRequest) -> None:
    if req.slot not in SLOTS:
        raise QueryError(f"Unknown slot {req.slot!r}")
    for k in ("base_type", "name"):
        v = getattr(req, k)
        if v is not None and (len(v) > MAX_NAME or any(c in v for c in "\r\n\t")):
            raise QueryError(f"That item name is too long or has odd characters: {v[:40]!r}")
    if req.slot == "any" and not (req.stats or req.base_type or req.name):
        raise QueryError("Pick an item category, type an item name, or add a stat filter first")
    if req.rarity not in RARITIES:
        raise QueryError(f"Unknown rarity {req.rarity!r}")
    if req.currency not in VALID_CURRENCIES:
        raise QueryError(f"Unknown currency {req.currency!r}")
    if req.max_price is not None and req.max_price <= 0:
        raise QueryError("Max price must be greater than 0")
    if req.min_price is not None and req.min_price < 0:
        raise QueryError("Min price must be 0 or more")
    if req.min_price is not None and req.max_price is not None and req.min_price > req.max_price:
        raise QueryError("Min price is larger than max price")
    if req.min_item_level and req.max_item_level and req.min_item_level > req.max_item_level:
        raise QueryError("Min item level is larger than max item level")
    if req.min_quality is not None and not (0 <= req.min_quality <= 30):
        raise QueryError("Quality must be between 0 and 30")
    if req.match not in ("all", "count"):
        raise QueryError("match must be 'all' or 'count'")
    if req.target_slot is not None and req.target_slot not in TARGET_SLOTS:
        raise QueryError(f"Unknown gear slot {req.target_slot!r}")
    for g in req.groups:
        if g.type not in GROUP_TYPES:
            raise QueryError(f"Unknown stat group type {g.type!r}")
    if req.sort not in SORTS:
        raise QueryError(f"Unknown sort {req.sort!r}; use cheapest or best")
    for w in req.weights:
        if w.key not in W.WEIGHT_IDS:
            raise QueryError(f"Can't weight {w.key!r}; weightable stats: {', '.join(sorted(W.WEIGHT_IDS))}")
        if not math.isfinite(w.weight) or not (0 <= w.weight <= 100):
            raise QueryError(f"{STATS[w.key].label if w.key in STATS else w.key}: weight must be 0 to 100")
    if req.weight_min is not None and req.weight_min < 0:
        raise QueryError("The minimum weighted total must be 0 or more")
    seen = set()
    for s in req.stats:
        if s.key not in STATS:
            raise QueryError(f"Unknown stat {s.key!r}")
        if req.groups and not 0 <= s.group < len(req.groups):
            raise QueryError(f"{STATS[s.key].label}: unknown stat group {s.group}")
        where = (s.group if req.groups else 0, s.key)
        if where in seen:
            raise QueryError(f"Stat {STATS[s.key].label} is listed twice")
        seen.add(where)
        for v in (s.min, s.max):
            if v is not None and v < 0:
                raise QueryError(f"{STATS[s.key].label}: values must be 0 or more")
        if s.min is not None and s.max is not None and s.min > s.max:
            raise QueryError(f"{STATS[s.key].label}: min is larger than max")
    if req.groups:
        for i, g in enumerate(req.groups):
            n = sum(1 for s in req.stats if s.group == i)
            if g.type == "count" and n and not (g.min is not None and 1 <= g.min <= n):
                raise QueryError(f"Count group: 'at least' must be between 1 and {n}")
        return
    required = [s for s in req.stats if not s.optional]
    if req.match == "count" and required and not (1 <= req.count_min <= len(required)):
        raise QueryError(f"'At least N' must be between 1 and {len(required)}")


def build_query(req: SearchRequest) -> Dict[str, Any]:
    """Return the full trade2 search body {query, sort}. Raises QueryError."""
    validate(req)
    slot = SLOTS[req.slot]
    def flt(s: StatWant) -> Dict[str, Any]:
        f: Dict[str, Any] = {"id": STATS[resolve_stat(s.key, req.slot)].trade_id(req.explicit_only, slot.category)}
        rng = _range(s.min, s.max)
        if rng:
            f["value"] = rng
        return f
    groups: List[Dict[str, Any]] = []
    if req.groups:                            # trade-site style: one query group per form group, in order
        for i, g in enumerate(req.groups):
            fl = [flt(s) for s in req.stats if s.group == i]
            if not fl:
                continue
            grp: Dict[str, Any] = {"type": g.type, "filters": fl}
            if g.type == "count":
                grp["value"] = {"min": g.min}
            groups.append(grp)
    else:
        stat_filters = [flt(s) for s in req.stats if not s.optional]
        nice = [flt(s) for s in req.stats if s.optional]
        if stat_filters:
            if req.match == "count":
                groups.append({"type": "count", "value": {"min": req.count_min}, "filters": stat_filters})
            else:
                groups.append({"type": "and", "filters": stat_filters})
        if nice:                              # nice-to-haves: at least one of them (scorer ranks the rest)
            groups.append({"type": "count", "value": {"min": 1}, "filters": nice})

    type_filters: Dict[str, Any] = {}
    if slot.category:                         # "any" category: no category filter
        type_filters["category"] = {"option": slot.category}
    if req.rarity != "any":
        type_filters["rarity"] = {"option": req.rarity}
    ilvl = _range(req.min_item_level or None, req.max_item_level or None)
    if ilvl:
        type_filters["ilvl"] = ilvl
    if req.min_quality:
        type_filters["quality"] = {"min": req.min_quality}
    filters: Dict[str, Any] = {"type_filters": {"filters": type_filters}}
    if req.corrupted is not None:
        filters["misc_filters"] = {"filters": {"corrupted": {"option": "true" if req.corrupted else "false"}}}
    if req.max_req_level:
        filters["req_filters"] = {"filters": {"lvl": {"max": req.max_req_level}}}
    if req.min_pdps:                           # EE2: equipment_filters.filters.pdps
        filters["equipment_filters"] = {"filters": {"pdps": {"min": req.min_pdps}}}
    trade: Dict[str, Any] = {}
    if req.max_price is not None or req.min_price:
        price: Dict[str, Any] = _range(req.min_price or None, req.max_price)
        if req.currency:                       # omitted option == Exalted Orb Equivalent (PoB2 currencyTable)
            price["option"] = req.currency
        trade["price"] = price
    if req.collapse:                           # same key as the PoE1 site; not verified on trade2 yet
        trade["collapse"] = {"option": "true"}
    if trade:
        filters["trade_filters"] = {"filters": trade}

    query: Dict[str, Any] = {"status": {"option": "securable" if req.instant_only else "available"}}
    if req.name:
        query["name"] = req.name
    if req.base_type:
        query["type"] = req.base_type
    weighted = weight_filters(req) if req.sort == "best" else []
    if weighted:
        # Path of Building's layout: the weighted group first ("statgroup.0" is what the sort refers to)
        wg: Dict[str, Any] = {"type": "weight", "filters": weighted, "value": {"min": req.weight_min or 0}}
        groups = [wg] + groups
    query["stats"] = groups if groups else [{"type": "and", "filters": []}]
    query["filters"] = filters
    body = {"query": query, "sort": dict(W.SORT_BEST if weighted else W.SORT_CHEAPEST)}
    if weighted:                               # keep under the site's limit: drop the least important filters
        while estimate_complexity(body) > MAX_COMPLEXITY - W.COMPLEXITY_HEADROOM and len(weighted) > 1:
            weighted.pop()
    c = estimate_complexity(body)
    if c > MAX_COMPLEXITY:
        raise QueryError(f"Query too complex ({c} > {MAX_COMPLEXITY}); untick some stats")
    return body


def weight_filters(req: SearchRequest) -> List[Dict[str, Any]]:
    """The weighted group's filters, most important stat first (each stat: its explicit and implicit ids)."""
    cat = SLOTS[req.slot].category if req.slot in SLOTS else None
    out: List[Dict[str, Any]] = []
    seen = set()
    for w in sorted(req.weights, key=lambda w: -w.weight)[:W.MAX_WEIGHTED_STATS]:
        if w.weight <= 0:
            continue
        key = resolve_stat(w.key, req.slot)
        for sid in W.ids_for(key, cat):
            if sid not in seen:
                seen.add(sid)
                out.append({"id": sid, "value": {"weight": W.per_unit(key, w.weight)}})
    return out


def estimate_complexity(body: Dict[str, Any]) -> int:
    """Rough PoB2-style estimate: 4 per stat filter, 3 per other filter, 54 for a weighted group."""
    q = body.get("query", {})
    n_stats = sum(len(g.get("filters", [])) for g in q.get("stats", []))
    n_other = sum(len(sec.get("filters", {})) for sec in q.get("filters", {}).values())
    weighted = sum(W.WEIGHT_GROUP_BASE for g in q.get("stats", []) if g.get("type") == "weight")
    return n_stats * COST_PER_STAT + n_other * COST_PER_FILTER + weighted


def query_hash(body: Dict[str, Any], league: str) -> str:
    raw = json.dumps({"league": league, "body": body}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode()).hexdigest()


# ---------------------------------------------------------------------------
# "Quick request" parser: "ring with life and chaos res under 50 ex" -> SearchRequest.
# Keyword matching with synonyms and units; anything it doesn't understand is reported in notes.
# ---------------------------------------------------------------------------
_NUM = r"(\d+(?:\.\d+)?)"
_CURRENCY = [  # (regex, currency option; None = exalted equivalent)
    (r"ex(?:a|alt|alts|alted|alteds)?(?:\s+orbs?)?|exalted\s+orbs?", None),
    (r"div(?:s|ine|ines)?(?:\s+orbs?)?|d", "divine"),
    (r"c|chaos(?:\s+orbs?)?", "chaos"),
]
_CUR_RX = "|".join(f"(?:{r})" for r, _ in _CURRENCY)
_PRICE_WORDS = r"(?:under|below|max(?:imum)?|budget(?:\s+of)?|up\s+to|at\s+most|<=?|for|less\s+than|cheaper\s+than|within|<)"
_PRICE_RX = re.compile(rf"{_PRICE_WORDS}\s*{_NUM}\s*({_CUR_RX})?\b", re.I)
_PRICE_TRAILING_RX = re.compile(rf"(?<![\w.]){_NUM}\s*((?:{_CURRENCY[0][0]})|(?:{_CURRENCY[1][0]}))\b", re.I)
_STOP = {"with", "and", "res", "resistance", "under", "the", "for", "min", "least", "some", "need", "want", "instant",
         "buyout", "only", "not", "corrupted", "uncorrupted", "non", "unique", "nonunique", "status", "any", "good",
         "cheap", "rare", "also", "that", "has", "have", "plus", "total", "of", "at", "or", "find", "looking",
         "item", "items", "please", "upgrade", "my", "level", "wearable", "explicit", "mods", "online", "offline",
         "corrupt", "affix", "affixes", "rarity", "magic", "stats", "stat", "more", "than", "most"}


def _currency(word: Optional[str]) -> Optional[str]:
    w = (word or "ex").strip().lower()
    for rx, cur in _CURRENCY:
        if re.fullmatch(rx, w):
            return cur
    return None


def _normalise(text: str) -> str:
    t = (text or "").lower()
    t = t.replace("≥", ">=").replace("≤", "<=").replace("’", "'")
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)                        # 1,5 div -> 1.5 div
    t = re.sub(r"\barmor\b", "armour", t)
    t = re.sub(r"\b(resistances?|resists?|resis)\b", "res", t)
    t = re.sub(r"\b(lightning|lighting|light|ltng|lite)(?=\s*res\b)", "lightning", t)
    t = re.sub(r"\+\s*(?=\d)", "", t)                              # +80 life -> 80 life
    t = re.sub(r"(\d)\s*%", r"\1 ", t)                             # 30% -> 30
    t = re.sub(r"(\d)\s*\+(?!\d)", r"\1 ", t)                       # 80+ life -> 80 life
    t = re.sub(r"[;/|]", ",", t)
    return " " + re.sub(r"\s+", " ", t) + " "


def _blank(t: str, m: "re.Match[str]") -> str:
    return t[:m.start()] + " " * (m.end() - m.start()) + t[m.end():]


def parse_request_text(text: str, base: Optional[SearchRequest] = None) -> Tuple[SearchRequest, List[str]]:
    """Turn e.g. "ring 60 life, chaos res 15, lightning 25 under 50 ex" into a SearchRequest.

    Understands synonyms ("hp", "light res", "ms", "ammy"), units ("30%", "80+", "+80", "50ex",
    "1.5 div", "2 divines"), "at least 2 of ...", "ilvl 80", "ring 2", "not corrupted", "unique".
    Returns (request, notes). Unknown words are ignored and reported in notes.
    """
    t = _normalise(text)
    notes: List[str] = []
    req = SearchRequest.from_dict(base.to_dict()) if base else SearchRequest(slot="ring")
    req.stats, req.groups = [], []
    req.match, req.target_slot = "all", None
    req.base_type = req.name = None

    # price first, then remove it so "50 ex" isn't read as a stat value
    m = _PRICE_RX.search(t) or _PRICE_TRAILING_RX.search(t)
    if m:
        req.max_price = _num(m.group(1))
        req.currency = _currency(m.group(2))
        t = _blank(t, m)

    if re.search(r"\b(any status|online|not instant|offline|in person)\b", t):
        req.instant_only = False
    if re.search(r"\b(instant|buyout|securable|merchant)\b", t):
        req.instant_only = True
    if re.search(r"\b(not corrupted|uncorrupted|no corrupt(?:ed|ion)?|non.?corrupted)\b", t):
        req.exclude_corrupted, req.corrupted = True, False
    if re.search(r"\bunique\b", t) and not re.search(r"\bnon.?unique\b", t):
        req.rarity = "unique"
    elif re.search(r"\b(rare|magic|non.?unique)\b", t):
        req.rarity = "nonunique"
    if re.search(r"\bexplicit(?: mods)?(?: only)?\b", t):
        req.explicit_only = True

    mm = re.search(rf"\b(?:ilvl|item ?level|il)\s*(?:>=|>|:)?\s*{_NUM}", t)
    if mm:
        req.min_item_level = int(float(mm.group(1)))
        t = _blank(t, mm)
    mm = re.search(r"\b(?:at least|any|min(?:imum)?)\s+(\d)\s+of\b", t)
    if mm:
        req.match, req.count_min = "count", int(mm.group(1))
        t = _blank(t, mm)

    mm = re.search(r"\b(?:ring\s*([12])(?![\d.])(?!\s*(?:open|free)\b)|(first|second|left|right)\s+ring)", t)
    if mm:
        n = mm.group(1) or {"first": "1", "left": "1", "second": "2", "right": "2"}[mm.group(2)]
        req.slot, req.target_slot = "ring", f"Ring {n}"
        t = _blank(t, mm)
    else:
        hits = [(mm.start(), -len(alias), alias, mm) for alias in SLOT_ALIASES
                for mm in [re.search(rf"\b{re.escape(alias)}\b", t)] if mm]
        if hits:                                     # the first slot word wins ("boots ... energy shield")
            _, _, alias, mm = min(hits, key=lambda h: (h[0], h[1]))
            req.slot = SLOT_ALIASES[alias]
            t = _blank(t, mm)
        else:
            notes.append(f"No slot word found; kept '{SLOTS[req.slot].label}'.")

    found = []   # (position, key, value)
    aliases = sorted(STAT_ALIASES, key=len, reverse=True)
    op = r"(?:\s*(?:>=|>|:|=|of|at least|min(?:imum)?))?"
    # pass 1: "life 80" / "chaos res: 15" / "life at least 80"; pass 2: "80 life" / "at least 80 life";
    # pass 3: bare "life" (any value)
    patterns = [r"\b{a}\b" + op + r"\s*" + _NUM + r"(?![\d.])",
                r"(?<![\d.])" + _NUM + r"\s*(?:to\s+)?(?:total\s+)?(?:maximum\s+|max\s+)?\b{a}\b",
                r"\b{a}\b()"]
    for pat in patterns:
        for alias in aliases:
            key = STAT_ALIASES[alias]
            if any(k == key for _, k, _ in found):
                continue
            mm = re.search(pat.replace("{a}", re.escape(alias)), t)
            if mm:
                found.append((mm.start(), key, _num(mm.group(1)) if mm.group(1) else None))
                t = _blank(t, mm)
    for _, key, val in sorted(found):
        req.stats.append(StatWant(key=key, min=val))
    if req.match == "count" and not (1 <= req.count_min <= max(1, len(req.stats))):
        req.count_min = max(1, len(req.stats))
    leftovers = [w for w in re.findall(r"[a-z]{3,}", t) if w not in _STOP]
    if leftovers:
        notes.append("Ignored: " + ", ".join(dict.fromkeys(leftovers)))
    return req, notes


# Weapon set 2 (v0.4.4): a search can be scored against the swap weapons too ("Weapon set 2" in Fill from
# my build, Ask Claude's search_trade target_slot). Kept here, apart from the constant, to merge cleanly.
TARGET_SLOTS.update({"Weapon 1 Swap", "Weapon 2 Swap"})
