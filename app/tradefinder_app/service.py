"""Orchestration, GUI-free: request -> query -> search -> fetch -> score -> ranked rows.

The UI layer only calls TradeFinderService methods; everything here is unit-testable with a
FakeTransport and needs no display.
"""
from __future__ import annotations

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
from .trade.client import DEFAULT_MAX_RESULTS, HARD_MAX_RESULTS, TradeApiError, TradeClient
from .trade.query import QueryError, SearchRequest, build_query, estimate_complexity, query_hash
from .trade.ratelimit import (DEFAULT_DATA_INTERVAL, DEFAULT_FETCH_INTERVAL, DEFAULT_SEARCH_INTERVAL,
                              RateLimiter, RateLimitHalted)
from .trade.stats import SLOTS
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
    filter_mismatch: List[str] = field(default_factory=list)   # required "and" minimums it clearly misses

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
            fails = match.check_listing(body, listing, parse_lines, groups=("and",))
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


def _neg_time(indexed: str) -> str:
    # ISO timestamps sort lexicographically; invert so newer comes first among ties
    return "".join(chr(0x10FFFF - ord(c)) if c.isdigit() else c for c in (indexed or ""))


def rank_rows(rows: List[Row]) -> List[Row]:
    out = sorted(rows, key=rank_key)
    for i, r in enumerate(out, 1):
        r.rank = i
    return out


