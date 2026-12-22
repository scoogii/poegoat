"""Weights for "Best for my build" trade searches, from the scorer's build-aware weights and, for weapons,
calibrated with Path of Building (what PoB's "Find better item" does: +1 roll of each stat on your current
weapon, measure the DPS change).

derive() returns importance numbers on a readable scale (1.0 = an average stat of this search) per Trade
Finder stat key; trade/weights.py turns them into the trade site's per-point weights.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ..trade import weights as W
from ..trade.stats import SLOTS, STATS

# Trade Finder stat key -> scorer stat key (Item.stats), for an item's weighted total
TRADE_TO_SCORER = {
    "life": "life", "life_pct": "life_pct", "fire_res": "fire_res", "cold_res": "cold_res",
    "lightning_res": "light_res", "chaos_res": "chaos_res", "mana": "mana", "str": "str", "dex": "dex", "int": "int",
    "move_speed": "move_speed", "spirit": "spirit", "stun_threshold": "stun_flat", "proj_levels": "proj_levels",
    "fire_dmg": "fire_dmg", "ignite_mag": "ignite_mag", "ele_dmg_attacks": "ele_dmg_attacks",
    "added_fire_attacks": "added_fire_attacks", "added_fire_local": "added_fire", "phys_local": "phys_pct",
    "added_phys_local": "added_phys", "attack_speed_local": "attack_speed", "crit_local": "crit_chance",
    "grenade_proj": "grenade_proj", "grenade_twice": "grenade_twice", "grenade_cdr": "grenade_cdr",
    "grenade_dmg": "grenade_dmg",
}
# scorer weight key per point of an offence stat
_OFFENCE = {
    "proj_levels": "proj_levels", "fire_dmg": "fire_dmg", "ignite_mag": "ignite_mag",
    "ele_dmg_attacks": "ele_dmg_attacks", "added_fire_attacks": "added_fire_attacks", "added_fire_local": "added_fire",
    "phys_local": "phys_pct", "added_phys_local": "added_phys", "attack_speed_local": "attack_speed",
    "crit_local": "crit_chance", "grenade_proj": "grenade_proj", "grenade_twice": "grenade_twice",
    "grenade_cdr": "grenade_cdr", "grenade_dmg": "grenade_dmg",
}
# Stats Path of Building's DPS number doesn't show: its grenade DPS is for one projectile, so an extra grenade
# reads as +0%. These keep the scorer's weight when calibrating with PoB.
POB_BLIND = {"grenade_proj": "Path of Building's DPS counts one grenade, so extra grenades keep PoeGoat's weight"}

SOURCE_LABEL = {"pob": "Path of Building", "scorer": "PoeGoat's scorer", "manual": "your weights"}


def scorer_slot(m: Any, p: Any, req: Any, cap_slot: Optional[str]) -> Optional[str]:
    """The equipped slot a search is for: target_slot, the category's slot (a cannon -> weapon set 2 if that's
    where your cannon is), or the ring the res caps lean on least."""
    if req.target_slot:
        return req.target_slot
    sslot = SLOTS[req.slot].scorer_slot if req.slot in SLOTS else None
    if sslot == "Weapon 1" and req.base_type and hasattr(m, "weapon_kind"):
        sw = p.slots.get("Weapon 1 Swap")
        if sw is not None and (sw.base == req.base_type or (str(req.base_type).endswith("Cannon")
                                                            and m.weapon_kind(sw) == "Cannon")):
            return "Weapon 1 Swap"
    return sslot or cap_slot


def points_per_unit(m: Any, pv: Any, w: Dict[str, float], slot: str, enforced: Iterable[str] = ()
                    ) -> Tuple[Dict[str, float], Dict[str, str]]:
    """Scorer points (≈ effective life) per 1 point of each trade stat on this slot, for this build state."""
    enforced = set(enforced)
    cur = pv.slots.get(slot)
    cs = cur.stats if cur is not None else {}
    cfg = m.CONFIG
    life_mult = 1 + pv.life_inc / 100
    life_base = pv.s("Life") / life_mult if pv.s("Life") else 0.0
    pts: Dict[str, float] = {}
    why: Dict[str, str] = {}
    pts["life"] = w["life_eff"] * life_mult
    if pv.life_inc:
        why["life"] = f"×{life_mult:.2f} from your {pv.life_inc:.0f}% increased life"
    pts["life_pct"] = w["life_eff"] * life_base / 100
    buf = cfg["overcap_buffer"]
    ele_total = 0.0
    for ele, key, name in (("fire", "fire_res", "fire"), ("cold", "cold_res", "cold"),
                           ("light", "lightning_res", "lightning")):
        cap = pv.res_cap(ele)
        over = pv.res_uncapped(ele) - cs.get(f"{ele}_res", 0) - cap      # without the item you have here
        if over >= buf:
            v = 0.0
            why[key] = f"you'd still be {over:.0f}% over the {name} cap without this item"
        elif over >= 0:
            v = w["ele_res_overcap"]
            why[key] = "only overcap: you're capped without this item"
        elif key in enforced:
            v = w["ele_res_overcap"]
            why[key] = f"the {name} res you need is a minimum filter; more is overcap"
        else:
            v = w["ele_res_to_cap"]
            why[key] = f"you'd be {-over:.0f}% under the {name} cap without this item"
        pts[key] = v
        ele_total += v
    pts["all_ele_res_mod"] = ele_total
    chaos = pv.s("ChaosResist") + pv.s("ChaosResistOverCap") - cs.get("chaos_res", 0)
    soft, ccap = cfg["chaos_soft_target"], pv.res_cap("chaos")
    pts["chaos_res"] = w["chaos_res_low"] if chaos < soft else w["chaos_res_high"] if chaos < ccap else 0.0
    if chaos < soft:
        why["chaos_res"] = f"you're at {chaos:.0f}% chaos res without this item"
    attr_total = 0.0
    weapon = m.slot_weapon_set(slot) is not None
    for a, pk in (("str", "Str"), ("dex", "Dex"), ("int", "Int")):
        have, req = pv.s(pk) - cs.get(a, 0), pv.s("Req" + pk)
        short = max(0.0, req - have)
        # only the first `short` points close the gap: average the deficit and surplus values over a typical roll
        typ = W.TYPICAL[a]
        v = (w["attr_deficit"] * min(short, typ) + (0.0 if weapon else w["attr_surplus"]) * max(0.0, typ - short)) / typ
        if short:
            why[a] = f"you'd be {short:.0f} {pk} short of gem/gear requirements without this item"
        if a == "str" and not weapon:
            v += cfg["str_life_per_point"] * w["life_eff"] * life_mult
        pts[a] = v
        attr_total += v
    pts["all_attr"] = attr_total
    pts["mana"] = w.get("mana", 0.0)
    pts["spirit"] = w.get("spirit", 0.0)
    pts["move_speed"] = w.get("move_speed", 0.0)
    pts["stun_threshold"] = w.get("stun_eff", 0.0)
    for key, wk in _OFFENCE.items():
        pts[key] = w.get(wk, 0.0)
    return pts, why


def derive(m: Any, prof: Dict[str, Any], req: Any, slot: str, enforced: Iterable[str] = (),
           pob_weights: Optional[Callable[[str, Dict[str, float]], Optional[Dict[str, Any]]]] = None
           ) -> Dict[str, Any]:
    """{"weights": {key: importance}, "source": "pob"|"scorer", "why": {key: text}, "notes": [...], "slot",
    "current_total": weighted total of the item you have in that slot (site units)}."""
    p = prof["p"]
    ws = m.slot_weapon_set(slot)
    pv = m.set_view(p, ws) if ws else p
    w, wnotes = m.weights_for_slot(pv, slot, prof.get("weights"))
    pts, why = points_per_unit(m, pv, w, slot, enforced)
    category = SLOTS[req.slot].category if req.slot in SLOTS else None
    keys = [k for k in W.rollable(category) if k in pts]
    imp = {k: pts[k] * W.TYPICAL[k] for k in keys}
    source = "scorer"
    notes: List[str] = [n for n in wnotes if not n.startswith("mechanics detected")][:3]
    pob: Optional[Dict[str, Any]] = None
    if ws and pob_weights is not None:
        dmg = [k for k in W.WEAPON_DAMAGE_KEYS if k in imp]
        try:
            pob = pob_weights(slot, {k: W.TYPICAL[k] for k in dmg}) if dmg else None
        except Exception:                      # PoB is a bonus: the scorer's weights still work
            pob = None
        if pob and pob.get("pct"):
            pct = pob["pct"]
            both = [k for k in dmg if pct.get(k, 0) > 0 and imp.get(k, 0) > 0]
            if both:
                scale = sum(imp[k] for k in both) / sum(pct[k] for k in both)
                for k in dmg:
                    if k in POB_BLIND:
                        why[k] = POB_BLIND[k]
                        continue
                    if k in pct:
                        imp[k] = max(0.0, pct[k]) * scale
                        why[k] = (f"+{W.TYPICAL[k]:g} → {pct[k]:+.1f}% DPS in Path of Building"
                                  if pct[k] > 0 else "no DPS change in Path of Building")
                source = "pob"
                notes.insert(0, f"Path of Building: +1 typical roll of each stat on your {pob.get('item') or slot}, "
                                f"DPS of {', '.join(pob.get('skills') or [])}")
    weights = W.normalise(imp)
    cur = p.slots.get(slot)
    total = W.item_total(item_trade_stats(cur), weights) if cur is not None else 0.0
    return {"weights": weights, "source": source, "why": {k: v for k, v in why.items() if k in weights},
            "notes": notes, "slot": slot, "current": cur.label if cur is not None else None,
            "current_stats": item_trade_stats(cur) if cur is not None else None, "current_total": round(total, 1)}


def item_trade_stats(it: Any) -> Dict[str, float]:
    """Scorer Item.stats as Trade Finder stat keys."""
    s = getattr(it, "stats", None) or {}
    return {k: float(s.get(sk) or 0.0) for k, sk in TRADE_TO_SCORER.items() if s.get(sk)}


def describe_list(weights: Dict[str, float]) -> List[Dict[str, Any]]:
    """[{key, weight, label, short}] biggest first."""
    return [{"key": k, "weight": v, "label": STATS[k].label if k in STATS else k,
             "short": STATS[k].short if k in STATS else k}
            for k, v in sorted(weights.items(), key=lambda kv: -kv[1])]
