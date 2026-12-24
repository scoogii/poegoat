"""Check a fetched listing against the stat filters of a trade2 query.

Used twice:
  * the demo mock site, to apply stat filters (and/count groups) like the real site does;
  * a light client-side sanity check: if a listing clearly misses a required "and" minimum,
    it's flagged "doesn't match filter" and ranked last.

Mod lines are parsed by the scorer (`parse_lines`: list[str] -> {scorer_key: value}), so values
are only judged for stats the scorer understands; unknown stats never cause a failure.
Pseudo ids sum every mod group (implicit, explicit, rune, ...) like the site's pseudo totals;
explicit ids only look at explicitMods.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

from .modtext import mod_texts
from .stats import STATS
from .weights import WEIGHT_IDS, CATEGORY_IDS

ParseFn = Callable[[List[str]], Dict[str, float]]

ALL_MOD_GROUPS = ("enchantMods", "implicitMods", "runeMods", "fracturedMods", "explicitMods", "desecratedMods",
                  "craftedMods", "mutatedMods")

# our stat key -> value from scorer-parsed stats (None = can't tell, never fails)
_FROM_SCORER: Dict[str, Callable[[Dict[str, float]], Optional[float]]] = {
    "life": lambda s: s.get("life", 0.0),
    "fire_res": lambda s: s.get("fire_res", 0.0),
    "cold_res": lambda s: s.get("cold_res", 0.0),
    "lightning_res": lambda s: s.get("light_res", 0.0),
    "chaos_res": lambda s: s.get("chaos_res", 0.0),
    "total_ele_res": lambda s: s.get("fire_res", 0.0) + s.get("cold_res", 0.0) + s.get("light_res", 0.0),
    "total_res": lambda s: sum(s.get(k, 0.0) for k in ("fire_res", "cold_res", "light_res", "chaos_res")),
    "mana": lambda s: s.get("mana", 0.0),
    "str": lambda s: s.get("str", 0.0),
    "dex": lambda s: s.get("dex", 0.0),
    "int": lambda s: s.get("int", 0.0),
    "spirit": lambda s: s.get("spirit", 0.0),
    "move_speed": lambda s: s.get("move_speed", 0.0),
    "stun_threshold": lambda s: s.get("stun_flat", 0.0),
    "life_pct": lambda s: s.get("life_pct", 0.0),
    "armour_flat": lambda s: s.get("armour_flat", 0.0),
    "fire_dmg": lambda s: s.get("fire_dmg", 0.0),
    "ignite_mag": lambda s: s.get("ignite_mag", 0.0),
    "added_fire_attacks": lambda s: s.get("added_fire_attacks", 0.0),
    "added_fire_local": lambda s: s.get("added_fire", 0.0),
    "added_phys_attacks": lambda s: s.get("added_phys_attacks", 0.0),
    "ele_dmg_attacks": lambda s: s.get("ele_dmg_attacks", 0.0),
    "proj_levels": lambda s: s.get("proj_levels", 0.0),
    "phys_local": lambda s: s.get("phys_pct", 0.0),
    "added_phys_local": lambda s: s.get("added_phys", 0.0),
    "attack_speed_local": lambda s: s.get("attack_speed", 0.0),
    "crit_local": lambda s: s.get("crit_chance", 0.0),
    "grenade_proj": lambda s: s.get("grenade_proj", 0.0),
    "grenade_twice": lambda s: s.get("grenade_twice", 0.0),
    "grenade_cdr": lambda s: s.get("grenade_cdr", 0.0),
    "grenade_dmg": lambda s: s.get("grenade_dmg", 0.0),
}

_ID_INDEX: Dict[str, Tuple[str, str]] = {}
for _s in STATS.values():
    for _id, _scope in _s.all_ids():
        _ID_INDEX.setdefault(_id, (_s.key, _scope))
# weighted-group ids ("Best for my build"): explicit ids read explicitMods, implicit ids implicitMods
for _key, _ids in list(WEIGHT_IDS.items()) + [(k, v) for (k, _cat), v in CATEGORY_IDS.items()]:
    for _id in _ids:
        _ID_INDEX.setdefault(_id, (_key, _id.split(".", 1)[0]))
_SCOPE_GROUPS = {"explicit": ("explicitMods",), "implicit": ("implicitMods",)}


def stat_value(item: Dict[str, Any], stat_id: str, parse_lines: ParseFn,
               _cache: Optional[Dict[str, Dict[str, float]]] = None,
               include_pseudo: bool = False) -> Optional[float]:
    """Value of one trade stat id on an item, or None if we can't tell."""
    hit = _ID_INDEX.get(stat_id)
    if not hit or hit[0] not in _FROM_SCORER:
        return None
    key, scope = hit
    if scope == "pseudo" and not include_pseudo:
        # The site's pseudo totals count things we can't see in the mod text (live tests on
        # v0.4.0/0.4.1 flagged valid listings). The site enforces them itself, so trust it.
        return None
    cache = _cache if _cache is not None else {}
    if scope not in cache:
        groups = ALL_MOD_GROUPS if scope == "pseudo" else _SCOPE_GROUPS.get(scope, ("explicitMods",))
        lines = [m for g in groups for m in mod_texts(item.get(g))]
        cache[scope] = parse_lines(lines)
    return _FROM_SCORER[key](cache[scope])


