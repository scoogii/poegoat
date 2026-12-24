""""Best for my build" searches: one weighted-sum stat group, like Path of Building's "Find better item".

Path of Building PoE2 (src/Classes/TradeQueryGenerator.lua) asks the trade site for

    {"type": "weight", "value": {"min": minWeight}, "filters": [{"id": tradeModId, "value": {"weight": w}}, ...]}

as the FIRST stat group, plus an "and" group for hard minimums, and POSTs it with
`"sort": {"statgroup.0": "desc"}` (TradeQuery.lua; TradeQueryRequests.lua swaps the weighted group to index 0
because "Purchase links expect the weighted group first"). The site then returns listings in order of
sum(weight x value) over the group's filters, i.e. the best items within the price filter, not the cheapest.

Weights here are "importance" numbers on a readable scale (1.0 = an average stat of the search): the value
of a typical good roll of that stat for this build, relative to the others. The site wants weight per 1 point
of the stat, so `per_unit()` divides by the typical roll (x100 to keep the numbers away from tiny floats).
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Tuple

SORT_BEST: Dict[str, str] = {"statgroup.0": "desc"}      # PoB TradeQuery.lua / TradeQueryRequests.lua
SORT_CHEAPEST: Dict[str, str] = {"price": "asc"}
WEIGHT_GROUP_BASE = 54        # PoB: "our baseline is 54 for the weighted sum group" (of the site's 200)
COMPLEXITY_HEADROOM = 8       # PoB stops adding weighted filters when less than 8 is left
MAX_WEIGHTED_STATS = 12       # top stats only: more adds noise and complexity for little gain
MIN_SHARE = 0.12              # stats worth less than 12% of the top stat are dropped

# Trade ids for weighted groups. Explicit + implicit ids only (every one from Exiled-Exchange-2
# renderer/public/data/en/stats.ndjson, commit a025aeb). Like PoB we never use pseudo totals here: PoB disables
# them for PoE2 weighted queries "due to the trade site counting augment mods in them" (runes would count).
_EI = lambda h: (f"explicit.stat_{h}", f"implicit.stat_{h}")        # noqa: E731
WEIGHT_IDS: Dict[str, Tuple[str, ...]] = {
    "life": _EI(3299347043),
    "life_pct": _EI(983749596),
    "fire_res": _EI(3372524247),
    "cold_res": _EI(4220027924),
    "lightning_res": _EI(1671376347),
    "chaos_res": _EI(2923486259),
    "all_ele_res_mod": _EI(2901986750),
    "mana": _EI(1050105434),
    "str": _EI(4080418644),
    "dex": _EI(3261801346),
    "int": _EI(328541901),
    "all_attr": _EI(1379411836),
    "move_speed": _EI(2250533757),
    "spirit": _EI(3981240776),
    "stun_threshold": ("explicit.stat_915769802",),
    "proj_levels": ("explicit.stat_1202301673",),
    "fire_dmg": ("explicit.stat_3962278098",),
    "ignite_mag": _EI(3791899485),
    "ele_dmg_attacks": ("explicit.stat_387439868",),
    "added_fire_attacks": _EI(1573130764),
    # local weapon mods
    "added_fire_local": ("explicit.stat_709508406",),
    "phys_local": ("explicit.stat_1509134228",),
    "added_phys_local": ("explicit.stat_1940865751",),
    "attack_speed_local": ("explicit.stat_210067635",),
    "crit_local": ("explicit.stat_2375316951",),
    # attack / melee builds
    "melee_levels": ("explicit.stat_9187492",),
    "added_phys_attacks": _EI(3032590688),
    "added_lightning_attacks": _EI(1754445556),
    "added_lightning_local": ("explicit.stat_3336890334",),
    "added_cold_local": ("explicit.stat_1037193709",),
    # grenade weapons (crossbows, cannons)
    "grenade_proj": _EI(1980802737),
    "grenade_twice": ("explicit.stat_538981065",),
    "grenade_cdr": _EI(1544773869),
    "grenade_dmg": ("explicit.stat_3131442032",),
}
# Body armour rolls a local Spirit mod with its own id (EE2 base_spirit).
CATEGORY_IDS: Dict[Tuple[str, str], Tuple[str, ...]] = {("spirit", "armour.chest"): ("explicit.stat_2704225257",)}

# A typical good roll of each stat (PoE2 1.0, mid/high tiers). Only sets the readable scale and the PoB test
# values; the ranking comes from the per-point values of the build.
TYPICAL: Dict[str, float] = {
    "life": 100, "life_pct": 8, "fire_res": 35, "cold_res": 35, "lightning_res": 35, "chaos_res": 20,
    "all_ele_res_mod": 12, "mana": 80, "str": 25, "dex": 25, "int": 25, "all_attr": 12, "move_speed": 25,
    "spirit": 40, "stun_threshold": 150, "proj_levels": 2, "fire_dmg": 30, "ignite_mag": 25,
    "ele_dmg_attacks": 40, "added_fire_attacks": 15, "added_fire_local": 40, "phys_local": 150,
    "added_phys_local": 25, "attack_speed_local": 12, "crit_local": 25, "grenade_proj": 1, "grenade_twice": 20,
    "grenade_cdr": 25, "grenade_dmg": 30,
    "melee_levels": 2, "added_phys_attacks": 8, "added_lightning_attacks": 15, "added_lightning_local": 40,
    "added_cold_local": 30,
}

# What each kind of item can roll (stats outside this list are never weighted for that category).
_DEF = ("life", "fire_res", "cold_res", "lightning_res", "chaos_res", "str", "dex", "int")
_WEAPON = ("phys_local", "added_phys_local", "added_fire_local", "attack_speed_local", "crit_local", "proj_levels",
           "ele_dmg_attacks", "fire_dmg", "ignite_mag", "str", "dex", "int")
_MELEE = ("phys_local", "added_phys_local", "melee_levels", "added_lightning_local", "added_cold_local",
          "added_fire_local", "attack_speed_local", "crit_local", "ele_dmg_attacks", "str", "dex", "int")
_GRENADE = ("grenade_proj", "grenade_twice", "grenade_cdr", "grenade_dmg")
ROLLABLE: Dict[str, Tuple[str, ...]] = {
    "accessory.ring": _DEF + ("all_ele_res_mod", "mana", "all_attr", "added_fire_attacks"),
    "accessory.amulet": _DEF + ("all_ele_res_mod", "mana", "all_attr", "spirit", "proj_levels",
                                "fire_dmg", "ignite_mag"),
    "accessory.belt": _DEF + ("mana", "stun_threshold"),
    "armour.helmet": _DEF + ("mana", "stun_threshold"),
    "armour.chest": _DEF + ("mana", "spirit", "stun_threshold", "life_pct"),
    "armour.gloves": _DEF + ("mana", "added_fire_attacks"),
    "armour.boots": _DEF + ("move_speed", "mana", "stun_threshold"),
    "armour.quiver": _DEF + ("proj_levels", "fire_dmg"),
    "armour.focus": _DEF + ("mana",),
    "armour.buckler": _DEF,
    "weapon.crossbow": _WEAPON + _GRENADE,
    "weapon.bow": _WEAPON,
    "weapon.spear": _WEAPON,
    "weapon.warstaff": _WEAPON,
    "weapon.twomace": _WEAPON,
    "weapon.onemace": _WEAPON,
    "weapon.talisman": _WEAPON,
    "weapon.dagger": _MELEE,
    "weapon.trap": _MELEE,
    "jewel": ("life_pct", "fire_dmg", "ignite_mag"),
}
WEAPON_DAMAGE_KEYS = ("phys_local", "added_phys_local", "added_fire_local", "attack_speed_local", "crit_local",
                      "proj_levels", "ele_dmg_attacks", "fire_dmg", "ignite_mag") + _GRENADE


def rollable(category: Optional[str]) -> Tuple[str, ...]:
    if not category:
        return tuple(WEIGHT_IDS)
    return ROLLABLE.get(category, _DEF)


def ids_for(key: str, category: Optional[str] = None) -> Tuple[str, ...]:
    if category:
        for (k, prefix), ids in CATEGORY_IDS.items():
            if k == key and (category == prefix or category.startswith(prefix + ".")):
                return ids
    return WEIGHT_IDS.get(key, ())


def per_unit(key: str, importance: float) -> float:
    """Trade-site weight per 1 point of the stat for an importance (1.0 = average)."""
    return round(float(importance) * 100.0 / TYPICAL.get(key, 1.0), 4)


def normalise(importance: Dict[str, float], top: int = MAX_WEIGHTED_STATS,
              min_share: float = MIN_SHARE) -> Dict[str, float]:
    """Keep the top stats (positive, at least `min_share` of the best) and scale them so their mean is 1.0."""
    pos = {k: float(v) for k, v in importance.items() if v and v > 0 and math.isfinite(v)}
    if not pos:
        return {}
    best = max(pos.values())
    kept = sorted(((k, v) for k, v in pos.items() if v >= best * min_share), key=lambda kv: -kv[1])[:top]
    mean = sum(v for _, v in kept) / len(kept)
    return {k: round(v / mean, 2) for k, v in kept}


def item_total(stats: Dict[str, float], weights: Dict[str, float]) -> float:
    """Weighted sum of an item (stats by trade key), in the same units as the weighted group."""
    return sum(per_unit(k, w) * float(stats.get(k) or 0.0) for k, w in weights.items())


def describe(weights: Iterable[Dict[str, Any]], labels: Optional[Dict[str, str]] = None, n: int = 6) -> str:
    """'Phys dmg % ×2.1, Projectile levels ×1.6, Life ×0.4' (biggest first)."""
    ws = sorted(weights, key=lambda w: -float(w.get("weight") or 0))
    out = [f"{(labels or {}).get(w['key'], w['key'])} ×{float(w['weight']):.2g}" for w in ws[:n]]
    if len(ws) > n:
        out.append(f"+{len(ws) - n} more")
    return ", ".join(out)
