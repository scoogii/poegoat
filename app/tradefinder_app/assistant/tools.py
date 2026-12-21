"""Claude tools wired to PoeGoat's own services. Each run() returns (result JSON for Claude,
is_error, card for the chat UI or None). Nothing here buys, whispers or travels."""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..trade.cancel import CancelToken
from ..trade.client import FIRST_PAGE
from ..service import restrictive_filters
from ..trade.query import QueryError, SearchRequest
from ..trade.stats import SLOTS, STAT_ALIASES, STATS

GEAR_SLOTS = ["Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt", "Weapon 1"]
TRADE_SLOTS = [k for k in SLOTS if k != "any"]
TOP_N_DEFAULT, TOP_N_MAX = 5, 8
MAX_SEARCHES = 4          # search_trade calls per question (enforced below; also stated in the system prompt)

_STATS_DOC = ", ".join(sorted(STATS))

TOOL_DEFS: List[Dict[str, Any]] = [
    {"name": "get_build_summary",
     "description": "Returns the player's current build from their Path of Building import: class, ascendancy, "
                    "level, main skills, key stats (life, ES, EHP, armour, each resistance, Str/Dex/Int vs "
                    "requirements, Spirit vs reserved incl. quest Spirit), blockers, the number of reference builds, "
                    "the trade league and currency rates (ex per divine/chaos). Call it first when you need numbers.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "get_slot_needs",
     "description": "What one gear slot must keep or should gain, from the scorer: resistances that are load-bearing "
                    "for the caps, life target (vs reference builds), chaos res, attributes, plus the item "
                    "currently equipped there. Use before searching for that slot.",
     "input_schema": {"type": "object", "properties": {
         "slot": {"type": "string", "enum": GEAR_SLOTS, "description": "PoB slot name"}}, "required": ["slot"]}},
    {"name": "search_trade",
     "description": "Runs a REAL search on the official PoE2 trade site through the user's signed-in PoeGoat window "
                    "(rate-limited, the same as clicking Search in Trade Finder), scores every listing 0-10 against "
                    "the build and returns the best N with score, verdict, reasons, price (and price in exalted), "
                    "listing_id and an open_link the USER can click. It never buys anything. If the user isn't "
                    "signed in it returns error not_signed_in: then ask the user to click 'Open sign-in window' "
                    "(bottom left) and sign in. Stats are minimums; keep to 2-4 stats or nothing matches. "
                    f"Stat names: {_STATS_DOC}.",
     "input_schema": {"type": "object", "properties": {
         "slot": {"type": "string", "enum": TRADE_SLOTS, "description": "item slot / category to search"},
         "stats": {"type": "object", "additionalProperties": {"type": "number"},
                   "description": "stat name -> minimum, e.g. {\"life\": 80, \"chaos_res\": 15}"},
         "max_price_ex": {"type": "number", "description": "budget in exalted orbs (exalted-equivalent); omit for no budget"},
         "instant_buyout": {"type": "boolean", "description": "only instant buyout (merchant) listings; default true"},
         "top_n": {"type": "integer", "minimum": 1, "maximum": TOP_N_MAX, "description": "how many to return (default 5)"}},
         "required": ["slot"]}},
    {"name": "make_trade_link",
     "description": "Builds a prefilled trade-site search link (no request is made) for the same parameters as "
                    "search_trade. Use it when the user wants to browse themselves or isn't signed in.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "object", "description": "same fields as search_trade: slot, stats, max_price_ex, instant_buyout",
                   "properties": {"slot": {"type": "string", "enum": TRADE_SLOTS},
                                  "stats": {"type": "object", "additionalProperties": {"type": "number"}},
                                  "max_price_ex": {"type": "number"}, "instant_buyout": {"type": "boolean"}},
                   "required": ["slot"]}}, "required": ["query"]}},
    {"name": "price_check",
     "description": "Looks up an item's current price from poe.ninja (the data PoeGoat's price check uses): "
                    "currency, runes, uniques and other exchange items by exact name. Rares can't be priced this way.",
     "input_schema": {"type": "object", "properties": {
         "item_name": {"type": "string", "description": "e.g. 'Divine Orb', 'Greater Storm Rune', 'Headhunter'"}},
         "required": ["item_name"]}},
    {"name": "simulate_plan",
     "description": "What-if simulator on the FULL character. Applies all changes together (order doesn't matter) and "
                    "recomputes life, armour/evasion, every resistance (uncapped and capped, with overcap), chaos res, "
                    "Str/Dex/Int against all gem and gear requirements, and Spirit vs reserved (incl. quest Spirit). "
                    "Returns ok (true = no new or worse violations), the before/after numbers, each violation with "
                    "its exact shortfall (e.g. 'lightning 54%: needs +21'), per-change deltas, a 0-10 plan score "
                    "and fix suggestions naming slots that could carry the missing stat. MUST be called with the "
                    "whole set of changes before recommending anything that touches resistances, attributes or "
                    "Spirit. Change forms: {\"slot\": \"Ring 1\", \"listing_id\": \"<id from search_trade>\"}; "
                    "{\"slot\": \"Belt\", \"item\": \"<item text>\"}; {\"slot\": \"Amulet\", \"item\": null} (remove); "
                    "{\"slot\": \"Helmet\", \"rune_add\": \"+12% to Lightning Resistance\", \"rune_remove\": \"...\"}; "
                    "{\"stats\": {\"lightning_res\": 10}} for passives or other manual tweaks.",
     "input_schema": {"type": "object", "properties": {
         "changes": {"type": "array", "items": {"type": "object"}, "minItems": 1,
                     "description": "all proposed changes together"}}, "required": ["changes"]}},
]


