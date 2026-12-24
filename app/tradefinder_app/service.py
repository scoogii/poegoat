"""Orchestration, GUI-free: request -> query -> search -> fetch -> score -> ranked rows.

The UI layer only calls TradeFinderService methods; everything here is unit-testable with a
FakeTransport and needs no display.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional

from . import applog
from . import character as charsync
from . import pob
from .scoring.adapter import ScorerAdapter, ScoreResult
from .rates import CurrencyRates
from .storage import Storage, strip_sensitive
from .trade import links, match
from .trade.cache import SearchCache
from .trade.cancel import Cancelled, CancelToken
from .trade.client import (DEFAULT_MAX_RESULTS, FETCH_BATCH, FIRST_PAGE, HARD_MAX_RESULTS, SearchResult,
                           TradeApiError, TradeClient)
from .trade.query import (QueryError, SearchRequest, StatWant, WeightWant, build_query, estimate_complexity,
                          query_hash)
from .trade import weights as W
from .scoring import weights as SW
from .trade.ratelimit import RateLimitHalted
from .trade.scheduler import TradeScheduler
from .trade.stats import SLOTS, STATS, item_index, resolve_stat
from .trade.modtext import mod_text, mod_texts
from .trade.transport import Transport, TransportError

_MARKUP = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
_MARKUP1 = re.compile(r"\[([^\]|]+)\]")


def _sha(text: str) -> str:
    import hashlib
    return hashlib.sha1(text.strip().replace("\r\n", "\n").encode("utf-8")).hexdigest()


def clean_mod(line: str) -> str:
    return _MARKUP1.sub(r"\1", _MARKUP.sub(r"\2", str(line)))


@dataclass
class Row:
    rank: int
    listing_id: str
    name: str
    base: str
    rarity: str
    ilvl: Optional[int]
    corrupted: bool
    price_amount: Optional[float]
    price_currency: Optional[str]
    price_ex: Optional[float]
    seller: str
    indexed: str
    mods: List[str]
    score: Optional[float]
    verdict: str
    summary: str
    reasons: List[str]
    fails: List[str]
    scored_slot: Optional[str]
    open_link: str
    explain: str = ""
    filter_mismatch: List[str] = field(default_factory=list)
    replaces: Optional[str] = None      # "Ring 2: Cataclysm Grasp (Lazuli Ring)" (the item it was scored against)
    deltas: List[str] = field(default_factory=list)      # "+27 chaos res", "-5 life" (vs the replaced item)
    caps: str = ""                      # "ok" = keeps res capped, "fail" = breaks a cap/requirement, "" = unknown   # required "and" minimums it clearly misses
    # v0.4.3 tooltip-style cards: mods per section, in game order ({"kind": "implicit", "lines": [...]})
    mod_sections: List[Dict[str, Any]] = field(default_factory=list)
    req_level: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


BUDGET_TOLERANCE = 1.02     # allow 2% for currency-rate drift between our rates and the trade site's


def budget_in_ex(req: SearchRequest, rates: Dict[str, float]) -> Optional[float]:
    """The request's max price converted to exalted, or None if there's no budget / unknown currency."""
    if req.max_price is None:
        return None
    if req.currency in (None, "exalted"):
        return float(req.max_price)
    rate = rates.get(req.currency)
    return float(req.max_price) * rate if rate else None


def filter_budget(rows: List[Row], budget_ex: Optional[float]) -> "tuple[List[Row], int]":
    """Defensive client-side price check (the query's price filter should already do this).

    Drops listings priced above the budget. Listings whose price can't be converted are kept but
    flagged, so the user can judge them."""
    if budget_ex is None:
        return rows, 0
    kept: List[Row] = []
    for r in rows:
        if r.price_ex is None:
            if r.price_amount is not None:
                r.reasons = [f"Note: couldn't convert {r.price_amount:g} {r.price_currency} to exalted; "
                             f"check it is within your {budget_ex:g} ex budget"] + list(r.reasons)
            kept.append(r)
        elif r.price_ex <= budget_ex * BUDGET_TOLERANCE:
            kept.append(r)
    return kept, len(rows) - len(kept)


def flag_filter_mismatches(rows: List[Row], results: List[Dict[str, Any]], body: Dict[str, Any],
                           parse_lines) -> int:
    """Light sanity check of required "and" minimums (the site should already enforce them)."""
    if parse_lines is None:
        return 0
    by_id = {str(r.get("id", "")): r for r in results}
    n = 0
    for row in rows:
        listing = by_id.get(row.listing_id)
        if not listing:
            continue
        try:
            fails = match.check_listing(body, listing, parse_lines, groups=("and",), include_pseudo=False)
        except Exception:                     # a sanity check must never fail the search
            applog.log.exception("filter check failed for listing %s", row.listing_id)
            continue
        if fails:
            row.filter_mismatch = fails
            row.reasons = [f"Doesn't match filter: {'; '.join(fails)}"] + list(row.reasons)
            n += 1
    return n


def rank_key(row: Row):
    """Best first: listings that match the filter, scored before unscored, higher score, cheaper, newer."""
    price = row.price_ex if row.price_ex is not None else math.inf
    return (bool(row.filter_mismatch), row.score is None, -(row.score or 0.0), price, _neg_time(row.indexed))


def rank_key_best(row: Row, site_order: int):
    """"Best for my build": by score; unscored listings keep the site's weighted order (not price)."""
    return (bool(row.filter_mismatch), row.score is None, -(row.score or 0.0), site_order)


def _neg_time(indexed: str) -> str:
    # ISO timestamps sort lexicographically; invert so newer comes first among ties
    return "".join(chr(0x10FFFF - ord(c)) if c.isdigit() else c for c in (indexed or ""))


def rank_rows(rows: List[Row], best: bool = False) -> List[Row]:
    if best:
        order = {id(r): i for i, r in enumerate(rows)}
        out = sorted(rows, key=lambda r: rank_key_best(r, order[id(r)]))
    else:
        out = sorted(rows, key=rank_key)
    for i, r in enumerate(out, 1):
        r.rank = i
    return out


# Tooltip sections, top to bottom. Fractured/desecrated/crafted lines sit with the explicits in game.
_MOD_SECTIONS = (("enchantMods", "enchant", "enchant"), ("implicitMods", "implicit", "implicit"),
                 ("runeMods", "rune", "rune"), ("fracturedMods", "fractured", "explicit"),
                 ("explicitMods", "", "explicit"), ("desecratedMods", "desecrated", "explicit"),
                 ("craftedMods", "crafted", "explicit"))


def mod_sections(item: Dict[str, Any]) -> "tuple[List[str], List[Dict[str, Any]]]":
    """(flat mod list with "(tag)" suffixes, [{"kind", "lines": [{"text", "tag"}]}] grouped like the tooltip)."""
    mods: List[str] = []
    sections: List[Dict[str, Any]] = []
    for key, tag, kind in _MOD_SECTIONS:
        for m in mod_texts(item.get(key)):
            text = clean_mod(m)
            mods.append(text + (f" ({tag})" if tag else ""))
            if not sections or sections[-1]["kind"] != kind:
                sections.append({"kind": kind, "lines": []})
            sections[-1]["lines"].append({"text": text, "tag": tag})
    return mods, sections


def _req_level(item: Dict[str, Any]) -> Optional[int]:
    for r in item.get("requirements") or []:
        try:
            if isinstance(r, dict) and str(r.get("name")) == "Level":
                return int(float(r["values"][0][0]))
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return None


def make_row(result: Dict[str, Any], score: ScoreResult, price_ex: Optional[float], link: str) -> Row:
    item = result.get("item") or {}
    listing = result.get("listing") or {}
    price = listing.get("price") or {}
    mods, sections = mod_sections(item)
    return Row(
        rank=0, listing_id=str(result.get("id", "")), name=mod_text(item.get("name")),
        base=mod_text(item.get("baseType")) or mod_text(item.get("typeLine")), rarity=str(item.get("rarity", "")),
        ilvl=item.get("ilvl"), corrupted=bool(item.get("corrupted")),
        price_amount=price.get("amount"), price_currency=price.get("currency"), price_ex=price_ex,
        seller=mod_text((listing.get("account") or {}).get("name")), indexed=str(listing.get("indexed") or ""),
        mods=mods, score=score.score, verdict=score.verdict, summary=score.summary, reasons=score.reasons,
        fails=score.fails, scored_slot=score.slot, open_link=link, explain=score.explain,
        replaces=score.replaces, deltas=_deltas(score.summary) if not score.fails else [],
        caps="fail" if score.fails else ("ok" if "keeps res capped" in (score.summary or "") else ""),
        mod_sections=sections, req_level=_req_level(item))


_DELTA_RX = re.compile(r"^[+\-−]\d")


def _deltas(summary: str) -> List[str]:
    """'+27 chaos res, keeps res capped, -5 life' -> ['+27 chaos res', '-5 life']."""
    return [t.strip() for t in (summary or "").split(",") if _DELTA_RX.match(t.strip())][:6]


def unreadable_row(result: Any, err: Exception, link: str) -> Row:
    r = result if isinstance(result, dict) else {}
    item = r.get("item") if isinstance(r.get("item"), dict) else {}
    price = ((r.get("listing") or {}) if isinstance(r.get("listing"), dict) else {}).get("price") or {}
    amount = price.get("amount") if isinstance(price, dict) else None
    return Row(rank=0, listing_id=str(r.get("id", "")), name=mod_text(item.get("name")),
               base=mod_text(item.get("baseType")) or mod_text(item.get("typeLine")) or "?",
               rarity=str(item.get("rarity", "")), ilvl=None, corrupted=False,
               price_amount=amount if isinstance(amount, (int, float)) else None,
               price_currency=str(price.get("currency")) if isinstance(price, dict) and price.get("currency") else None,
               price_ex=None, seller="", indexed="", mods=[], score=None, verdict="",
               summary="Couldn't read this listing; open it on the trade site to check it yourself.",
               reasons=[f"Note: PoeGoat couldn't read this listing ({err.__class__.__name__}); not scored."],
               fails=[], scored_slot=None, open_link=link)


@dataclass
class SearchSession:
    """One search: its query, the search id + listing ids, and what has been fetched so far."""
    request: Dict[str, Any]
    req: SearchRequest
    body: Dict[str, Any]
    league: str
    fmt: str
    qhash: str
    link: str
    cap: int
    search: Optional[SearchResult] = None
    results: List[Dict[str, Any]] = field(default_factory=list)
    search_cached: bool = False
    requests: int = 0                   # trade requests this session actually made
    caps_added: List[Dict[str, Any]] = field(default_factory=list)   # "keep my res capped" additions
    weights: Optional[Dict[str, Any]] = None      # "Best for my build": the weights used (shown, sent to Claude)
    query_req: Optional[SearchRequest] = None     # the request the body was built from (with final weights)

    @property
    def available(self) -> int:
        return min(len(self.search.ids), self.cap) if self.search else 0

    @property
    def can_load_more(self) -> bool:
        return self.search is not None and len(self.results) < self.available


@dataclass
class Job:
    id: str
    state: str = "running"            # running | done | error | cancelled
    message: str = "Starting…"
    wait_s: Optional[float] = None
    wait_reason: Optional[str] = None  # pace | window | retry | penalty (only while waiting)
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    error_kind: Optional[str] = None
    phase: str = "search"             # search | more
    started: float = field(default_factory=time.time)
    token: Any = field(default=None, repr=False)
    session: Any = field(default=None, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in ("id", "state", "message", "wait_s", "wait_reason", "result", "error",
                                              "error_kind", "phase", "started")}


class TradeFinderService:
    def __init__(self, storage: Storage, transport: Transport, scorer: Optional[ScorerAdapter] = None, *,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 run_async: bool = True, intervals: Optional[Dict[str, float]] = None):
        self.storage = storage
        self.transport = transport
        self.scorer = scorer or ScorerAdapter()
        self.jobs: Dict[str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._current: Optional[Job] = None            # the Trade Finder page's search (a new one cancels it)
        self.run_async = run_async
        # ONE scheduler for every pathofexile.com request of the app session: Trade Finder, Ask Claude,
        # account sync, leagues. Its per-policy limiter state lives as long as the app.
        spacing = dict(intervals or {})
        spacing.setdefault("account", spacing.get("data"))
        spacing = {k: v for k, v in spacing.items() if v is not None}
        self.scheduler = TradeScheduler(transport, clock=clock, sleep=None if sleep is time.sleep else sleep,
                                        min_spacing=spacing)
        self.cache = SearchCache(clock=clock)
        self._profile = None
        self._listing_cache: Dict[str, Any] = {}       # listing id -> (listing JSON, row) for "Add to plan"
        self.rates = CurrencyRates(storage.get_settings, storage.set_settings)   # prices wired in context.py
        self._apply_rates()
        # "Best for my build" weapon weights from Path of Building (context.py wires PobService.weapon_weights):
        # (slot, {stat: test value}) -> {"pct": {stat: DPS %}, ...} or None
        self.pob_weights: Optional[Callable[[str, Dict[str, float]], Optional[Dict[str, Any]]]] = None

    # ---------------------------------------------------------------- settings / build
    def settings(self) -> Dict[str, Any]:
        return self.storage.get_settings()

    def update_settings(self, values: Dict[str, Any]) -> Dict[str, Any]:
        if "max_results" in values:
            values["max_results"] = max(1, min(int(values["max_results"]), HARD_MAX_RESULTS))
        if "quest_spirit" in values:
            try:
                values["quest_spirit"] = max(0, min(500, int(float(values["quest_spirit"] or 0))))
            except (TypeError, ValueError):
                values.pop("quest_spirit")
        before = self.storage.get_settings()
        s = self.storage.set_settings(values)
        if before.get("quest_spirit") != s.get("quest_spirit"):
            self._profile = None                       # blockers and scores use the adjusted Spirit
        self._apply_rates()
        return s

    def _rates(self) -> Dict[str, float]:
        """{exalted, divine, chaos} in exalted, from the app's one rates source (rates.py)."""
        return self.rates.table()

    def _apply_rates(self) -> None:
        for cur, rate in self._rates().items():
            self.scorer.set_rate(cur, rate)

    def save_pob(self, code: str, record_snapshot: bool = True) -> Dict[str, Any]:
        xml = pob.decode(code)                      # raises PobError with a friendly message
        normal = pob.normalise_code(code)
        profile = self.scorer.build_profile(xml) if self.scorer.available else None
        summary = pob.summarise(xml, self.scorer.describe_profile(profile)).to_dict()
        self.storage.save_build(normal, summary)
        self.storage.set_settings({"last_synced": time.time(), "last_sync_source": "pob", "account_items": None})
        self._profile = None                        # profile() adds quest Spirit etc.
        if record_snapshot:
            self._record_snapshot("pob", None)
        return summary

    def _base_profile(self):
        b = self.storage.active_build()
        if not b or not self.scorer.available:
            return None
        return self.scorer.build_profile(pob.decode(b["code"]))

    def profile(self):
        if self._profile is None and self.scorer.available:
            prof = self._base_profile()
            s = self.settings()
            if prof is not None and s.get("last_sync_source") == "account" and s.get("account_items"):
                prof = self.scorer.overlay_items(prof, s["account_items"])
            if prof is not None:
                prof = self.scorer.with_spirit_bonus(prof, self.quest_spirit_to_add())
            self._profile = prof
        return self._profile

    def quest_spirit_to_add(self) -> float:
        """The quest Spirit setting, minus what the PoB export already counts (PoB 0.27+ exports quest rewards
        as passives; adding the setting on top showed 100 Spirit too many)."""
        want = float(self.settings().get("quest_spirit") or 0)
        b = self.storage.active_build()
        try:
            from .passives import Tree, parse_spec
            return max(0.0, want - Tree.from_scorer(self.scorer.mod).quest_spirit(parse_spec(pob.decode(b["code"]))))
        except Exception:                      # no tree in the export, or no tree data: the setting as it is
            return want

    def _record_snapshot(self, source: str, character: Optional[str]) -> None:
        prof = self.profile()
        if prof is None:
            return
        ov = self.scorer.overview(prof)
        b = self.storage.active_build()
        self.storage.add_snapshot(source, self.scorer.snapshot(prof), character, ov.get("needs"),
                                  note="stats from last PoB import" if source == "account" else "",
                                  code=(b or {}).get("code"))

    # ---------------------------------------------------------------- character
    def character_overview(self) -> Dict[str, Any]:
        s = self.settings()
        b = self.storage.active_build()
        prof = self.profile()
        ov = self.scorer.overview(prof) if prof is not None else {"available": False}
        name = (s.get("character_name") or "").strip()
        ov.update({"build": (b or {}).get("summary"), "has_build": b is not None,
                   "last_synced": s.get("last_synced"), "source": s.get("last_sync_source"),
                   # PoB has no character name: show one only if the user (or account sync) gave a real one
                   "character_name": name if name and not charsync.looks_like_class_name(name) else None,
                   "character_name_warning": charsync.class_name_warning(name),
                   "quest_spirit": self.quest_spirit_to_add() if b else 0,
                   "stats_note": ("Gear synced from your account; DPS, EHP, resists and attributes are from your "
                                  "last PoB import." if s.get("last_sync_source") == "account" else
                                  ("All numbers come from the PoB code you last pasted into PoeGoat, not from the build file "
                                   "saved in Path of Building. Changed gear since? Sync character with a fresh code.")),
                   "snapshots": self.storage.snapshots(10), "scorer": self.scorer.status()})
        return ov

    def sync_character(self, mode: str, code: Optional[str] = None, character: Optional[str] = None) -> Dict[str, Any]:
        """mode "pob": paste a new PoB code (full stats). mode "account": experimental item sync."""
        if mode == "pob":
            self.save_pob(code or "")
            return {"ok": True, "source": "pob", "overview": self.character_overview()}
        if self.storage.active_build() is None:
            raise charsync.CharacterSyncError("Paste a PoB code once first: account sync only updates gear, "
                                              "the computed stats come from PoB.")
        s = self.settings()
        limited = _ScheduledTransport(self.scheduler, "account")
        got = charsync.fetch_account_items(limited, s.get("account_name") or None, character or s.get("character_name") or None)
        self.storage.set_settings({"account_items": got["items"], "character_name": got["character"],
                                   "last_synced": time.time(), "last_sync_source": "account"})
        self._profile = None
        self._record_snapshot("account", got["character"])
        return {"ok": True, "source": "account", "characters": got["characters"],
                "overview": self.character_overview()}

    def add_reference(self, code: str, name: Optional[str] = None) -> Dict[str, Any]:
        added = []
        for line in [l for l in (code or "").splitlines() if l.strip()] or [code]:
            # accepts "name | link | code" lines like the scorer's --from file
            parts = [p.strip() for p in line.split("|")]
            src, nm = parts[-1], (name or (parts[0] if len(parts) > 1 else None))
            nm = re.sub(r"[^A-Za-z0-9]+", "-", nm).strip("-").lower() if nm else None
            added.append(self.scorer.add_reference(src, nm))
        self._profile = None
        return {"added": added, "overview": self.character_overview()}

    def remove_reference(self, name: str) -> Dict[str, Any]:
        self.scorer.remove_reference(name)
        self._profile = None
        return self.character_overview()

    # ---------------------------------------------------------------- what-if plan (Trade Finder tray, Ask Claude)
    def simulate(self, changes: List[Dict[str, Any]]) -> Dict[str, Any]:
        """scorer.simulate_plan on the current build, plus trade-form prefills for each fix."""
        prof = self.profile()
        if prof is None:
            raise QueryError("Paste your PoB code first: the plan simulator needs your build.")
        try:
            r = self.scorer.simulate_plan(prof, [{k: v for k, v in c.items() if k not in _PLAN_META} for c in changes])
        except RuntimeError as e:
            raise QueryError(str(e)) from e
        except ValueError as e:                  # scorer.PlanError: bad slot / stat / duplicate slot
            raise QueryError(f"Plan: {e}") from e
        for f in r.get("fixes", []):
            for sug in f.get("slots", []):
                sug["request"] = fix_request(sug.get("search") or {})
        return r

    def plan_state(self) -> Dict[str, Any]:
        changes = self.storage.get_plan()
        out: Dict[str, Any] = {"changes": [self._plan_view(c) for c in changes], "result": None, "error": None,
                               "total_ex": round(sum(c.get("price_ex") or 0 for c in changes), 1)}
        if changes:
            try:
                out["result"] = self.simulate(changes)
            except QueryError as e:
                out["error"] = str(e)
        return out

    @staticmethod
    def _plan_view(c: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in c.items() if k != "item"} | {"has_item": c.get("item") is not None}

    def plan_add(self, change: Dict[str, Any]) -> Dict[str, Any]:
        changes = self.storage.get_plan()
        if change.get("slot") and "item" in change:            # one item per slot: replace the old one
            changes = [c for c in changes if not (c.get("slot") == change["slot"] and "item" in c)]
        changes.append(change)
        self.simulate(changes)                                  # validate before saving
        self.storage.save_plan(changes)
        return self.plan_state()

    def plan_add_listing(self, listing_id: str, slot: Optional[str] = None) -> Dict[str, Any]:
        got = self._listing_cache.get(listing_id)
        if not got:
            raise QueryError("That listing is no longer in memory. Search again, then add it.")
        listing, row = got
        slot = slot or row.get("scored_slot")
        if not slot:
            raise QueryError("The scorer couldn't tell which slot this item is for.")
        name = row.get("name") or row.get("base") or "item"
        return self.plan_add({"slot": slot, "item": strip_sensitive(listing), "label": f"{slot} → {name}",
                              "listing_id": listing_id, "price_ex": row.get("price_ex"),
                              "price": f"{row.get('price_amount') or ''} {row.get('price_currency') or ''}".strip(),
                              "open_link": row.get("open_link"), "score": row.get("score")})

    def plan_remove(self, index: int) -> Dict[str, Any]:
        changes = self.storage.get_plan()
        if 0 <= int(index) < len(changes):
            changes.pop(int(index))
        self.storage.save_plan(changes)
        return self.plan_state()

    def plan_clear(self) -> Dict[str, Any]:
        self.storage.save_plan([])
        return self.plan_state()

    # ---------------------------------------------------------------- clipboard PoB detection
    # zlib header 0x78 0x01/5E/9C/DA -> base64 "eA"/"eF"/"eJ"/"eN" (PoB writes "eN", best compression)
    _POB_CODE_RX = re.compile(r"^e[AFJN][A-Za-z0-9_\-+/=]{100,}$")

    def check_clipboard_pob(self, clip: Dict[str, Any]) -> Dict[str, Any]:
        """{seq, text} from the shell -> is there a NEW PoB code on the clipboard? Never applies it.

        Decoding happens at most once per clipboard change (seq), so the page can ask often."""
        if not self.settings().get("clipboard_watch", True):
            return {"found": False, "disabled": True}
        seq = clip.get("seq")
        cache = getattr(self, "_clip_cache", None)
        if cache and cache[0] == seq and seq:
            res = cache[1]
        else:
            res = self._inspect_pob_text(clip.get("text") or "")
            self._clip_cache = (seq, res)
        if not res.get("found"):
            return {"found": False}
        if res["hash"] in getattr(self, "_clip_dismissed", set()) or res["hash"] == self._active_build_hash():
            return {"found": False, "same": True}
        return res

    def _inspect_pob_text(self, text: str) -> Dict[str, Any]:
        t = re.sub(r"\s+", "", text or "")
        if len(t) > 2_000_000 or not self._POB_CODE_RX.match(t):
            return {"found": False}
        try:
            xml = pob.decode(t)
        except pob.PobError:
            return {"found": False}
        summ = pob.summarise(xml).to_dict()
        return {"found": True, "hash": _sha(xml), "summary": summ}

    def _active_build_hash(self) -> Optional[str]:
        b = self.storage.active_build()
        if not b:
            return None
        if getattr(self, "_active_hash", (None, None))[0] != b["id"]:
            try:
                self._active_hash = (b["id"], _sha(pob.decode(b["code"])))
            except pob.PobError:
                self._active_hash = (b["id"], None)
        return self._active_hash[1]

    def apply_clipboard_pob(self, clip: Dict[str, Any], expected_hash: str) -> Dict[str, Any]:
        """The user clicked 'Update build': re-read the clipboard and use it only if it is the code we offered."""
        res = self._inspect_pob_text(clip.get("text") or "")
        if not res.get("found") or res["hash"] != expected_hash:
            raise pob.PobError("The clipboard changed. Copy the PoB code again.")
        return self.sync_character("pob", re.sub(r"\s+", "", clip["text"]))

    def dismiss_clipboard_pob(self, h: str) -> None:
        if not hasattr(self, "_clip_dismissed"):
            self._clip_dismissed = set()
        self._clip_dismissed.add(h)

    # ---------------------------------------------------------------- slot picker (Trade Finder form)
    def slot_picker(self) -> Dict[str, Any]:
        """Gear chips for the form: badge per slot and a ready request with a one-line 'why' per stat."""
        prof = self.profile()
        chips = self.scorer.slot_picker(prof, set(STATS)) if prof is not None else []
        ov: Dict[str, Any] = {}
        if prof is not None:
            try:
                ov = self.scorer.overview(prof)
            except Exception:
                applog.log.exception("overview for the slot picker failed")
        for c in chips:
            if c.get("trade_slot") and not c.get("disabled"):
                stats = [{"key": x["key"], "min": x["min"], "optional": x["optional"]} for x in c["prefill"]]
                if not any(x["key"] == "life" for x in stats) and "life" in SLOTS[c["trade_slot"]].stats:
                    stats.insert(0, {"key": "life", "min": None, "optional": False})
                c["request"] = {"slot": c["trade_slot"], "target_slot": c["scorer_slot"], "stats": stats,
                                "match": "all", "instant_only": True, "rarity": "nonunique"}
                c["why"] = {x["key"]: x["why"] for x in c["prefill"]}
        blockers = [b["text"] for b in ov.get("blockers", []) if b.get("level") == "bad"]
        return {"chips": chips, "level": ov.get("level"), "blockers": blockers, "has_build": prof is not None}

    # ---------------------------------------------------------------- query / links
    def preview(self, request: Dict[str, Any]) -> Dict[str, Any]:
        req = SearchRequest.from_dict(request)
        if req.keep_caps and req.sort == "best":
            self.keep_caps(req)
        qreq, winfo = self.best_weights(req)
        body = build_query(qreq)
        s = self.settings()
        league = s["league"]
        return {"query": body, "weights": winfo, "complexity": estimate_complexity(body),
                "link": links.search_link(body, league, s["link_format"]),
                "link_q": links.link_q(body, league), "link_b64": links.link_b64(body["query"], league)}

    # ---------------------------------------------------------------- search
    def _limits(self) -> "tuple[int, int]":
        """(first page, cap). The first page is one fetch call; more only on "Load more"."""
        s = self.settings()
        cap = max(1, min(int(s.get("max_results") or DEFAULT_MAX_RESULTS), HARD_MAX_RESULTS))
        return min(FIRST_PAGE, cap), cap

    def _cap_slot(self, req: SearchRequest) -> Optional[str]:
        """The gear slot whose res caps a search must keep: the chosen one, or the ring that needs least."""
        if req.target_slot:
            return req.target_slot
        sslot = SLOTS[req.slot].scorer_slot
        if sslot:
            return sslot
        if req.slot == "ring":
            prof = self.profile()
            if prof is None:
                return None
            need = {r: sum(v["min"] for v in self.scorer.res_needs(prof, r).values()) for r in ("Ring 1", "Ring 2")}
            return min(need, key=need.get)
        return None

    def keep_caps(self, req: SearchRequest) -> List[Dict[str, Any]]:
        """Raise/add the res minimums that keep every cap when this item replaces the current one.
        Returns what was added or raised (shown under the form)."""
        prof = self.profile()
        slot = self._cap_slot(req)
        if prof is None or not slot:
            return []
        changed = []
        for key, need in self.scorer.res_needs(prof, slot).items():
            if req.groups:                      # trade-site groups: the minimum goes in an "and" group
                gi = req.and_group()
                have = next((s for s in req.stats if s.key == key and s.group == gi), None) or \
                    next((s for s in req.stats if s.key == key and req.group_type(s) == "count"), None)
                if have is None:
                    req.stats.append(StatWant(key=key, min=need["min"], group=gi))
                elif have.group != gi or have.min is None or have.min < need["min"]:
                    have.min, have.group = need["min"], gi
                    if have.max is not None and have.max < have.min:
                        have.max = None
                else:
                    continue
                changed.append({"key": key, "min": need["min"], "slot": slot, "why": need["why"],
                                "label": f"{STATS[key].short} ≥ {need['min']:g}"})
                continue
            have = next((s for s in req.stats if s.key == key), None)
            if have is None:
                req.stats.append(StatWant(key=key, min=need["min"]))
            elif have.optional or have.min is None or have.min < need["min"]:
                have.min, have.optional = need["min"], False
            else:
                continue
            changed.append({"key": key, "min": need["min"], "slot": slot, "why": need["why"],
                            "label": f"{STATS[key].short} ≥ {need['min']:g}"})
        return changed

    def best_weights(self, req: SearchRequest) -> "tuple[SearchRequest, Optional[Dict[str, Any]]]":
        """For sort=best: the weights to search with (the build's, from the scorer or Path of Building, with the
        request's own weights on top) -> (request to build the query from, info for the UI / Claude)."""
        qreq = SearchRequest.from_dict(req.to_dict())
        if req.sort != "best":
            return qreq, None
        prof = None if req.ignore_build else self.profile()
        m = getattr(self.scorer, "mod", None) if getattr(self.scorer, "mode", "") == "internal" else None
        derived: Optional[Dict[str, Any]] = None
        if req.weights_auto and prof is not None and m is not None:
            slot = SW.scorer_slot(m, prof["p"], req, self._cap_slot(req))
            if slot:
                enforced = {x.key for x in req.stats if req.group_type(x) == "and" and x.min is not None}
                try:
                    derived = SW.derive(m, prof, req, slot, enforced, self.pob_weights)
                except Exception:                 # never fail a search over the weights: say so instead
                    applog.log.exception("could not derive weights for %s", slot)
        final: Dict[str, float] = dict(derived["weights"]) if derived else {}
        manual = {w.key: w.weight for w in req.weights}
        for k, v in manual.items():
            if v <= 0:
                final.pop(k, None)
            else:
                final[k] = round(float(v), 2)
        if not final:
            qreq.sort, qreq.weights = "cheapest", []
            why = ("give the stat weights for that character" if req.ignore_build else
                   "load your build (Sync character) or set weights" if prof is None else
                   "no stat of this item type can be weighted for your build")
            return qreq, {"active": False, "note": f"Best for my build needs weights: {why}. Sorted by price instead."}
        qreq.weights = [WeightWant(k, v) for k, v in sorted(final.items(), key=lambda kv: -kv[1])]
        source = derived["source"] if derived else "manual"
        label = SW.SOURCE_LABEL[source]
        if derived is not None and final != derived["weights"]:
            label += ", with your changes"
        auto_min = False
        cur_total = 0.0
        if derived and derived.get("current_stats") is not None:
            cur_total = W.item_total(derived["current_stats"], final)
        if req.weight_min is None and cur_total > 0:
            # Path of Building's rule: at least half of what the item you have scores (keeps big searches exact)
            qreq.weight_min, auto_min = round(cur_total * 0.5, 1), True
        items = SW.describe_list(final)
        info = {"active": True, "source": source, "source_label": label, "weights": items,
                "text": "Optimising for: " + W.describe(items, {k: STATS[k].short for k in final if k in STATS}),
                "why": (derived or {}).get("why", {}), "notes": (derived or {}).get("notes", []),
                "slot": (derived or {}).get("slot"), "current": (derived or {}).get("current"),
                "current_total": round(cur_total, 1), "min": qreq.weight_min, "auto_min": auto_min,
                "sort": dict(W.SORT_BEST)}
        return qreq, info

    def _session(self, request: Dict[str, Any], cap: Optional[int] = None) -> SearchSession:
        req = SearchRequest.from_dict(request)
        if req.ignore_build:
            req.keep_caps, req.weights_auto, req.target_slot = False, False, None
        caps_added = self.keep_caps(req) if req.keep_caps else []
        qreq, winfo = self.best_weights(req)
        body = build_query(qreq)
        s = self.settings()
        league, fmt = s["league"], s["link_format"]
        self.cache.ttl = float(s.get("cache_ttl_s") if s.get("cache_ttl_s") is not None else 300)
        return SearchSession(request=dict(request), req=req, body=body, league=league, fmt=fmt,
                             qhash=query_hash(body, league), link=links.search_link(body, league, fmt),
                             cap=cap or self._limits()[1], caps_added=caps_added, weights=winfo, query_req=qreq)

    def _client(self, sess: SearchSession, status, token: CancelToken, job: Optional[Job] = None) -> TradeClient:
        def reason(why: str, kind: str) -> None:
            if job is not None:
                job.wait_reason = why
        return TradeClient(self.scheduler, sess.league, status=status, token=token, on_wait_reason=reason)

    def _do_search(self, sess: SearchSession, client: TradeClient, use_cache: bool = True) -> None:
        self._search_once(sess, client, use_cache)
        w = sess.weights
        if sess.search is not None and not sess.search.total and w and w.get("auto_min") and sess.query_req:
            # Nothing reached half of the current item's weighted total: search again without that minimum
            sess.query_req.weight_min = None
            sess.body = build_query(sess.query_req)
            sess.qhash = query_hash(sess.body, sess.league)
            sess.link = links.search_link(sess.body, sess.league, sess.fmt)
            w.update(min=None, auto_min=False, note="Nothing in your budget reached half of your current item's "
                                                    "total, so these are the best below that.")
            self._search_once(sess, client, use_cache)

    def _search_once(self, sess: SearchSession, client: TradeClient, use_cache: bool = True) -> None:
        hit = self.cache.get_search(sess.qhash) if use_cache else None
        if hit is not None:
            sess.search, sess.search_cached = hit, True
            self.storage.save_search(sess.league, sess.qhash, sess.req.to_dict(), sess.body, hit.id, hit.total,
                                     sess.link, [])            # keeps "Recent searches" in order
            applog.log.info("search %s: reused from cache (%d ids, no request)", sess.qhash[:8], len(hit.ids))
            return
        sent = self.scheduler.sent
        sess.search = client.search(sess.body)
        sess.requests += self.scheduler.sent - sent
        self.cache.put_search(sess.qhash, sess.search)
        self.storage.save_search(sess.league, sess.qhash, sess.req.to_dict(), sess.body, sess.search.id,
                                 sess.search.total, sess.link, [])
        applog.log.info("search %s: %d of %d listings available", sess.qhash[:8], len(sess.search.ids),
                        sess.search.total)

    def _fetch_page(self, sess: SearchSession, client: TradeClient, n: int,
                    on_batch: Optional[Callable[[], None]] = None) -> None:
        """Fetch the next n listings (≤ cap), reusing cached listings, 10 per request."""
        start = len(sess.results)
        ids = sess.search.ids[start:min(start + n, sess.available)] if sess.search else []
        for i in range(0, len(ids), FETCH_BATCH):
            batch = ids[i:i + FETCH_BATCH]
            found, missing = self.cache.get_listings(batch)
            if missing:
                client.status(f"Fetching listings {start + i + 1}–{start + i + len(batch)}…", None)
                sent = self.scheduler.sent
                got = [strip_sensitive(r) for r in client.fetch_batch(sess.search.id, missing)]
                sess.requests += self.scheduler.sent - sent
                self.cache.put_listings(got)
                found.update({str(r.get("id", "")): r for r in got})
            sess.results.extend(found[x] for x in batch if x in found)
            if on_batch:
                on_batch()

    def _score(self, sess: SearchSession, status=lambda m, w=None: None) -> Dict[str, Any]:
        req, body, league, fmt, results = sess.req, sess.body, sess.league, sess.fmt, sess.results
        status(f"Scoring {len(results)} listings…", None)
        profile = None if req.ignore_build else self.profile()
        # The slot picked in "Fill from my build" (e.g. Ring 2), else the category's slot; None = the scorer
        # picks (rings: the one it improves most; "Any": from the base type).
        slot = req.target_slot or SLOTS[req.slot].scorer_slot
        self._apply_rates()                       # live poe.ninja rates may have changed since the last search
        rates = self._rates()
        rows = []
        broken = 0
        for r in results:
            try:
                sc = self.scorer.score_listing(profile, r, slot)
                price = (r.get("listing") or {}).get("price") or {}
                pex = self.scorer.price_in_ex(price.get("amount"), price.get("currency"), rates)
                seller = mod_text(((r.get("listing") or {}).get("account") or {}).get("name"))
                rows.append(make_row(r, sc, pex, links.listing_link(body, league, seller, fmt)))
                self._listing_cache[str(r.get("id", ""))] = (r, rows[-1].to_dict())
            except Exception as e:               # one odd listing never fails the whole search
                broken += 1
                applog.log.exception("could not read listing %s", r.get("id") if isinstance(r, dict) else "?")
                rows.append(unreadable_row(r, e, links.search_link(body, league, fmt)))
        if self.settings().get("debug_logging"):
            applog.dump_last_fetch({"league": league, "query": body, "total": sess.search.total if sess.search else 0,
                                    "cached": sess.requests == 0, "results": results})
        rows, dropped = filter_budget(rows, budget_in_ex(req, rates))
        mismatched = flag_filter_mismatches(rows, results, body, self.scorer.mod_parser())
        best = bool(sess.weights and sess.weights.get("active"))
        rows = rank_rows(rows, best=best)
        total = sess.search.total if sess.search else 0
        return {"caps_added": sess.caps_added, "weights": sess.weights, "sort": "best" if best else "cheapest", "cap_fix": self._cap_fix(rows, req),
                "zero_hints": restrictive_filters(req) if sess.search is not None and not total else [],
                "rows": [r.to_dict() for r in rows], "total": total, "shown": len(rows), "link": sess.link,
                "cached": sess.requests == 0 and sess.search is not None, "requests": sess.requests,
                "fetched": len(results), "available": sess.available, "cap": sess.cap,
                "can_load_more": sess.can_load_more, "scorer": self.scorer.status(), "query": body,
                "request": sess.req.to_dict(), "build_loaded": profile is not None, "ignored_build": req.ignore_build, "over_budget_dropped": dropped,
                "filter_mismatches": mismatched, "unreadable": broken, "budget_ex": budget_in_ex(req, rates)}

    def _cap_fix(self, rows: List[Row], req: SearchRequest) -> Optional[Dict[str, Any]]:
        """All shown listings break a res cap: the one-click fix (the res minimums that keep the caps)."""
        if not rows or not all(r.fails for r in rows):
            return None
        prof = self.profile()
        slots = [r.scored_slot for r in rows if r.scored_slot]
        slot = max(set(slots), key=slots.count) if slots else self._cap_slot(req)
        if prof is None or not slot:
            return None
        have = {s.key: s.min for s in req.stats if req.group_type(s) == "and"}
        add = [{"key": k, "min": v["min"], "label": f"{STATS[k].short} ≥ {v['min']:g}"}
               for k, v in self.scorer.res_needs(prof, slot).items() if (have.get(k) or 0) < v["min"]]
        if not add:
            return None
        return {"slot": slot, "stats": add, "text": f"None of these keep your res capped. Add "
                                                    f"{', '.join(a['label'] for a in add)} ({slot})."}

    def run_search(self, request: Dict[str, Any], status: Callable[[str, Optional[float]], None] = lambda m, w=None: None,
                   use_cache: bool = True, token: Optional[CancelToken] = None,
                   max_results: Optional[int] = None) -> Dict[str, Any]:
        """Synchronous search (Ask Claude, tests): search + the first page only (one fetch call)."""
        first, cap = self._limits()
        n = max(1, min(int(max_results), HARD_MAX_RESULTS)) if max_results else first
        sess = self._session(request, cap=max(cap, n))
        if not sess.req.ignore_build:             # another character's search doesn't replace your Trade Finder form
            self.storage.set_settings({"last_request": sess.req.to_dict()})
        client = self._client(sess, status, token or CancelToken())
        self._do_search(sess, client, use_cache)
        self._fetch_page(sess, client, n)
        return self._score(sess, status)

    # ---------------------------------------------------------------- jobs (for the UI)
    def _new_job(self, phase: str) -> Job:
        job = Job(id=uuid.uuid4().hex, phase=phase, token=CancelToken())
        with self._jobs_lock:
            self.jobs[job.id] = job
            if len(self.jobs) > 50:                        # forget old finished jobs
                for k in [k for k, j in self.jobs.items() if j.state != "running"][:-20]:
                    self.jobs.pop(k, None)
        return job

    def _run(self, job: Job, work: Callable[[], None]) -> None:
        def runner() -> None:
            try:
                work()
                if job.token.cancelled:
                    raise Cancelled(job.token.reason)
                res = job.result or {}
                more = " · more available" if res.get("can_load_more") else ""
                job.state, job.message, job.wait_s, job.wait_reason = \
                    "done", f"Done: {res.get('shown', 0)} listings scored{more}", None, None
            except Cancelled:
                self._mark_cancelled(job)
            except TradeApiError as e:
                job.state, job.error, job.error_kind = "error", str(e), e.kind
            except RateLimitHalted as e:
                job.state, job.error, job.error_kind = "error", str(e), "rate_limit"
            except TransportError as e:
                job.state, job.error, job.error_kind = "error", str(e), "transport"
            except (QueryError, pob.PobError) as e:
                job.state, job.error, job.error_kind = "error", str(e), "input"
            except Exception as e:  # keep the UI alive whatever happens
                applog.log.exception("search failed: %s", job.session.request if job.session else "?")
                job.state, job.error, job.error_kind = "error", f"Unexpected error: {e!r}", "bug"
            finally:
                job.wait_s = job.wait_reason = None

        if self.run_async:
            threading.Thread(target=runner, daemon=True, name=f"search-{job.phase}").start()
        else:
            runner()

    def _mark_cancelled(self, job: Job) -> None:
        if job.state == "cancelled":
            if job.result is not None and not job.result.get("cancelled"):
                job.result = dict(job.result, cancelled=True)
            return
        n = (job.result or {}).get("shown", 0)
        job.state, job.wait_s, job.wait_reason = "cancelled", None, None
        job.message = "Search cancelled" + (f": showing the {n} listings already scored" if n else "")
        if job.result is not None:
            job.result = dict(job.result, cancelled=True)
        applog.log.info("search job %s cancelled (%s)", job.id[:8], job.token.reason or "user")

    def start_search(self, request: Dict[str, Any]) -> Dict[str, Any]:
        """Start a Trade Finder search. A search that is still running is cancelled first."""
        try:
            sess = self._session(request)                    # validate now so errors show immediately
        except QueryError as e:
            return {"error": str(e)}
        prev = self._current
        if prev is not None and prev.state == "running":
            prev.token.cancel("replaced by a new search")
            self._mark_cancelled(prev)
        job = self._new_job("search")
        job.session = sess
        self._current = job
        self.storage.set_settings({"last_request": sess.req.to_dict()})
        applog.log.info("search job %s: %s, %d stat(s)", job.id[:8], sess.req.slot, len(sess.req.stats))
        first, _cap = self._limits()

        def work() -> None:
            client = self._client(sess, lambda m, w=None: self._status(job, m, w), job.token, job)
            self._do_search(sess, client)

            def scored() -> None:                           # partial results survive a cancel
                job.result = self._score(sess)
            self._fetch_page(sess, client, first, on_batch=scored)
            job.result = self._score(sess, lambda m, w=None: self._status(job, m, w))
        self._run(job, work)
        return {"job_id": job.id}

    @staticmethod
    def _status(job: Job, msg: str, wait: Optional[float]) -> None:
        if job.state != "running":
            return
        job.message, job.wait_s = msg, wait
        if wait is None:
            job.wait_reason = None

    def load_more(self, job_id: str) -> Dict[str, Any]:
        """Fetch the next page (10) of a finished search, up to the cap. Cached listings cost nothing."""
        job = self.jobs.get(job_id)
        if job is None or job.session is None:
            return {"error": "That search is no longer in memory. Search again."}
        if job.state == "running":
            return {"error": "Still working on this search."}
        sess = job.session
        if not sess.can_load_more:
            return {"error": f"That's all for this search ({sess.available} listings, cap {sess.cap}). "
                             "Change Settings → Results per search for more."}
        prev = self._current
        if prev is not None and prev is not job and prev.state == "running":
            prev.token.cancel("replaced by load more")
            self._mark_cancelled(prev)
        job.token, job.state, job.phase, job.error, job.error_kind = CancelToken(), "running", "more", None, None
        job.message = "Loading more…"
        self._current = job

        def work() -> None:
            client = self._client(sess, lambda m, w=None: self._status(job, m, w), job.token, job)

            def scored() -> None:
                job.result = self._score(sess)
            self._fetch_page(sess, client, FETCH_BATCH, on_batch=scored)
            job.result = self._score(sess)
        self._run(job, work)
        return {"job_id": job.id}

    def cancel_search(self, job_id: Optional[str] = None) -> Dict[str, Any]:
        """Stop at once: queued requests are dropped, a wait ends, an in-flight fetch is aborted."""
        job = self.jobs.get(job_id) if job_id else self._current
        if job is None:
            return {"state": "none"}
        if job.state == "running":
            job.token.cancel("cancelled by you")
            self._mark_cancelled(job)
        return self.job_status(job.id)

    def job_status(self, job_id: str) -> Dict[str, Any]:
        job = self.jobs.get(job_id)
        if not job:
            return {"state": "error", "error": "Unknown job"}
        d = job.to_dict()
        d["budget"] = self.scheduler.budget()
        return d

    def trade_budget(self) -> Dict[str, Any]:
        return self.scheduler.budget()

    def recent_searches(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Last distinct searches (newest first) to re-run with one click; `cached` = costs no request."""
        out, seen = [], set()
        for r in self.storage.recent_searches(80):
            key = r.get("query_hash")
            if key in seen or not r.get("request_json"):
                continue
            seen.add(key)
            try:
                req = json.loads(r["request_json"])
                label = describe_request(SearchRequest.from_dict(req))
            except (ValueError, KeyError, QueryError, TypeError):
                continue
            out.append({"request": req, "label": label, "total": r.get("total"), "at": r.get("created_at"),
                        "cached": self.cache.search_age(key) is not None})
            if len(out) >= limit:
                break
        return out

    def item_names(self, uniques=()) -> Dict[str, List[Dict[str, Any]]]:
        """Base types (scorer bases.json) and unique names (poe.ninja, if loaded) for the item search box."""
        mod = getattr(self.scorer, "mod", None)
        try:
            bases = mod.bases() if mod is not None and hasattr(mod, "bases") else {}
        except Exception:
            applog.log.exception("could not read bases.json")
            bases = {}
        return item_index(bases, uniques)

    def load_leagues(self) -> List[Dict[str, Any]]:
        sess_league = self.settings()["league"]
        return TradeClient(self.scheduler, sess_league).leagues()


# Mods that only a few bases/tiers roll: the usual reason a search finds nothing.
RARE_STATS = {"proj_levels": 1, "spirit": 2, "move_speed": 3, "ignite_mag": 4, "added_fire_local": 5,
              "ele_dmg_attacks": 6, "cast_speed": 7, "all_ele_res_mod": 8, "life_pct": 9, "empty_prefix": 10,
              "empty_suffix": 11, "all_attr": 12, "stun_threshold": 13, "added_fire_attacks": 14}


def restrictive_filters(req: SearchRequest) -> List[str]:
    """Best guess at why a search found nothing, most likely culprit first (no extra requests)."""
    slot = SLOTS[req.slot]
    out: List[tuple] = []
    wanted = req.wanted()
    for s in wanted:
        key = resolve_stat(s.key, req.slot)                    # what was really searched (weapon added fire...)
        label = STATS[key].label if key in STATS else key
        bound = f" ≥ {s.min:g}" if s.min is not None else ""
        if s.max is not None:
            bound += f" ≤ {s.max:g}"
        if slot.stats and key not in slot.stats:
            out.append((0, 0, f"{label}{bound}: doesn't normally roll on a {slot.label.lower()}"))
        elif key in RARE_STATS:
            out.append((1, RARE_STATS[key], f"{label}{bound}: a rare mod here, needs a high tier"))
        elif s.min is not None:
            out.append((2, -float(s.min), f"{label}{bound}"))
    nots = [s for s in req.stats if req.group_type(s) == "not"]
    if nots:
        out.append((3, 1, "excluded: " + ", ".join(_short_label(s.key) for s in nots)))
    required = [s for s in wanted if req.group_type(s) == "and"]
    if len(required) >= 4:
        out.append((3, 0, f"{len(required)} stats required together: try a Count group with 'at least "
                          f"{len(required) - 1}'"))
    if req.base_type or req.name:
        out.append((4, -1, f"only {req.name or req.base_type}"))
    if req.max_price is not None:
        cur = "ex equivalent" if req.currency is None else f"{req.currency} only"
        out.append((4, 0, f"price ≤ {req.max_price:g} {cur}"))
    if req.min_item_level or req.max_item_level or req.min_quality:
        out.append((4, 1, "item level / quality filters"))
    if req.instant_only:
        out.append((5, 0, "instant buyout only"))
    return [t for *_, t in sorted(out)]


def describe_request(req: SearchRequest) -> str:
    """'Ring 2: life 80+, chaos res 10+ · ≤ 50 ex' for recent searches."""
    slot = req.target_slot or SLOTS[req.slot].label
    if req.name or req.base_type:
        item = req.name or req.base_type
        slot = item if req.slot == "any" else f"{slot} ({item})"

    def one(s: StatWant) -> str:
        t = ("no " if req.group_type(s) == "not" else "") + _short_label(s.key)
        if s.min is not None and s.max is not None:
            return f"{t} {s.min:g}–{s.max:g}"
        return t + (f" {s.min:g}+" if s.min is not None else f" ≤{s.max:g}" if s.max is not None else "")
    stats = ", ".join(one(s) for s in req.stats[:4])
    if len(req.stats) > 4:
        stats += f" +{len(req.stats) - 4}"
    cur = {None: "ex", "exalted": "ex", "divine": "div", "chaos": "c"}.get(req.currency, req.currency or "")
    price = f" · ≤ {req.max_price:g} {cur}" if req.max_price is not None else ""
    best = " · best for build" if req.sort == "best" else ""
    return f"{slot}: {stats or 'any stats'}{price}{best}"


def _short_label(key: str) -> str:
    return STATS[key].short if key in STATS else key


_PLAN_META = {"listing_id", "price_ex", "price", "open_link", "score", "source"}

# scorer slot -> Trade Finder slot key, scorer stat -> Trade Finder stat key
_SLOT_TO_TRADE = {"Ring 1": "ring", "Ring 2": "ring", "Amulet": "amulet", "Belt": "belt", "Helmet": "helmet",
                  "Body Armour": "body", "Gloves": "gloves", "Boots": "boots"}
_STAT_TO_TRADE = {"light_res": "lightning_res", "fire_res": "fire_res", "cold_res": "cold_res",
                  "chaos_res": "chaos_res", "str": "str", "dex": "dex", "int": "int", "spirit": "spirit", "life": "life"}


def fix_request(search: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{'slot': 'Ring 2', 'stats': {'light_res': 32}} -> a Trade Finder request to pre-fill the form."""
    slot = _SLOT_TO_TRADE.get(search.get("slot") or "")
    if not slot:
        return None
    stats = [{"key": _STAT_TO_TRADE[k], "min": v} for k, v in (search.get("stats") or {}).items() if k in _STAT_TO_TRADE]
    if not any(x["key"] == "life" for x in stats):
        stats.append({"key": "life", "min": None})          # ticked, no minimum: life still ranks results
    return {"slot": slot, "stats": stats, "instant_only": True, "rarity": "nonunique"}


class _ScheduledTransport:
    """A Transport whose requests queue through the scheduler (used for the character endpoints)."""

    def __init__(self, scheduler: TradeScheduler, kind: str):
        self.scheduler, self.kind = scheduler, kind

    def request(self, method: str, path: str, body: Optional[dict] = None, cancel: Optional[CancelToken] = None):
        return self.scheduler.request(self.kind, method, path, body, token=cancel)
