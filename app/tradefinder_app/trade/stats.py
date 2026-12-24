"""Slots and stat ids for trade2 queries.

Every id here comes from a verified source; see DESIGN.md §1.4 (Exiled-Exchange-2
renderer/public/data/en/stats.ndjson, commit a025aeb, 17 Dec 2026). Ids marked
source="scorer" are the extra ids the scorer agent verified against the same file
(scorer.py TRADE_STATS). Nothing here was tested against the live site.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class StatDef:
    key: str
    label: str
    pseudo_id: Optional[str]      # pseudo.* total (counts implicit + explicit + runes)
    explicit_id: Optional[str]    # explicit.* (only explicit mods)
    unit: str = ""                # "%", "" ...
    source: str = "design"        # design = DESIGN.md §1.4 table, scorer = scorer.py TRADE_STATS
    note: str = ""
    # Some mods have a different (local) trade id on some item classes, e.g. Spirit on body armour.
    # (category prefix, explicit id) pairs; first match wins. Verified in EE2 stats.ndjson "resolve" entries.
    by_category: Tuple[Tuple[str, str], ...] = ()

    @property
    def short(self) -> str:
        """Compact chip label, e.g. 'Chaos res', 'Life'."""
        return SHORT_LABELS.get(self.key, self.label)

    def trade_id(self, explicit_only: bool, category: Optional[str] = None) -> Optional[str]:
        for prefix, sid in self.by_category:
            if category and (category == prefix or category.startswith(prefix + ".")):
                return sid
        if explicit_only and self.explicit_id:
            return self.explicit_id
        return self.pseudo_id or self.explicit_id

    def all_ids(self) -> List[Tuple[str, str]]:
        """(id, scope) for every id this stat can be searched with (used to read listings back)."""
        out = [(self.pseudo_id, "pseudo"), (self.explicit_id, "explicit")] + [(sid, "explicit")
                                                                              for _, sid in self.by_category]
        return [(i, sc) for i, sc in out if i]


STATS: Dict[str, StatDef] = {s.key: s for s in [
    StatDef("life", "Maximum Life", "pseudo.pseudo_total_life", "explicit.stat_3299347043"),
    StatDef("fire_res", "Fire Resistance", "pseudo.pseudo_total_fire_resistance", "explicit.stat_3372524247", "%"),
    StatDef("cold_res", "Cold Resistance", "pseudo.pseudo_total_cold_resistance", "explicit.stat_4220027924", "%"),
    StatDef("lightning_res", "Lightning Resistance", "pseudo.pseudo_total_lightning_resistance",
            "explicit.stat_1671376347", "%"),
    StatDef("chaos_res", "Chaos Resistance", "pseudo.pseudo_total_chaos_resistance", "explicit.stat_2923486259", "%"),
    StatDef("all_ele_res_mod", "+% to all Elemental Resistances (the mod)",
            "pseudo.pseudo_total_all_elemental_resistances", "explicit.stat_2901986750", "%"),
    StatDef("total_ele_res", "Total Elemental Resistance (sum)", "pseudo.pseudo_total_elemental_resistance", None, "%"),
    StatDef("total_res", "Total Resistance incl. chaos (sum)", "pseudo.pseudo_total_resistance", None, "%"),
    StatDef("mana", "Maximum Mana", "pseudo.pseudo_total_mana", "explicit.stat_1050105434"),
    StatDef("es", "Energy Shield (total)", "pseudo.pseudo_total_energy_shield", None),
    StatDef("str", "Strength", "pseudo.pseudo_total_strength", "explicit.stat_4080418644"),
    StatDef("dex", "Dexterity", "pseudo.pseudo_total_dexterity", "explicit.stat_3261801346"),
    StatDef("int", "Intelligence", "pseudo.pseudo_total_intelligence", "explicit.stat_328541901"),
    StatDef("all_attr", "All Attributes", "pseudo.pseudo_total_all_attributes", None),
    StatDef("move_speed", "Movement Speed", "pseudo.pseudo_increased_movement_speed", None, "%"),
    StatDef("cast_speed", "Cast Speed", None, "explicit.stat_2891184298", "%"),
    StatDef("empty_prefix", "Open prefixes (count)", "pseudo.pseudo_number_of_empty_prefix_mods", None),
    StatDef("empty_suffix", "Open suffixes (count)", "pseudo.pseudo_number_of_empty_suffix_mods", None),
    StatDef("spirit", "Spirit", None, "explicit.stat_3981240776", source="scorer",
            by_category=(("armour.chest", "explicit.stat_2704225257"),)),   # body armour Spirit is a local mod
    StatDef("proj_levels", "+Level of all Projectile Skills", None, "explicit.stat_1202301673", source="scorer"),
    StatDef("stun_threshold", "Stun Threshold", None, "explicit.stat_915769802", source="scorer"),
    StatDef("life_pct", "% increased maximum Life", None, "explicit.stat_983749596", "%", source="scorer"),
    StatDef("armour_flat", "+ to Armour", None, "explicit.stat_809229260", source="scorer",
            by_category=(("armour", "explicit.stat_3484657501"),)),         # local on armour pieces
    StatDef("fire_dmg", "% increased Fire Damage", None, "explicit.stat_3962278098", "%", source="scorer"),
    StatDef("ignite_mag", "% increased Ignite Magnitude", None, "explicit.stat_3791899485", "%", source="scorer"),
    StatDef("added_fire_attacks", "Adds Fire damage to Attacks (avg)", None, "explicit.stat_1573130764",
            source="scorer", note="trade site compares the average of the two numbers"),
    # Weapons roll the LOCAL "Adds # to # Fire Damage" (EE2 local_minimum_added_fire_damage), never the
    # global "...to Attacks" one: searching a crossbow for added_fire_attacks always returned 0.
    StatDef("added_fire_local", "Adds Fire Damage (weapon, avg)", None, "explicit.stat_709508406",
            source="ee2", note="local weapon mod; the trade site compares the average of the two numbers"),
    StatDef("ele_dmg_attacks", "% increased Elemental Damage with Attacks", None, "explicit.stat_387439868", "%",
            source="ee2"),
    # local weapon physical mods (EE2 stats.ndjson, commit a025aeb): Oil Grenade converts physical to fire
    StatDef("phys_local", "% increased Physical Damage (weapon)", None, "explicit.stat_1509134228", "%",
            source="ee2", note="local weapon mod, e.g. Redemption's increased Physical Damage"),
    StatDef("added_phys_local", "Adds Physical Damage (weapon, avg)", None, "explicit.stat_1940865751",
            source="ee2", note="local weapon mod; the trade site compares the average of the two numbers"),
    # grenade weapons (crossbows, cannons): EE2 stats.ndjson, commit a025aeb
    StatDef("grenade_proj", "Grenade Skills Fire additional Projectiles", None, "explicit.stat_1980802737",
            source="ee2", note="'Grenade Skills Fire an additional Projectile' counts as 1"),
    StatDef("grenade_twice", "% chance for Grenades to activate a second time", None, "explicit.stat_538981065", "%",
            source="ee2"),
    StatDef("grenade_cdr", "% increased Cooldown Recovery Rate for Grenade Skills", None, "explicit.stat_1544773869",
            "%", source="ee2"),
    StatDef("grenade_dmg", "% increased Grenade Damage", None, "explicit.stat_3131442032", "%", source="ee2"),
    # local weapon speed/crit (EE2 stats.ndjson "resolve" entries local_attack_speed_+% and
    # local_critical_strike_chance_+%, commit a025aeb); used by "Best for my build" weapon searches
    StatDef("attack_speed_local", "% increased Attack Speed (weapon)", None, "explicit.stat_210067635", "%",
            source="ee2", note="local weapon mod"),
    StatDef("crit_local", "% increased Critical Hit Chance (weapon)", None, "explicit.stat_2375316951", "%",
            source="ee2", note="local weapon mod"),
    # attack / melee builds (EE2 stats.ndjson: melee_skill_gem_level_+, attack_minimum_added_*, local_minimum_added_*,
    # *mana_leech_from_physical*). The trade site compares the average of "Adds # to #".
    StatDef("melee_levels", "+Level of all Melee Skills", None, "explicit.stat_9187492", source="ee2"),
    StatDef("added_phys_attacks", "Adds Physical Damage to Attacks (avg)", None, "explicit.stat_3032590688",
            source="ee2", note="rings and gloves; weapons roll the local mod"),
    StatDef("added_lightning_attacks", "Adds Lightning Damage to Attacks (avg)", None, "explicit.stat_1754445556",
            source="ee2", note="rings and gloves; weapons roll the local mod"),
    StatDef("added_lightning_local", "Adds Lightning Damage (weapon, avg)", None, "explicit.stat_3336890334",
            source="ee2", note="local weapon mod"),
    StatDef("added_cold_local", "Adds Cold Damage (weapon, avg)", None, "explicit.stat_1037193709",
            source="ee2", note="local weapon mod"),
    StatDef("mana_leech_local", "% Physical Damage leeched as Mana (weapon)", None, "explicit.stat_669069897", "%",
            source="ee2", note="local weapon mod"),
    StatDef("mana_leech_attacks", "% Physical Attack Damage leeched as Mana", None, "explicit.stat_707457662", "%",
            source="ee2"),
]}

SHORT_LABELS: Dict[str, str] = {
    "life": "Life", "fire_res": "Fire res", "cold_res": "Cold res", "lightning_res": "Lightning res",
    "chaos_res": "Chaos res", "all_ele_res_mod": "All ele res (mod)", "total_ele_res": "Total ele res",
    "total_res": "Total res", "mana": "Mana", "es": "Energy shield", "str": "Strength", "dex": "Dexterity",
    "int": "Intelligence", "all_attr": "All attributes", "move_speed": "Move speed", "cast_speed": "Cast speed",
    "empty_prefix": "Open prefixes", "empty_suffix": "Open suffixes", "spirit": "Spirit",
    "proj_levels": "Projectile levels", "stun_threshold": "Stun threshold", "life_pct": "% Life",
    "armour_flat": "Armour", "fire_dmg": "Fire damage %", "ignite_mag": "Ignite magnitude",
    "added_fire_attacks": "Added fire (attacks)", "added_fire_local": "Added fire (weapon)",
    "ele_dmg_attacks": "Ele dmg w/ attacks", "grenade_proj": "Extra grenade", "grenade_twice": "Grenade twice %",
    "grenade_cdr": "Grenade CDR", "grenade_dmg": "Grenade dmg %",
    "phys_local": "Phys dmg % (weapon)", "added_phys_local": "Added phys (weapon)",
    "attack_speed_local": "Attack speed (weapon)", "crit_local": "Crit chance (weapon)",
    "melee_levels": "Melee levels", "added_phys_attacks": "Added phys (attacks)",
    "added_lightning_attacks": "Added lightning (attacks)", "added_lightning_local": "Added lightning (weapon)",
    "added_cold_local": "Added cold (weapon)", "mana_leech_local": "Mana leech (weapon)",
    "mana_leech_attacks": "Mana leech (attacks)",
}

# mods with a global "to Attacks" version and a local weapon version
_LOCAL_ON_WEAPONS = {"added_fire_attacks": "added_fire_local", "added_phys_attacks": "added_phys_local",
                     "added_lightning_attacks": "added_lightning_local", "mana_leech_attacks": "mana_leech_local"}


def resolve_stat(key: str, slot_key: str) -> str:
    """The stat a request really means on this slot (weapons roll the local version of added damage)."""
    if key in _LOCAL_ON_WEAPONS and SLOTS.get(slot_key) and SLOTS[slot_key].group == "Weapons":
        return _LOCAL_ON_WEAPONS[key]
    return key

_RES = ["life", "fire_res", "cold_res", "lightning_res", "chaos_res", "total_ele_res"]
_ATTR = ["str", "dex", "int"]
_ARMOUR = _RES + _ATTR + ["es", "stun_threshold", "empty_prefix", "empty_suffix"]


@dataclass(frozen=True)
class SlotDef:
    key: str
    label: str
    category: str                      # trade2 type_filters.category option (EE2 CATEGORY_TO_TRADE_ID)
    scorer_slot: Optional[str]         # PoB slot name for scorer; None = let scorer pick (e.g. Ring 1/2)
    stats: Tuple[str, ...] = field(default_factory=tuple)
    group: str = "Armour & jewellery"


_W = ("proj_levels", "added_fire_local", "ele_dmg_attacks", "fire_dmg", "ignite_mag", "empty_prefix", "empty_suffix")
_ATTACK = ["added_phys_attacks", "added_lightning_attacks", "mana_leech_attacks"]
_MELEE_W = ("added_phys_local", "phys_local", "melee_levels", "added_lightning_local", "added_cold_local",
            "added_fire_local", "attack_speed_local", "crit_local", "mana_leech_local", "ele_dmg_attacks",
            "empty_prefix", "empty_suffix")
SLOTS: Dict[str, SlotDef] = {s.key: s for s in [
    # "Any": no category filter (needs a stat, base type or unique name; the scorer works out the slot).
    SlotDef("any", "Any", "", None, (), "Any"),
    SlotDef("ring", "Ring", "accessory.ring", None, tuple(_RES + _ATTR + ["mana", "all_attr", "added_fire_attacks"]
                                                               + _ATTACK + ["empty_prefix", "empty_suffix"])),
    SlotDef("amulet", "Amulet", "accessory.amulet", "Amulet",
            tuple(_RES + _ATTR + ["spirit", "proj_levels", "melee_levels", "mana", "all_attr", "es", "empty_prefix", "empty_suffix"])),
    SlotDef("belt", "Belt", "accessory.belt", "Belt", tuple(_RES + ["str", "armour_flat", "stun_threshold",
                                                                     "empty_prefix", "empty_suffix"])),
    SlotDef("helmet", "Helmet", "armour.helmet", "Helmet", tuple(_ARMOUR)),
    SlotDef("body", "Body Armour", "armour.chest", "Body Armour", tuple(_ARMOUR + ["spirit", "life_pct"])),
    SlotDef("gloves", "Gloves", "armour.gloves", "Gloves", tuple(_ARMOUR + ["added_fire_attacks"] + _ATTACK)),
    SlotDef("boots", "Boots", "armour.boots", "Boots", tuple(["move_speed"] + _ARMOUR)),
    SlotDef("focus", "Focus", "armour.focus", None, tuple(_RES + ["es", "cast_speed", "int"])),
    SlotDef("buckler", "Buckler", "armour.buckler", None, tuple(_ARMOUR)),
    SlotDef("quiver", "Quiver", "armour.quiver", None, tuple(_RES + ["dex", "proj_levels"])),
    SlotDef("crossbow", "Crossbow", "weapon.crossbow", "Weapon 1", _W, "Weapons"),
    SlotDef("bow", "Bow", "weapon.bow", "Weapon 1", _W, "Weapons"),
    SlotDef("spear", "Spear", "weapon.spear", "Weapon 1", _W, "Weapons"),
    SlotDef("warstaff", "Quarterstaff", "weapon.warstaff", "Weapon 1", _W, "Weapons"),
    SlotDef("twomace", "Two Hand Mace", "weapon.twomace", "Weapon 1", _W, "Weapons"),
    SlotDef("onemace", "One Hand Mace", "weapon.onemace", "Weapon 1", _W, "Weapons"),
    SlotDef("sceptre", "Sceptre", "weapon.sceptre", "Weapon 1", ("spirit", "cast_speed", "int"), "Weapons"),
    SlotDef("staff", "Staff", "weapon.staff", "Weapon 1", ("cast_speed", "int", "mana"), "Weapons"),
    SlotDef("wand", "Wand", "weapon.wand", "Weapon 1", ("cast_speed", "int", "mana"), "Weapons"),
    SlotDef("talisman", "Talisman", "weapon.talisman", "Weapon 1", _W, "Weapons"),
    # EE2 CATEGORY_TO_TRADE_ID: weapon.dagger, weapon.trap. No scorer slot: PoeGoat's scorer has no bases for these
    # yet, so they are never compared with whatever is in the build's Weapon 1.
    SlotDef("dagger", "Dagger", "weapon.dagger", None, _MELEE_W, "Weapons"),
    SlotDef("trap", "Trap", "weapon.trap", None, _MELEE_W, "Weapons"),
    SlotDef("jewel", "Jewel", "jewel", None, ("life_pct", "fire_dmg", "ignite_mag"), "Other"),
]}

# Words a user might type, for the simple text parser.
SLOT_ALIASES: Dict[str, str] = {
    "ring": "ring", "rings": "ring", "amulet": "amulet", "ammy": "amulet", "amy": "amulet", "neck": "amulet",
    "belt": "belt", "helmet": "helmet", "helm": "helmet", "hat": "helmet", "body": "body", "chest": "body",
    "body armour": "body", "body armor": "body", "gloves": "gloves", "glove": "gloves", "boots": "boots",
    "boot": "boots", "focus": "focus", "buckler": "buckler", "quiver": "quiver", "crossbow": "crossbow",
    "xbow": "crossbow", "bow": "bow", "spear": "spear", "quarterstaff": "warstaff", "staff": "staff",
    "sceptre": "sceptre", "scepter": "sceptre", "wand": "wand", "talisman": "talisman", "jewel": "jewel",
    "mace": "onemace", "two hand mace": "twomace", "2h mace": "twomace",
    "amu": "amulet", "necklace": "amulet", "helmets": "helmet", "cap": "helmet", "body armour": "body",
    "bodyarmour": "body", "chest armour": "body", "chestpiece": "body", "armour piece": "body",
    "gauntlets": "gloves", "shoes": "boots", "belts": "belt", "amulets": "amulet",
    "two handed mace": "twomace", "2h": "twomace", "one hand mace": "onemace", "1h mace": "onemace",
    "q staff": "warstaff", "qstaff": "warstaff", "warstaff": "warstaff", "crossbows": "crossbow", "bows": "bow",
    "spears": "spear", "wands": "wand", "sceptres": "sceptre", "jewels": "jewel", "shield": "buckler",
    "dagger": "dagger", "daggers": "dagger", "knife": "dagger", "trap": "trap", "traps": "trap",
}

STAT_ALIASES: Dict[str, str] = {
    "life": "life", "hp": "life", "maximum life": "life", "max life": "life",
    "fire res": "fire_res", "fire resistance": "fire_res", "fire": "fire_res",
    "cold res": "cold_res", "cold resistance": "cold_res", "cold": "cold_res",
    "lightning res": "lightning_res", "lightning resistance": "lightning_res", "lightning": "lightning_res",
    "light res": "lightning_res", "lite": "lightning_res",
    "chaos res": "chaos_res", "chaos resistance": "chaos_res", "chaos": "chaos_res",
    "ele res": "total_ele_res", "elemental res": "total_ele_res", "total res": "total_res",
    "all res": "all_ele_res_mod", "mana": "mana", "energy shield": "es", "es": "es",
    "strength": "str", "str": "str", "dexterity": "dex", "dex": "dex", "intelligence": "int", "int": "int",
    "all attributes": "all_attr", "attributes": "all_attr", "movement speed": "move_speed", "move speed": "move_speed",
    "ms": "move_speed", "cast speed": "cast_speed", "spirit": "spirit", "projectile levels": "proj_levels",
    "proj levels": "proj_levels", "stun threshold": "stun_threshold", "armour": "armour_flat", "armor": "armour_flat",
    "open prefix": "empty_prefix", "open prefixes": "empty_prefix", "open suffix": "empty_suffix",
    "open suffixes": "empty_suffix", "ignite": "ignite_mag", "fire damage": "fire_dmg",
    # synonyms (the parser normalises resist/resistance/resistances -> res and light/ltng -> lightning)
    "health": "life", "maximum hp": "life", "max hp": "life", "flat life": "life", "lifes": "life",
    "% life": "life_pct", "percent life": "life_pct", "increased life": "life_pct",
    "fire res": "fire_res", "fr": "fire_res", "cold res": "cold_res", "cr": "cold_res",
    "lightning res": "lightning_res", "lr": "lightning_res", "chaos res": "chaos_res", "chaos resist": "chaos_res",
    "elemental res": "total_ele_res", "ele res": "total_ele_res", "total ele res": "total_ele_res",
    "total elemental res": "total_ele_res", "res total": "total_res", "all ele res": "all_ele_res_mod",
    "all elemental res": "all_ele_res_mod", "all res": "all_ele_res_mod",
    "mp": "mana", "max mana": "mana", "maximum mana": "mana", "energyshield": "es", "energy": "es",
    "attributes all": "all_attr", "all stats": "all_attr", "all attribute": "all_attr",
    "movespeed": "move_speed", "movement": "move_speed", "move": "move_speed", "mov speed": "move_speed",
    "castspeed": "cast_speed", "cast": "cast_speed", "proj": "proj_levels", "projectile": "proj_levels",
    "projectile skills": "proj_levels", "projectile skill levels": "proj_levels",
    "stun": "stun_threshold", "global armour": "armour_flat", "ar": "armour_flat",
    "free prefix": "empty_prefix", "free prefixes": "empty_prefix", "open prefixs": "empty_prefix",
    "free suffix": "empty_suffix", "free suffixes": "empty_suffix", "ignite magnitude": "ignite_mag",
    "fire dmg": "fire_dmg", "added fire": "added_fire_attacks", "fire to attacks": "added_fire_attacks",
    "added phys": "added_phys_attacks", "added physical": "added_phys_attacks", "flat phys": "added_phys_attacks",
    "phys to attacks": "added_phys_attacks", "added lightning": "added_lightning_attacks",
    "melee levels": "melee_levels", "melee level": "melee_levels", "melee skill levels": "melee_levels",
    "mana leech": "mana_leech_attacks",
}


# bases.json item class -> Trade Finder slot (item search typeahead)
CLASS_TO_SLOT: Dict[str, str] = {
    "Ring": "ring", "Amulet": "amulet", "Belt": "belt", "Helmet": "helmet", "Body Armour": "body",
    "Gloves": "gloves", "Boots": "boots", "Focus": "focus", "Buckler": "buckler", "Quiver": "quiver",
    "Crossbow": "crossbow", "Bow": "bow", "Spear": "spear", "Warstaff": "warstaff", "Two Hand Mace": "twomace",
    "One Hand Mace": "onemace", "Sceptre": "sceptre", "Staff": "staff", "Wand": "wand", "Talisman": "talisman",
    "Jewel": "jewel", "Dagger": "dagger", "Trap": "trap",
}


def item_index(bases: Dict[str, str], uniques=()) -> Dict[str, List[dict]]:
    """Names for the item search box: base types (scorer bases.json) and unique names (poe.ninja).

    bases: {base name: item class}; uniques: iterable of {"name", "base"} dicts. Only items whose class
    maps to a Trade Finder slot are listed, so picking one always sets a valid category."""
    out_b = sorted(({"name": n, "slot": CLASS_TO_SLOT[c]} for n, c in (bases or {}).items() if c in CLASS_TO_SLOT),
                   key=lambda x: x["name"])
    seen, out_u = set(), []
    for u in uniques or ():
        name, base = str(u.get("name") or "").strip(), str(u.get("base") or "").strip()
        slot = CLASS_TO_SLOT.get((bases or {}).get(base, ""))
        if not name or not slot or name.lower() in seen:
            continue
        seen.add(name.lower())
        out_u.append({"name": name, "base": base, "slot": slot})
    out_u.sort(key=lambda x: x["name"])
    return {"bases": out_b, "uniques": out_u}


def slots_for_ui() -> List[dict]:
    return [{"key": s.key, "label": s.label, "group": s.group, "stats": list(s.stats)} for s in SLOTS.values()]


def stats_for_ui() -> List[dict]:
    return [{"key": s.key, "label": s.label, "short": s.short, "unit": s.unit, "pseudo": bool(s.pseudo_id),
             "explicit": bool(s.explicit_id), "note": s.note} for s in STATS.values()]