def _stat_key(name: str) -> Optional[str]:
    n = str(name or "").strip().lower()
    if n in STATS:
        return n
    n2 = n.replace("_", " ")
    return STAT_ALIASES.get(n2) or STAT_ALIASES.get(n) or {"light_res": "lightning_res"}.get(n)


def build_request(q: Dict[str, Any]) -> Dict[str, Any]:
    slot = str(q.get("slot") or "").lower()
    if slot not in TRADE_SLOTS:
        raise QueryError(f"unknown slot {q.get('slot')!r}; use one of {', '.join(TRADE_SLOTS)}")
    stats = []
    for k, v in (q.get("stats") or {}).items():
        key = _stat_key(k)
        if not key:
            raise QueryError(f"unknown stat {k!r}; use one of {_STATS_DOC}")
        stats.append({"key": key, "min": None if v is None else float(v)})
    return {"slot": slot, "stats": stats, "max_price": q.get("max_price_ex"), "currency": None,
            "instant_only": q.get("instant_buyout", True) is not False, "rarity": "nonunique"}


class ToolRunner:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.searches = 0

    def begin_question(self) -> None:
        self.searches = 0

    @staticmethod
    def definitions() -> List[Dict[str, Any]]:
        return TOOL_DEFS

    def run(self, name: str, args: Dict[str, Any], progress: Callable[[str], None] = lambda m: None
            ) -> Tuple[str, bool, Optional[Dict[str, Any]]]:
        fn = getattr(self, "_t_" + str(name), None)
        if fn is None:
            return json.dumps({"error": f"unknown tool {name}"}), True, None
        try:
            data, card = fn(args or {}, progress)
            return json.dumps(data, default=str, ensure_ascii=False), bool(isinstance(data, dict) and data.get("error")), card
        except QueryError as e:
            return json.dumps({"error": str(e)}), True, None
        except Exception as e:    # report to Claude, keep the chat alive
            return json.dumps({"error": f"{e.__class__.__name__}: {e}"}), True, None

    # ------------------------------------------------------------------ tools
    def _t_get_build_summary(self, a, progress):
        t = self.ctx.trade
        ov = t.character_overview()
        if not ov.get("has_build"):
            return {"error": "no_build", "message": "No build yet: ask the user to paste their PoB code "
                                                     "(Sync character → Paste new PoB code)."}, None
        s = t.settings()
        stats = {}
        for r in ov.get("stats", []):
            if r.get("value") is None:
                continue
            e = {"value": round(r["value"], 1)}
            for k in ("req", "unreserved", "overcap", "bench", "bonus"):
                if r.get(k) is not None:
                    e[k] = round(r[k], 1) if isinstance(r[k], (int, float)) else r[k]
            stats[r["key"]] = e
        rates = t.rates.get()
        return {"class": ov.get("class"), "ascendancy": ov.get("ascendancy"), "level": ov.get("level"),
                "archetype": ov.get("archetype"), "main_skills": ov.get("main_skills"),
                "character_name": ov.get("character_name"), "stats": stats,
                "blockers": [b["text"] for b in ov.get("blockers", [])],
                "reference_builds": sum(1 for r in ov.get("refs", []) if r.get("used")),
                "quest_spirit_added": s.get("quest_spirit") or 0, "league": s.get("league"),
                "currency": {"ex_per_divine": rates["divine"], "ex_per_chaos": rates["chaos"], "source": rates["source"]},
                "stats_note": ov.get("stats_note")}, None

    def _t_get_slot_needs(self, a, progress):
        ov = self.ctx.trade.character_overview()
        slot = a.get("slot")
        for n in ov.get("needs", []):
            if n["slot"] == slot:
                return {"slot": slot, "current_item": n.get("current"), "current_mods": n.get("current_summary"),
                        "needs": n.get("lines")}, None
        return {"error": f"no data for slot {slot!r}", "slots": [n["slot"] for n in ov.get("needs", [])]}, None

    def _signed_in(self) -> bool:
        sh = getattr(self.ctx, "shell", None)
        try:
            return bool(sh and sh.signin_status().get("logged_in"))
        except Exception:
            return False

    def _t_search_trade(self, a, progress):
        req = build_request(a)
        if not self._signed_in():
            return {"error": "not_signed_in",
                    "message": "The user is not signed in to pathofexile.com in PoeGoat. Ask them to click "
                               "'Open sign-in window' (bottom left), sign in, then ask again. You can offer "
                               "make_trade_link meanwhile."}, None
        if self.searches >= MAX_SEARCHES:
            return {"error": "search_budget_used",
                    "message": f"Search budget for this question used ({MAX_SEARCHES} searches). Recommend from the "
                               "results you already have; the user can ask a follow-up for more searches."}, None
        self.searches += 1
        top = max(1, min(int(a.get("top_n") or TOP_N_DEFAULT), TOP_N_MAX))
        progress("Searching trade…")
        # Same queue and limiter as the Trade Finder page; Stop in the chat cancels it at once.
        stop = getattr(getattr(self.ctx, "claude", None), "_cancel", None)
        token = CancelToken(stop) if isinstance(stop, threading.Event) else CancelToken()
        res = self.ctx.trade.run_search(req, lambda m, w=None: progress(m), token=token,
                                        max_results=FIRST_PAGE)
        rows = res["rows"][:top]
        out = [{"listing_id": r["listing_id"], "name": r["name"] or r["base"], "base": r["base"],
                "score": r["score"], "verdict": r["verdict"], "summary": r["summary"],
                "reasons": r["reasons"][:6], "price": f"{r['price_amount']} {r['price_currency']}",
                "price_ex": None if r["price_ex"] is None else round(r["price_ex"], 1),
                "scored_against": r["scored_slot"], "replaces": r.get("replaces"), "mods": r["mods"][:10],
                "open_link": r["open_link"]}
               for r in rows]
        card = {"type": "listings", "title": f"{SLOTS[req['slot']].label}: {len(rows)} best of {res['total']}",
                "rows": rows, "link": res["link"]}
        extra: Dict[str, Any] = {"searches_left": MAX_SEARCHES - self.searches}
        if not res["total"]:
            extra["zero_results"] = {"note": "No listing matches all filters. Loosen ONE of these (most likely "
                                             "culprit first) or drop it, then search again.",
                                     "most_restrictive": restrictive_filters(SearchRequest.from_dict(req))}
        return {"total_on_site": res["total"], "shown": len(out), "cached": res["cached"], **extra,
                "build_loaded": res["build_loaded"], "results": out,
                "note": "Buying is the user's click: they open the listing and click Travel to Hideout themselves."}, card

    def _t_make_trade_link(self, a, progress):
        q = a.get("query") if isinstance(a.get("query"), dict) else a
        p = self.ctx.trade.preview(build_request(q))
        return {"link": p["link"], "note": "Prefilled search; nothing was requested from the site."}, \
            {"type": "link", "title": "Trade search link", "link": p["link"]}

    def _t_price_check(self, a, progress):
        name = str(a.get("item_name") or "").strip()
        prices = self.ctx.prices
        db = prices.db
        if not db.loaded:
            return {"error": "prices_not_loaded", "message": "poe.ninja prices aren't downloaded yet; try again in a minute."}, None
        progress("Checking poe.ninja…")
        e = db.find_exchange(name) or db.find_unique(name, "")
        if not e:
            from ..pricecheck.ninja import norm
            close = [v["name"] for k, v in list(db.exchange.items()) + list(db.u_by_name.items())
                     if norm(name) and norm(name)[:5] in k][:8]
            return {"error": "not_found", "message": f"No poe.ninja price for {name!r}.", "did_you_mean": close}, None
        rates = self.ctx.trade.rates.get()
        out = {"item": e["name"], "ex": round(e["ex"], 2), "divine": round(e["ex"] / rates["divine"], 3) if rates["divine"] else None,
               "league": db.league, "source": "poe.ninja", "updated": db.updated}
        if "count" in e:
            out["listings"] = e["count"]
        return out, None

    def _t_simulate_plan(self, a, progress):
        changes = a.get("changes")
        if not isinstance(changes, list) or not changes:
            return {"error": "changes must be a non-empty list"}, None
        progress("Simulating plan…")
        t = self.ctx.trade
        expanded = []
        for c in changes:
            c = dict(c) if isinstance(c, dict) else c
            if isinstance(c, dict) and c.get("listing_id") and "item" not in c:
                got = t._listing_cache.get(str(c["listing_id"]))
                if not got:
                    return {"error": f"listing {c['listing_id']} is not from a search in this session; search again"}, None
                c["item"] = got[0]
                c.setdefault("slot", got[1].get("scored_slot"))
                c.setdefault("label", f"{c['slot']} → {got[1].get('name') or got[1].get('base')}")
                c.pop("listing_id")
            expanded.append(c)
        r = t.simulate(expanded)
        b, af = r["before"], r["after"]
        sheet = {}
        for k in ("fire_res", "cold_res", "light_res", "chaos_res"):
            sheet[k] = {"before": round(b[k]["uncapped"]), "after": round(af[k]["uncapped"]), "cap": af[k]["cap"]}
        for k in ("str", "dex", "int"):
            sheet[k] = {"before": round(b[k]["value"]), "after": round(af[k]["value"]), "required": round(af[k]["req"])}
        sheet["spirit"] = {"before": round(b["spirit"]["value"]), "after": round(af["spirit"]["value"]),
                           "reserved": round(af["spirit"]["reserved"])}
        for k in ("life", "defence", "es", "mana"):
            sheet[k] = {"before": round(b[k]), "after": round(af[k])}
        out = {"ok": r["ok"], "plan_score": r["score"], "sheet": sheet,
               "violations": [{"text": v["text"], "new": v["new"], "worse": v["worse"], "shortfall": v["shortfall"]}
                              for v in r["violations"]],
               "changes": [{"label": c["label"], "delta": c["delta"]} for c in r["changes"]],
               "fixes": [{"violation": f["violation"], "slots": [s["text"] for s in f["slots"]], "other": f["other"]}
                         for f in r["fixes"]],
               "reasons": r["reasons"][:8], "notes": r["notes"]}
        card = {"type": "plan", "ok": r["ok"], "score": r["score"], "sheet": sheet,
                "violations": out["violations"], "changes": out["changes"]}
        return out, card
