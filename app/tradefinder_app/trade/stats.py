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

    def trade_id(self, explicit_only: bool) -> Optional[str]:
        if explicit_only and self.explicit_id:
            return self.explicit_id
        return self.pseudo_id or self.explicit_id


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
    StatDef("spirit", "Spirit", None, "explicit.stat_3981240776", source="scorer"),
    StatDef("proj_levels", "+Level of all Projectile Skills", None, "explicit.stat_1202301673", source="scorer"),
    StatDef("stun_threshold", "Stun Threshold", None, "explicit.stat_915769802", source="scorer"),
    StatDef("life_pct", "% increased maximum Life", None, "explicit.stat_983749596", "%", source="scorer"),
    StatDef("armour_flat", "+ to Armour (global)", None, "explicit.stat_809229260", source="scorer"),
    StatDef("fire_dmg", "% increased Fire Damage", None, "explicit.stat_3962278098", "%", source="scorer"),
    StatDef("ignite_mag", "% increased Ignite Magnitude", None, "explicit.stat_3791899485", "%", source="scorer"),
    StatDef("added_fire_attacks", "Adds Fire damage to Attacks (avg)", None, "explicit.stat_1573130764",
            source="scorer", note="trade site compares the average of the two numbers"),
]}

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


_W = ("proj_levels", "added_fire_attacks", "fire_dmg", "ignite_mag", "empty_prefix", "empty_suffix")
SLOTS: Dict[str, SlotDef] = {s.key: s for s in [
    SlotDef("ring", "Ring", "accessory.ring", None, tuple(_RES + _ATTR + ["mana", "all_attr", "added_fire_attacks",
                                                                          "empty_prefix", "empty_suffix"])),
    SlotDef("amulet", "Amulet", "accessory.amulet", "Amulet",
            tuple(_RES + _ATTR + ["spirit", "proj_levels", "mana", "all_attr", "es", "empty_prefix", "empty_suffix"])),
    SlotDef("belt", "Belt", "accessory.belt", "Belt", tuple(_RES + ["str", "armour_flat", "stun_threshold",
                                                                     "empty_prefix", "empty_suffix"])),
    SlotDef("helmet", "Helmet", "armour.helmet", "Helmet", tuple(_ARMOUR)),
    SlotDef("body", "Body Armour", "armour.chest", "Body Armour", tuple(_ARMOUR + ["spirit", "life_pct"])),
    SlotDef("gloves", "Gloves", "armour.gloves", "Gloves", tuple(_ARMOUR + ["added_fire_attacks"])),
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
}


def slots_for_ui() -> List[dict]:
    return [{"key": s.key, "label": s.label, "group": s.group, "stats": list(s.stats)} for s in SLOTS.values()]


def stats_for_ui() -> List[dict]:
    return [{"key": s.key, "label": s.label, "unit": s.unit, "pseudo": bool(s.pseudo_id),
             "explicit": bool(s.explicit_id), "note": s.note} for s in STATS.values()]
