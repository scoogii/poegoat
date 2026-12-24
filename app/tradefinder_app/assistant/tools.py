"""Claude tools wired to PoeGoat's own services. Each run() returns (result JSON for Claude,
is_error, card for the chat UI or None). Nothing here buys, whispers or travels."""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..trade.cancel import CancelToken
from ..trade.client import DEFAULT_MAX_RESULTS, FIRST_PAGE
from ..service import restrictive_filters
from ..trade.query import QueryError, SearchRequest
from ..trade.stats import SLOTS, STAT_ALIASES, STATS
from ..trade.weights import WEIGHT_IDS

GEAR_SLOTS = ["Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt", "Weapon 1"]
TRADE_SLOTS = [k for k in SLOTS if k != "any"]
TOP_N_DEFAULT, TOP_N_MAX = 5, 8
MAX_SEARCHES = 4          # search_trade calls per question (enforced below; also stated in the system prompt)
BEST_RESULTS = DEFAULT_MAX_RESULTS   # sort=best fetches and scores this many (2 fetch calls through the limiter)

_STATS_DOC = ", ".join(sorted(STATS))
_WEIGHT_DOC = ", ".join(sorted(WEIGHT_IDS))
# Slots incl. weapon set 2 (PoB names: "Weapon 1 Swap" is the main hand of weapon set 2)
SET_SLOTS = ["Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap"]
NEEDS_SLOTS = GEAR_SLOTS + SET_SLOTS
SHEET_SECTIONS = ["all", "items", "skills", "passives", "stats", "config"]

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
         "slot": {"type": "string", "enum": NEEDS_SLOTS,
                  "description": "PoB slot name; 'Weapon 1 Swap' is weapon set 2"}}, "required": ["slot"]}},
    {"name": "get_character_detail",
     "description": "The player's WHOLE character from their PoB export as compact text, summary first. Sections: "
                    "items = every equipped item in every slot incl. weapon set 2 (Weapon 1 Swap), flasks, charms, "
                    "jewels and runes/soul cores, with full mod text grouped implicit/rune/enchant/explicit/corrupted, "
                    "base, rarity, item level, quality, sockets, requirements and weapon base stats; skills = every "
                    "skill group with active gem, supports, levels, quality, enabled flags, the weapon sets it is used "
                    "with and the main skill; passives = ascendancy nodes, keystones and notables by name with "
                    "their stats, weapon-set-only passives with totals, jewel sockets; stats = every number PoB "
                    "exported (for the main skill); config = PoB configuration options; all = everything. Use it "
                    "whenever you need a detail the system prompt doesn't have.",
     "input_schema": {"type": "object", "properties": {
         "section": {"type": "string", "enum": SHEET_SECTIONS, "description": "default all"}}}},
    {"name": "pob_compare_item",
     "description": "EXACT before/after numbers from Path of Building's own calculation engine, run on the player's "
                    "build with ONE item put in ONE slot: DPS of the relevant skill(s) (for a weapon: the damage "
                    "skills that use that weapon set, calculated with that set active; or the skill you name), "
                    "effective HP, max hit taken, life/ES/mana, unreserved Spirit, armour/evasion, resistances and "
                    "attributes, each as 'before → after (±%)'. Use it for every weapon, damage or EHP question and "
                    "quote its numbers. Weapon set 2 is slot 'Weapon 1 Swap'. Item: listing_id from search_trade, or "
                    "item text (in-game Ctrl+C or PoB item text). If it returns engine 'approximate scorer', PoB "
                    "couldn't run: say so and do not give DPS or EHP numbers.",
     "input_schema": {"type": "object", "properties": {
         "slot": {"type": "string", "enum": NEEDS_SLOTS, "description": "PoB slot to put the item in"},
         "listing_id": {"type": "string", "description": "a listing_id from search_trade in this chat"},
         "item": {"type": "string", "description": "item text, if there's no listing_id"},
         "skill": {"type": "string", "description": "skill to calculate, e.g. 'Oil Grenade'; default: the damage "
                                                    "skills of that weapon set, or PoB's main skill"}},
         "required": ["slot"]}},
    {"name": "search_trade",
     "description": "Only when the user wants to buy or replace an item. Runs a REAL search on the official PoE2 trade site through the user's signed-in PoeGoat window "
                    "(rate-limited, the same as clicking Search in Trade Finder), scores every listing 0-10 against "
                    "the build and returns the best N with score, verdict, reasons, price (and price in exalted), "
                    "listing_id and an open_link the USER can click. It never buys anything. "
                    "sort='best' (default) is like Path of Building's 'Find better item': the site ranks listings by "
                    "a weighted sum of the stats that matter for this build and slot (weights from the build, for "
                    "weapons calibrated with Path of Building's DPS), within max_price_ex, so you get the BEST items "
                    "in budget, not the cheapest junk that barely meets the minimums. It fetches the top "
                    f"{BEST_RESULTS}, scores all of them (weapons also get Path of Building's DPS change), ranks them "
                    "and returns the weights it used. sort='cheapest' sorts by price: only when the user asks for "
                    "the cheapest item that meets the stats. Stats are hard minimums (or {min, max}); with sort=best "
                    "keep them to what's truly required (the weights do the ranking). If the user isn't "
                    "signed in it returns error not_signed_in: then ask the user to click 'Open sign-in window' "
                    "(bottom left) and sign in. It CAN search uniques: pass unique_name (e.g. 'Redemption') to "
                    "compare rolls. "
                    f"Stat names: {_STATS_DOC}.",
     "input_schema": {"type": "object", "properties": {
         "slot": {"type": "string", "enum": TRADE_SLOTS, "description": "item slot / category to search"},
         "stats": {"type": "object",
                   "additionalProperties": {"anyOf": [{"type": "number"},
                                                      {"type": "object", "properties": {
                                                          "min": {"type": "number"}, "max": {"type": "number"}}}]},
                   "description": "stat name -> minimum, or {\"min\": x, \"max\": y}, e.g. "
                                  "{\"life\": 80, \"chaos_res\": {\"min\": 15}}"},
         "max_req_level": {"type": "integer", "minimum": 1, "maximum": 100,
                           "description": "only items a character of this level can equip"},
         "min_pdps": {"type": "number", "description": "weapons: minimum physical damage per second"},
         "for_other_character": {"type": "boolean", "description": "true when the item is NOT for the character loaded "
                                 "in PoeGoat (e.g. a new character being levelled). Nothing is scored against, or "
                                 "filtered for, the loaded build: judge the mods, pdps and price yourself. "
                                 "sort=best then needs your own weights"},
         "unique_name": {"type": "string", "description": "search ONE unique by its exact name, e.g. 'Redemption' "
                                                          "(rarity becomes unique; combine with stats such as "
                                                          "phys_local to find better rolls)"},
         "base_type": {"type": "string", "description": "exact base type, e.g. 'Trarthan Cannon', 'Amethyst Ring'"},
         "rarity": {"type": "string", "enum": ["nonunique", "unique", "any"],
                    "description": "default nonunique (rare/magic/normal); 'unique' for uniques"},
         "max_price_ex": {"type": "number", "description": "budget in exalted orbs (exalted-equivalent); omit for no budget"},
         "instant_buyout": {"type": "boolean", "description": "only instant buyout (merchant) listings; default true"},
         "top_n": {"type": "integer", "minimum": 1, "maximum": TOP_N_MAX, "description": "how many to return (default 5)"},
         "target_slot": {"type": "string", "enum": NEEDS_SLOTS,
                         "description": "the equipped item to score against, e.g. 'Weapon 1 Swap' for a weapon "
                                        "set 2 (swap) weapon, 'Ring 2'; default: chosen from the category"},
         "pob_dps": {"type": "boolean", "description": "weapons only, sort=cheapest: also run Path of Building on the "
                                                        "top results for the exact DPS change (sort=best weapons "
                                                        "always get it)"},
         "sort": {"type": "string", "enum": ["best", "cheapest"],
                  "description": "best (default): the best items for this build within the budget, ranked by a "
                                 "weighted sum of build-relevant stats; cheapest: by price (only when the user "
                                 "wants the cheapest)"},
         "weights": {"type": "object", "additionalProperties": {"type": "number"},
                     "description": "sort=best only: override or add stat weights, stat name -> importance "
                                    "(1 = average, 2 = twice as important, 0 = ignore). Merged over the build's "
                                    f"own weights. Weightable: {_WEIGHT_DOC}"},
         "keep_res_capped": {"type": "boolean", "description": "add the resistance minimums that keep your caps when "
                                                                "this item replaces the current one (default: true "
                                                                "with sort=best)"}},
         "required": ["slot"]}},
    {"name": "make_trade_link",
     "description": "Builds a prefilled trade-site search link (no request is made) for the same parameters as "
                    "search_trade. Use it when the user wants to browse themselves or isn't signed in.",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "object", "description": "same fields as search_trade: slot, stats, unique_name, base_type, "
                                                   "rarity, max_price_ex, instant_buyout, sort, weights, target_slot, "
                                                   "max_req_level, min_pdps, for_other_character",
                   "properties": {"slot": {"type": "string", "enum": TRADE_SLOTS},
                                  "stats": {"type": "object"},
                                  "unique_name": {"type": "string"}, "base_type": {"type": "string"},
                                  "rarity": {"type": "string", "enum": ["nonunique", "unique", "any"]},
                                  "max_price_ex": {"type": "number"}, "instant_buyout": {"type": "boolean"},
                                  "sort": {"type": "string", "enum": ["best", "cheapest"]},
                                  "weights": {"type": "object"}, "target_slot": {"type": "string"},
                                  "max_req_level": {"type": "integer"}, "min_pdps": {"type": "number"},
                                  "for_other_character": {"type": "boolean"}},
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
                    "Spirit. Weapon set 2 slots ('Weapon 1 Swap') are checked on the character while that set is "
                    "active (weapon_sets). When Path of Building's engine is available the result also has 'pob': "
                    "exact DPS/EHP/res/attributes before → after for all item changes together; quote those. "
                    "Change forms: {\"slot\": \"Ring 1\", \"listing_id\": \"<id from search_trade>\"}; "
                    "{\"slot\": \"Belt\", \"item\": \"<item text>\"}; {\"slot\": \"Amulet\", \"item\": null} (remove); "
                    "{\"slot\": \"Helmet\", \"rune_add\": \"+12% to Lightning Resistance\", \"rune_remove\": \"...\"}; "
                    "{\"stats\": {\"lightning_res\": 10}} for passives or other manual tweaks.",
     "input_schema": {"type": "object", "properties": {
         "changes": {"type": "array", "items": {"type": "object"}, "minItems": 1,
                     "description": "all proposed changes together"}}, "required": ["changes"]}},
]