def _label(stat_id: str) -> str:
    hit = _ID_INDEX.get(stat_id)
    return STATS[hit[0]].label if hit else stat_id


def _check(v: Optional[float], rng: Dict[str, Any]) -> Optional[bool]:
    if v is None:
        return None
    if rng.get("min") is not None and v < float(rng["min"]):
        return False
    if rng.get("max") is not None and v > float(rng["max"]):
        return False
    return True


def check_listing(query: Dict[str, Any], listing: Dict[str, Any], parse_lines: ParseFn,
                  groups: Tuple[str, ...] = ("and", "count", "not"), include_pseudo: bool = True) -> List[str]:
    """Return human-readable failures (empty list = matches, as far as we can tell).

    include_pseudo=True emulates the site (demo mock, tests). The live sanity check passes False:
    the site's own pseudo totals can't be rebuilt exactly from mod text, so only explicit stats are checked.
    """
    item = listing.get("item", listing) or {}
    q = query.get("query", query) or {}
    cache: Dict[str, Dict[str, float]] = {}
    fails: List[str] = []
    for g in q.get("stats") or []:
        if g.get("disabled") or g.get("type") not in groups:
            continue
        filters = [f for f in g.get("filters") or [] if not f.get("disabled")]
        if g["type"] == "and":
            for f in filters:
                rng = f.get("value") or {}
                v = stat_value(item, f["id"], parse_lines, cache, include_pseudo)
                if _check(v, rng) is False:
                    bound = f"≥ {rng['min']:g}" if rng.get("min") is not None else f"≤ {rng['max']:g}"
                    fails.append(f"{_label(f['id'])} {v:g} (needs {bound})")
        elif g["type"] == "not":
            for f in filters:
                v = stat_value(item, f["id"], parse_lines, cache, include_pseudo)
                if v and _check(v, f.get("value") or {}) is True:      # 0 = the item doesn't have it
                    fails.append(f"has {_label(f['id'])} (excluded)")
        elif g["type"] == "count":
            need = (g.get("value") or {}).get("min")
            if need is None:
                continue
            ok = sum(1 for f in filters
                     if _check(stat_value(item, f["id"], parse_lines, cache, include_pseudo), f.get("value") or {}) is not False)
            if ok < need:
                fails.append(f"only {ok} of the 'at least {need:g}' stats")
    return fails


def weighted_total(query: Dict[str, Any], listing: Dict[str, Any], parse_lines: ParseFn, index: int = 0
                   ) -> Optional[float]:
    """sum(weight x value) of the weighted group at `index` (statgroup.N), like the site; None = no such group."""
    item = listing.get("item", listing) or {}
    q = query.get("query", query) or {}
    groups = q.get("stats") or []
    if not (0 <= index < len(groups)) or groups[index].get("type") != "weight":
        return None
    cache: Dict[str, Dict[str, float]] = {}
    total = 0.0
    for f in groups[index].get("filters") or []:
        if f.get("disabled"):
            continue
        v = stat_value(item, f["id"], parse_lines, cache)
        total += float((f.get("value") or {}).get("weight") or 0.0) * (v or 0.0)
    return total