def make_row(result: Dict[str, Any], score: ScoreResult, price_ex: Optional[float], link: str) -> Row:
    item = result.get("item") or {}
    listing = result.get("listing") or {}
    price = listing.get("price") or {}
    mods: List[str] = []
    for key, tag in (("enchantMods", "enchant"), ("implicitMods", "implicit"), ("runeMods", "rune"),
                     ("fracturedMods", "fractured"), ("explicitMods", ""), ("desecratedMods", "desecrated"),
                     ("craftedMods", "crafted")):
        for m in mod_texts(item.get(key)):
            mods.append(clean_mod(m) + (f" ({tag})" if tag else ""))
    return Row(
        rank=0, listing_id=str(result.get("id", "")), name=mod_text(item.get("name")),
        base=mod_text(item.get("baseType")) or mod_text(item.get("typeLine")), rarity=str(item.get("rarity", "")),
        ilvl=item.get("ilvl"), corrupted=bool(item.get("corrupted")),
        price_amount=price.get("amount"), price_currency=price.get("currency"), price_ex=price_ex,
        seller=mod_text((listing.get("account") or {}).get("name")), indexed=str(listing.get("indexed") or ""),
        mods=mods, score=score.score, verdict=score.verdict, summary=score.summary, reasons=score.reasons,
        fails=score.fails, scored_slot=score.slot, open_link=link, explain=score.explain)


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
class Job:
    id: str
    state: str = "running"            # running | done | error
    message: str = "Starting…"
    wait_s: Optional[float] = None
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    error_kind: Optional[str] = None
    started: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class TradeFinderService:
    def __init__(self, storage: Storage, transport: Transport, scorer: Optional[ScorerAdapter] = None, *,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 run_async: bool = True, intervals: Optional[Dict[str, float]] = None):
        self.storage = storage
        self.transport = transport
        self.scorer = scorer or ScorerAdapter()
        self.jobs: Dict[str, Job] = {}
        self._busy = threading.Lock()
        self.run_async = run_async
        # One set of limiters for the whole app session (shared across searches).
        iv = {"search": DEFAULT_SEARCH_INTERVAL, "fetch": DEFAULT_FETCH_INTERVAL, "data": DEFAULT_DATA_INTERVAL}
        iv.update(intervals or {})
        self.search_limiter = RateLimiter("search", iv["search"], clock=clock, sleep=sleep)
        self.fetch_limiter = RateLimiter("fetch", iv["fetch"], clock=clock, sleep=sleep)
        self.data_limiter = RateLimiter("data", iv["data"], clock=clock, sleep=sleep)
        self._profile = None
        self._listing_cache: Dict[str, Any] = {}       # listing id -> (listing JSON, row) for "Add to plan"
        self.rates = CurrencyRates(storage.get_settings, storage.set_settings)   # prices wired in context.py
        self._apply_rates()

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
                prof = self.scorer.with_spirit_bonus(prof, s.get("quest_spirit") or 0)
            self._profile = prof
        return self._profile

    def _record_snapshot(self, source: str, character: Optional[str]) -> None:
        prof = self.profile()
        if prof is None:
            return
        ov = self.scorer.overview(prof)
        self.storage.add_snapshot(source, self.scorer.snapshot(prof), character, ov.get("needs"),
                                  note="stats from last PoB import" if source == "account" else "")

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
                   "quest_spirit": s.get("quest_spirit") or 0,
                   "stats_note": ("Gear synced from your account; DPS, EHP, resists and attributes are from your "
                                  "last PoB import." if s.get("last_sync_source") == "account" else
                                  "All numbers from your PoB import."),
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
        limited = _LimitedTransport(self.transport, self.data_limiter)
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

    # ---------------------------------------------------------------- query / links
    def preview(self, request: Dict[str, Any]) -> Dict[str, Any]:
        req = SearchRequest.from_dict(request)
        body = build_query(req)
        s = self.settings()
        league = s["league"]
        return {"query": body, "complexity": estimate_complexity(body),
                "link": links.search_link(body, league, s["link_format"]),
                "link_q": links.link_q(body, league), "link_b64": links.link_b64(body["query"], league)}

    # ---------------------------------------------------------------- search
    def run_search(self, request: Dict[str, Any], status: Callable[[str, Optional[float]], None] = lambda m, w=None: None,
                   use_cache: bool = True) -> Dict[str, Any]:
        req = SearchRequest.from_dict(request)
        body = build_query(req)
        s = self.settings()
        league, fmt = s["league"], s["link_format"]
        max_results = max(1, min(int(s.get("max_results") or DEFAULT_MAX_RESULTS), HARD_MAX_RESULTS))
        qhash = query_hash(body, league)
        search_link = links.search_link(body, league, fmt)
        self.storage.set_settings({"last_request": req.to_dict()})

        cached = self.storage.cached_search(qhash, float(s.get("cache_ttl_s") or 0)) if use_cache else None
        if cached:
            status("Using results from a moment ago (cached, no new requests)", None)
            results, total, from_cache = cached["listings"], cached["total"], True
        else:
            client = TradeClient(self.transport, league, status=status, search_limiter=self.search_limiter,
                                 fetch_limiter=self.fetch_limiter, data_limiter=self.data_limiter)
            sr = client.search(body)
            results = [strip_sensitive(r) for r in client.fetch(sr, max_results)] if sr.ids else []
            total, from_cache = sr.total, False
            self.storage.save_search(league, qhash, req.to_dict(), body, sr.id, total, search_link, results)

        status(f"Scoring {len(results)} listings…", None)
        profile = self.profile()
        slot = SLOTS[req.slot].scorer_slot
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
        if s.get("debug_logging"):
            applog.dump_last_fetch({"league": league, "query": body, "total": total, "cached": from_cache,
                                    "results": results})
        rows, dropped = filter_budget(rows, budget_in_ex(req, rates))
        mismatched = flag_filter_mismatches(rows, results, body, self.scorer.mod_parser())
        rows = rank_rows(rows)
        return {"rows": [r.to_dict() for r in rows], "total": total, "shown": len(rows), "link": search_link,
                "cached": from_cache, "scorer": self.scorer.status(), "query": body,
                "build_loaded": profile is not None, "over_budget_dropped": dropped,
                "filter_mismatches": mismatched, "unreadable": broken}

    # ---------------------------------------------------------------- jobs (for the UI)
    def start_search(self, request: Dict[str, Any]) -> Dict[str, Any]:
        try:
            build_query(SearchRequest.from_dict(request))     # validate now so errors show immediately
        except QueryError as e:
            return {"error": str(e)}
        if not self._busy.acquire(blocking=False):
            return {"error": "A search is already running."}
        job = Job(id=uuid.uuid4().hex)
        self.jobs[job.id] = job

        def status(msg: str, wait: Optional[float] = None) -> None:
            job.message, job.wait_s = msg, wait

        def work() -> None:
            try:
                job.result = self.run_search(request, status)
                job.state, job.message, job.wait_s = "done", f"Done: {job.result['shown']} listings scored", None
            except (TradeApiError,) as e:
                job.state, job.error, job.error_kind = "error", str(e), e.kind
            except RateLimitHalted as e:
                job.state, job.error, job.error_kind = "error", str(e), "rate_limit"
            except TransportError as e:
                job.state, job.error, job.error_kind = "error", str(e), "transport"
            except (QueryError, pob.PobError) as e:
                job.state, job.error, job.error_kind = "error", str(e), "input"
            except Exception as e:  # keep the UI alive whatever happens
                applog.log.exception("search failed: %s", request)
                job.state, job.error, job.error_kind = "error", f"Unexpected error: {e!r}", "bug"
            finally:
                self._busy.release()

        if self.run_async:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()
        return {"job_id": job.id}

    def job_status(self, job_id: str) -> Dict[str, Any]:
        job = self.jobs.get(job_id)
        return job.to_dict() if job else {"state": "error", "error": "Unknown job"}

    def load_leagues(self) -> List[Dict[str, Any]]:
        client = TradeClient(self.transport, self.settings()["league"], search_limiter=self.search_limiter,
                             fetch_limiter=self.fetch_limiter, data_limiter=self.data_limiter)
        return client.leagues()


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


class _LimitedTransport:
    """Applies a RateLimiter to an arbitrary transport (used for the character endpoints)."""

    def __init__(self, transport: Transport, limiter: RateLimiter):
        self.transport, self.limiter = transport, limiter

    def request(self, method: str, path: str, body: Optional[dict] = None):
        self.limiter.acquire()
        resp = self.transport.request(method, path, body)
        self.limiter.record_response(resp.status, resp.headers)
        return resp