TREE_TOOL_DEFS: List[Dict[str, Any]] = [
    {"name": "get_tree",
     "description": "The player's WHOLE allocated passive tree from their PoB export: points used/available (PoB's "
                    "count: level - 1 + 24 quest points), ascendancy points, weapon-set points, every area of the "
                    "tree (notable clusters with the path into them: notables/keystones with their stats, small "
                    "passives grouped by name with counts, points), keystones, ascendancy nodes, weapon-set-only "
                    "passives with totals, jewel sockets and their jewels, attribute node picks. Use it for any "
                    "passive tree question.",
     "input_schema": {"type": "object", "properties": {}}},
    {"name": "diff_builds",
     "description": "Compares the player's build (or `base`) with another build: tree (nodes only in each, grouped "
                    "into clusters named by their notables, with points), ascendancy, gear per slot (item names and "
                    "key mod differences), skills (gems, supports, levels, quality, weapon sets: added/removed/"
                    "changed) and every PoB stat with deltas. `reference`: 'ref:<name>' (a reference build the user "
                    "added), 'snapshot:<id>' (a saved snapshot: how the build looked earlier), or 'paste:<id>' (a PoB code the user pasted into the chat). "
                    "Call with no reference to list what's available.",
     "input_schema": {"type": "object", "properties": {
         "reference": {"type": "string", "description": "ref:<name> | snapshot:<id> | paste:<id>. Never put a PoB code itself here."},
         "base": {"type": "string", "description": "default 'me' (the build now); or snapshot:<id> to compare two "
                                                  "snapshots"}}}},
    {"name": "simulate_respec",
     "description": "RESPEC SIMULATOR on Path of Building's own engine: allocates `add` and refunds `remove` on the "
                    "player's tree and returns PoB's exact before → after: DPS of each damage skill with its weapon "
                    "set, EHP, max hits, life, armour, resistances, attributes, Spirit, regen. Passives in `add` are "
                    "connected automatically by their cheapest path (path_added lists those nodes and they cost "
                    "points). It validates the tree (BFS from the class start): added nodes must connect, removals "
                    "must not disconnect other passives (orphans are listed; pass remove_orphans=true to refund them "
                    "too), points must stay within what the player has. Names or node ids; ambiguous names (many "
                    "'Armour' smalls) resolve to the nearest reachable node, so prefer notable names or ids. Returns "
                    "points added/refunded and the refund cost (gold in PoE2 1.0, shown as an estimate).",
     "input_schema": {"type": "object", "properties": {
         "add": {"type": "array", "items": {"type": ["string", "integer"]},
                 "description": "notables/keystones/nodes to allocate (names or ids)"},
         "remove": {"type": "array", "items": {"type": ["string", "integer"]},
                    "description": "allocated nodes to refund (names or ids)"},
         "remove_orphans": {"type": "boolean", "description": "also refund nodes the removals disconnect"},
         "attributes": {"type": "object", "additionalProperties": {"type": "string", "enum": ["str", "dex", "int"]},
                        "description": "attribute passives (+5): node id -> str/dex/int. Added ones default to str; an "
                                       "allocated one is switched to the new pick, with add/remove left empty if "
                                       "that's the only change"}}}},
    {"name": "fix_attributes",
     "description": "Use when Str, Dex or Int is too low for a skill, gem or item. Shows each attribute against what "
                    "the build requires, and the cheapest fix with the passive tree alone: switching attribute "
                    "passives (+5 each, any attribute) from one with points to spare, then adding nearby ones. "
                    "Checked in Path of Building. No trade search needed.",
     "input_schema": {"type": "object", "properties": {
         "needs": {"type": "object", "additionalProperties": {"type": "number"},
                   "description": "only for something not in the synced build yet: the total it needs, e.g. {\"dex\": 90}"}}}},
    {"name": "find_path",
     "description": "The cheapest path of unallocated passives from the player's tree to a notable/keystone/node: "
                    "the nodes in order and the point cost, e.g. 'Heavy Armour: path 3 points'. Use before proposing "
                    "a respec, then check it with simulate_respec.",
     "input_schema": {"type": "object", "properties": {
         "notable": {"type": "string", "description": "notable/keystone name or node id"}}, "required": ["notable"]}},
    {"name": "suggest_respec",
     "description": "Finds respecs that raise the goal, measured in Path of Building: adds each cluster of a reference "
                    "build that the player lacks (or nearby notables) to measure its gain, refunds each removable "
                    "branch of the player's tree to measure its loss, then recalculates the best combinations "
                    "together. Returns up to 4 suggestions with nodes to add and remove, points, refund cost and PoB "
                    "before → after (EHP, armour, max hit, DPS per skill), plus the least valuable passives. Takes "
                    "10-20 s the first time (cached per build).",
     "input_schema": {"type": "object", "properties": {
         "goal": {"type": "string", "enum": ["ehp", "dps", "balanced"]},
         "reference": {"type": "string", "description": "ref:<name>, snapshot:<id> or paste:<id> (never the code itself); default: the most "
                                                        "similar reference build, else nearby notables"}},
         "required": ["goal"]}},
]
TOOL_DEFS = TOOL_DEFS + TREE_TOOL_DEFS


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
        lo = hi = None
        if isinstance(v, dict):
            lo, hi = v.get("min"), v.get("max")
        elif v is not None:
            lo = v
        stats.append({"key": key, "min": None if lo is None else float(lo),
                      "max": None if hi is None else float(hi)})
    name = str(q.get("unique_name") or "").strip() or None
    base = str(q.get("base_type") or "").strip() or None
    rarity = str(q.get("rarity") or "").lower() or ("unique" if name else "nonunique")
    if rarity not in ("nonunique", "unique", "any"):
        raise QueryError("rarity must be nonunique, unique or any")
    if name and rarity == "nonunique":
        rarity = "unique"                       # a unique's name only matches uniques
    out = {"slot": slot, "stats": stats, "max_price": q.get("max_price_ex"), "currency": None,
           "instant_only": q.get("instant_buyout", True) is not False, "rarity": rarity}
    if name:
        out["name"] = name
    if base:
        out["base_type"] = base
    if q.get("target_slot"):
        out["target_slot"] = str(q["target_slot"])
    sort = str(q.get("sort") or "best").lower()
    if sort not in ("best", "cheapest"):
        raise QueryError("sort must be best or cheapest")
    out["sort"] = sort
    if sort == "best":
        weights = {}
        for k, v in (q.get("weights") or {}).items():
            key = _stat_key(k)
            if key not in WEIGHT_IDS:
                raise QueryError(f"can't weight {k!r}; weightable stats: {_WEIGHT_DOC}")
            weights[key] = float(v)
        out["weights"] = weights
    for src, dst in (("max_req_level", "max_req_level"), ("min_pdps", "min_pdps")):
        if q.get(src):
            out[dst] = q[src]
    if q.get("for_other_character"):
        out["ignore_build"] = True
        out.pop("target_slot", None)
        if sort == "best" and not out["weights"]:
            out["sort"] = "cheapest"
    keep = q.get("keep_res_capped")
    out["keep_caps"] = not out.get("ignore_build") and ((sort == "best") if keep is None else bool(keep))
    return out


def _pob_rank(r: Dict[str, Any]):
    """Weapons in a best search: requirement fails last, then Path of Building's DPS change, then score."""
    dps = (r.get("pob") or {}).get("dps_change_pct")
    return (bool(r.get("fails")) or bool(r.get("filter_mismatch")), dps is None, -(dps or 0.0), -(r.get("score") or 0.0))


def _weights_for_claude(w: Dict[str, Any]) -> Dict[str, Any]:
    """The weights a best search used, compact, so Claude can say what it optimised for."""
    if not w.get("active"):
        return {"note": w.get("note")}
    why = w.get("why") or {}
    out: Dict[str, Any] = {"source": w.get("source_label"), "for_slot": w.get("slot"),
                           "compared_with": w.get("current"),
                           "weights": [dict({"stat": x["key"], "weight": x["weight"]},
                                            **({"why": why[x["key"]]} if why.get(x["key"]) else {}))
                                       for x in w.get("weights") or []],
                           "min_weighted_total": w.get("min")}
    if w.get("notes"):
        out["notes"] = w["notes"][:3]
    if w.get("note"):
        out["note"] = w["note"]
    return out


class ToolRunner:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.searches = 0
        self.stop: Optional[threading.Event] = None    # what cancels a search; None = Ask Claude's Stop
        self.pastes: Dict[str, str] = {}      # set by ChatSession: paste:<id> -> PoB code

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
                "quest_spirit_added": ov.get("quest_spirit") or 0, "league": s.get("league"),
                "currency": {"ex_per_divine": rates["divine"], "ex_per_chaos": rates["chaos"], "source": rates["source"]},
                "stats_note": ov.get("stats_note"), "weapon_sets": self._weapon_sets(),
                "pob_engine": self._pob().status().get("available")}, None

    def _weapon_sets(self) -> List[Dict[str, Any]]:
        prof = self.ctx.trade.profile()
        if prof is None or getattr(self.ctx.trade.scorer, "mode", "") != "internal":
            return []
        p, m = prof["p"], self.ctx.trade.scorer.mod
        out = []
        for ws in p.weapon_sets():
            weps = [f"{s}: {p.slots[s].label}" for s in (m.weapon_set_slot("Weapon 1", ws), m.weapon_set_slot("Weapon 2", ws))
                    if p.slots.get(s)]
            out.append({"set": ws, "weapons": weps, "skills": p.set_skills(ws),
                        "pob_stats_are_for_this_set": ws == p.computed_weapon_set})
        return out

    def _t_get_slot_needs(self, a, progress):
        ov = self.ctx.trade.character_overview()
        slot = a.get("slot")
        for n in ov.get("needs", []):
            if n["slot"] == slot:
                return {"slot": slot, "current_item": n.get("current"), "current_mods": n.get("current_summary"),
                        "needs": n.get("lines")}, None
        prof, sc = self.ctx.trade.profile(), self.ctx.trade.scorer
        if prof is not None and slot in NEEDS_SLOTS and getattr(sc, "mode", "") == "internal":
            it = prof["p"].slots.get(slot)
            lines, _q = sc.mod.slot_needs(prof["p"], slot, prof.get("bench"))
            return {"slot": slot, "current_item": it.label if it else None,
                    "current_mods": it.summary(6) if it else "", "needs": lines}, None
        return {"error": f"no data for slot {slot!r}", "slots": [n["slot"] for n in ov.get("needs", [])]}, None

    def _pob(self):
        svc = getattr(self.ctx, "pob", None)
        if svc is None:
            from ..pobcompare import PobService
            svc = self.ctx.pob = PobService(self.ctx.trade)
        return svc

    def _t_get_character_detail(self, a, progress):
        section = str(a.get("section") or "all").lower()
        if section not in SHEET_SECTIONS:
            return {"error": f"unknown section {section!r}; use one of {', '.join(SHEET_SECTIONS)}"}, None
        t = self.ctx.trade
        prof = t.profile()
        if prof is None:
            return {"error": "no_build", "message": "No build yet: ask the user to paste their PoB code."}, None
        progress("Reading your character…")
        text = t.scorer.character_sheet_text(prof, section)
        if text is None:
            return {"error": "the scorer isn't available, so the character sheet can't be read"}, None
        out = {"section": section, "sheet": text}
        if t.settings().get("last_sync_source") == "account":
            out["note"] = ("Gear was synced from the account after the PoB import; this sheet shows the PoB export's "
                           "items, stats and skills.")
        return out, None

    def _t_pob_compare_item(self, a, progress):
        slot = a.get("slot")
        if not slot:
            return {"error": "slot is required"}, None
        if not a.get("listing_id") and not a.get("item"):
            return {"error": "give listing_id (from search_trade) or item text"}, None
        progress("Calculating in Path of Building…")
        try:
            r = self._pob().compare_item(slot, item=a.get("item"), listing_id=a.get("listing_id"),
                                         skill=a.get("skill") or None)
        except ValueError as e:
            return {"error": str(e)}, None
        card = None
        if r.get("damage"):
            card = {"type": "pob_compare", "slot": r.get("slot"), "candidate": r.get("candidate"),
                    "replaces": r.get("replaces"), "damage": r["damage"], "defence": r.get("defence_and_attributes")}
        return r, card

    def _signed_in(self) -> bool:
        sh = getattr(self.ctx, "shell", None)
        try:
            return bool(sh and sh.signin_status().get("logged_in"))
        except Exception:
            return False

    def _unique_base(self, req: Dict[str, Any]) -> Dict[str, Any]:
        """The trade site matches a unique by name + base; fill the base from poe.ninja when we know it."""
        if req.get("name") and not req.get("base_type"):
            db = getattr(getattr(self.ctx, "prices", None), "db", None)
            try:
                e = db.find_unique(req["name"], "") if db is not None else None
            except Exception:
                e = None
            if e and e.get("base"):
                req["base_type"] = e["base"]
        return req

    def _t_search_trade(self, a, progress):
        req = self._unique_base(build_request(a))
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
        best = req.get("sort") == "best"
        progress("Searching trade for the best items for your build…" if best else "Searching trade…")
        # Same queue and limiter as the Trade Finder page; Stop in the chat cancels it at once.
        stop = self.stop or getattr(getattr(self.ctx, "claude", None), "_cancel", None)
        token = CancelToken(stop) if isinstance(stop, threading.Event) else CancelToken()
        res = self.ctx.trade.run_search(req, lambda m, w=None: progress(m), token=token,
                                        max_results=BEST_RESULTS if best else FIRST_PAGE)
        best = res.get("sort") == "best"               # falls back to price when there are no weights
        rows = res["rows"]
        pob_note, ranked_by = None, "score" if best else "score (from the cheapest listings)"
        weapon = any(self._is_weapon_slot(r.get("scored_slot")) for r in rows)
        if not req.get("ignore_build") and ((best and weapon) or a.get("pob_dps")
                                            or self.ctx.trade.settings().get("pob_listing_dps")):
            progress("Checking weapon DPS in Path of Building…")
            try:
                self._pob().annotate_rows(rows, limit=len(rows) if best else top)
            except Exception as e:                    # the search results still count
                pob_note = f"Path of Building DPS check failed: {e}"
            if best and any((r.get("pob") or {}).get("dps_change_pct") is not None for r in rows):
                rows = sorted(rows, key=_pob_rank)
                ranked_by = "Path of Building DPS change (listings that fail a requirement last), then score"
        rows = rows[:top]
        if req.get("ignore_build"):
            ranked_by = "the weights you gave" if best else "price"
        out = [{"listing_id": r["listing_id"], "name": r["name"] or r["base"], "base": r["base"],
                "score": r["score"], "verdict": r["verdict"], "summary": r["summary"],
                "reasons": r["reasons"][:6], "price": f"{r['price_amount']} {r['price_currency']}",
                "price_ex": None if r["price_ex"] is None else round(r["price_ex"], 1),
                "scored_against": r["scored_slot"], "replaces": r.get("replaces"), "mods": r["mods"][:10],
                "req_level": r.get("req_level"), **self._weapon_dps(r["listing_id"]),
                "open_link": r["open_link"], **({"pob": r["pob"]} if r.get("pob") else {})}
               for r in rows]
        how = ("by your weights" if req.get("ignore_build") else "best for your build") if best else "cheapest first"
        card = {"type": "listings", "title": f"{SLOTS[req['slot']].label}: {len(rows)} best of {res['total']} "
                                             f"({how})", "rows": rows, "link": res["link"]}
        extra: Dict[str, Any] = {"searches_left": MAX_SEARCHES - self.searches,
                                 "sort": "best" if best else "cheapest", "ranked_by": ranked_by,
                                 "scored": res.get("fetched")}
        w = res.get("weights")
        if w:
            extra["weights"] = _weights_for_claude(w)
            if w.get("active"):
                card["weights"] = w.get("text")
        if pob_note:
            extra["pob_note"] = pob_note
        if not res["total"]:
            extra["zero_results"] = {"note": "No listing matches all filters. Loosen ONE of these (most likely "
                                             "culprit first) or drop it, then search again.",
                                     "most_restrictive": restrictive_filters(SearchRequest.from_dict(req))}
        return {"total_on_site": res["total"], "shown": len(out), "cached": res["cached"], **extra,
                "build_loaded": res["build_loaded"], "results": out,
                "note": "Buying is the user's click: they open the listing and click Travel to Hideout themselves."}, card

    def _weapon_dps(self, listing_id: str) -> Dict[str, Any]:
        """The trade site's own numbers for a weapon (extended.dps / pdps)."""
        hit = self.ctx.trade._listing_cache.get(str(listing_id))
        ext = ((hit[0].get("item") or {}).get("extended") if hit else None) or {}
        return {k: ext[k] for k in ("pdps", "dps") if isinstance(ext, dict) and isinstance(ext.get(k), (int, float))}

    def _is_weapon_slot(self, slot: Optional[str]) -> bool:
        m = getattr(self.ctx.trade.scorer, "mod", None)
        return bool(slot and m is not None and hasattr(m, "slot_weapon_set") and m.slot_weapon_set(slot))

    def _t_make_trade_link(self, a, progress):
        q = a.get("query") if isinstance(a.get("query"), dict) else a
        p = self.ctx.trade.preview(self._unique_base(build_request(q)))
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

    # ------------------------------------------------------------------ passive tree (v0.4.6)
    def _treesvc(self):
        svc = getattr(self.ctx, "tree", None)
        if svc is None:
            from ..treeservice import TreeService
            svc = self.ctx.tree = TreeService(self.ctx.trade, self._pob())
        svc.pastes = self.pastes                      # PoB codes pasted into this chat (paste:<id>)
        return svc

    def _t_get_tree(self, a, progress):
        progress("Reading your passive tree…")
        svc = self._treesvc()
        s = svc.summary()
        return {"tree": svc.summary_text(s), "points": s["points"]}, None

    def _t_diff_builds(self, a, progress):
        svc = self._treesvc()
        ref = str(a.get("reference") or "").strip()
        if not ref:
            return {"error": "give reference", "available": svc.references()[:30]}, None
        progress("Comparing builds…")
        d = svc.diff(ref, a.get("base") or "me")
        card = {"type": "diff", "a": d["labels"]["a"], "b": d["labels"]["b"],
                "only_a": [(c["name"], c["points"]) for c in d["tree"]["only_a"]][:6],
                "only_b": [(c["name"], c["points"]) for c in d["tree"]["only_b"]][:6],
                "stats": [x for x in d["stats"] if x.get("key") and x.get("delta")][:10]}
        return {"labels": d["labels"], "diff": d["text"]}, card

    def _t_simulate_respec(self, a, progress):
        add, rem = a.get("add") or [], a.get("remove") or []
        if not add and not rem and not a.get("attributes"):
            return {"error": "give add, remove and/or attributes"}, None
        progress("Simulating the respec in Path of Building…")
        r = self._treesvc().simulate(add, rem, a.get("attributes"), bool(a.get("remove_orphans")))
        card = None
        if r.get("ok") and isinstance(r.get("pob"), dict) and r["pob"].get("damage") is not None:
            card = {"type": "respec", "title": "Respec: " + (" + ".join(x["name"] for x in r["add"]) or
                                                           ("switch attribute passives" if r.get("switched") else ""))
                    + (" / drop " + ", ".join(x["name"] for x in r["remove"][:4]) if r["remove"] else ""),
                    "points_added": r["points"]["added"], "points_refunded": r["points"]["refunded"],
                    "pob": r["pob"], "add": [x["name"] for x in r["add"] + r["path_added"]],
                    "remove": [x["name"] for x in r["remove"]]}
        return r, card

    def _t_fix_attributes(self, a, progress):
        progress("Working out the attributes on your tree…")
        return self._treesvc().fix_attributes(a.get("needs")), None

    def _t_find_path(self, a, progress):
        progress("Finding the path on the tree…")
        return self._treesvc().find_path(a.get("notable")), None

    def _t_suggest_respec(self, a, progress):
        progress("Measuring respec options in Path of Building…")
        r = self._treesvc().suggest(a.get("goal") or "balanced", a.get("reference") or None, progress=progress)
        card = None
        if r.get("suggestions"):
            card = {"type": "respec_suggestions", "goal": r["goal"], "reference": r.get("reference"),
                    "suggestions": [{k: s[k] for k in ("title", "points_added", "points_refunded", "pob", "add_names",
                                                       "remove_names", "summary")} for s in r["suggestions"]]}
        return r, card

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
        if r.get("weapon_sets"):
            out["weapon_sets"] = [{"set": w["set"], "ok": w["ok"], "skills": w["skills"], "delta": w["delta"],
                                   "note": w["note"]} for w in r["weapon_sets"]]
        progress("Calculating the plan in Path of Building…")
        try:
            out["pob"] = self._pob().plan_numbers(expanded)
        except Exception as e:
            out["pob"] = {"available": False, "note": f"Path of Building couldn't run ({e}); approximate numbers only"}
        card = {"type": "plan", "ok": r["ok"], "score": r["score"], "sheet": sheet,
                "violations": out["violations"], "changes": out["changes"]}
        return out, card
