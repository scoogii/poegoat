#!/usr/bin/env python3
"""
PoE2 item scorer — rate candidate items 0-10 against a Path of Building (PoB) build.

Pure standard library.  See README.md for usage.

Subcommands
  profile   show the derived build profile, archetype, weights and benchmark
  score     score one or more candidate items (Ctrl+C text or trade2 fetch JSON)
  rank      same as score, but print a sorted table first (good for many items)
  needs     per-slot shopping list + draft trade2 query JSON + benchmark section
  refs      manage persisted reference builds (refs/ folder): add / list / rm
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import math
import os
import re
import statistics
import sys
import urllib.error
import urllib.request
import zlib
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REFS_DIR = os.path.join(HERE, "refs")

# =============================================================================
# CONFIG — tune me.  Weights are "points per unit"; 1 point ~= 1 effective life.
# =============================================================================
CONFIG: Dict[str, Any] = {
    # --- base weights (points per 1 unit of the stat, AFTER effective conversion) ---
    "weights": {
        # defence
        "life_eff": 1.0,            # per effective life (flat life x (1 + %inc life))
        "defence_eff": 0.12,        # per effective armour/evasion point (1000 armour ~ 120 life)
        "es": 0.3,                  # per energy shield point (build has ~150 ES; low value)
        "stun_eff": 0.25,           # per point of stun threshold
        "chaos_res_low": 4.0,       # per chaos res % below chaos_soft_target
        "chaos_res_high": 2.0,      # per chaos res % from soft target up to cap
        "ele_res_to_cap": 8.0,      # per % that moves an element toward its cap
        "ele_res_overcap": 0.8,     # per % of overcap inside the buffer (curse/exposure safety)
        "attr_deficit": 6.0,        # per attribute point that closes a gem/gear requirement gap
        "attr_surplus": 1.0,        # per attribute point beyond requirements
        "spirit": 1.5,              # per spirit point
        "mana": 0.1,
        "life_regen_flat": 1.0,     # per life/sec
        "life_regen_pct": 30.0,     # per 1% max life regen per second
        "recoup": 10.0,             # per 1% damage recouped as life
        "flask_life": 0.4,
        "move_speed": 4.0,
        "armour_to_ele": 3.0,       # "% of Armour also applies to Elemental Damage"
        "attr_req_reduction": 2.0,  # "% reduced Attribute Requirements"
        "mana_regen": 0.2,
        "charm_slots": 12.0,        # per extra charm slot on a belt
        "accuracy": 0.05,
        "rarity": 0.2,
        # offence (multiplied by build-relevance factor, see derive_weights)
        "proj_levels": 70.0,        # +1 to Level of all Projectile Skills
        "attack_levels": 50.0,
        "fire_levels": 45.0,
        "fire_dmg": 3.0,            # per 1% increased Fire Damage
        "ele_dmg_attacks": 3.0,
        "ele_dmg": 2.5,
        "attack_dmg": 1.5,
        "proj_dmg": 2.5,
        "crossbow_dmg": 2.5,
        "grenade_dmg": 2.5,
        "ignite_mag": 3.5,          # per 1% increased Ignite / damaging ailment magnitude
        "ignite_chance": 0.8,       # Flammability Magnitude
        "ailment_duration": 2.0,
        "gain_as_fire": 8.0,
        "added_fire": 1.2,          # per point of AVERAGE local added fire (weapon)
        "added_fire_attacks": 1.6,  # per point of AVERAGE global added fire to attacks
        "added_phys": 1.0,
        "added_phys_attacks": 1.3,
        "added_other_ele": 0.2,     # cold/lightning added damage (doesn't ignite)
        "phys_pct": 0.8,            # local % physical damage (weapon)
        "attack_speed": 4.0,
        "crit_chance": 0.4,
        "crit_dmg": 0.4,
        "cdr": 2.0,
        "aoe": 1.2,
        "reload_speed": 2.0,
        "extra_bolt": 40.0,
        # grenades (PoE2 1.0 wording verified against Exiled-Exchange-2 stats.ndjson, see MOD_RULES)
        "grenade_proj": 60.0,       # "Grenade Skills Fire an additional Projectile"
        "grenade_twice": 1.5,       # per 1% "Grenades have #% chance to activate a second time"
        "grenade_cdr": 2.5,         # per 1% increased Cooldown Recovery Rate for Grenade Skills
        "grenade_duration": 0.3,    # per 1% increased Skill Effect Duration for Grenade Skills
        "grenade_cd_uses": 25.0,    # "Grenade Skills have +# Cooldown Use(s)"
        "grenade_levels": 45.0,     # "+# to Level of all Grenade Skill Gems"
        "phys_as_fire": 6.0,        # per 1% "Gain #% of Physical Damage as Extra Fire Damage"
        "phys_to_fire": 1.0,        # per 1% "#% of Physical Damage Converted to Fire Damage"
    },
    # A weapon set whose skills convert physical to fire (Oil Grenade's oil ground) scales physical
    # weapon damage into fire/ignite: physical weights on that set are multiplied by this.
    "phys_to_fire_bonus": 1.25,
    # offensive weights are multiplied by this when the build does NOT use the mechanic
    "irrelevant_factor": 0.2,
    # Pain-point multipliers: applied when the condition holds for the build
    "pain_points": {
        "low_life": {"below": 3500, "stat": "Life", "mult": {"life_eff": 1.3}},
        "low_chaos": {"below": 40, "stat": "ChaosResist", "mult": {"chaos_res_low": 1.5, "chaos_res_high": 1.3}},
        "big_hits": {"below": 5000, "stat": "PhysicalMaximumHitTaken", "mult": {"defence_eff": 1.3, "stun_eff": 1.4, "life_eff": 1.1}},
    },
    "res_cap": 75,                 # default elemental cap if PoB doesn't expose max res
    "overcap_buffer": 15,          # overcap beyond this is worth nothing
    "chaos_soft_target": 40,
    "chaos_cap": 75,
    "str_life_per_point": 2,       # PoE2: +2 base maximum Life per Strength (tune if wrong)
    "evasion_counts_as_armour": 1.0,   # Gemling build converts evasion -> armour; 1.0 = same value
    "count_bonded_mods": True,     # count "Bonded:" rune lines (set False if yours are inactive)
    "spirit_not_in_pob": 0,        # extra spirit you have in-game that PoB doesn't show (quests etc.)
    # score mapping: score = 5 + 5*tanh(total_points / score_scale); 5.0 = sidegrade
    "score_scale": 250.0,
    "fail_cap": 3.0,               # max score when a hard constraint fails
    # Benchmark (reference builds) — bonus points for closing the gap to the ref median
    "benchmark": {
        "enabled": True,
        "gap_points": {            # points for closing 100% of the gap on that stat ...
            "Life": 60, "Armour": 40, "ChaosResist": 30, "Str": 15, "Dex": 10, "Int": 15, "Spirit": 20,
        },
        "gap_floor": {             # ... where a gap smaller than this counts as this big (stops a
            "Life": 300, "Armour": 3000, "ChaosResist": 20, "Str": 20, "Dex": 20, "Int": 20, "Spirit": 30,
        },                         #     1-point gap from paying the full bonus)
        "slot_profile_points": 40, # points for going 0% -> 100% match of the ref slot profile
        "min_similarity": 0.25,    # refs less similar than this to your archetype are ignored
    },
    # Price normalisation to exalted orbs.  THESE ARE PLACEHOLDERS — update to the live
    # market (or pass --rate divine=NNN on the command line).
    "currency_to_exalted": {
        "exalted": 1.0, "divine": 100.0, "chaos": 0.1, "regal": 0.3, "alch": 0.05,
        "annul": 5.0, "vaal": 0.5, "mirror": 100000.0, "gold": 0.0,
    },
}

# Slots considered "gear" for needs/benchmarks (flasks/charms ignored)
GEAR_SLOTS = ["Weapon 1", "Weapon 1 Swap", "Helmet", "Body Armour", "Gloves", "Boots",
              "Amulet", "Ring 1", "Ring 2", "Belt"]
ARMOUR_SLOTS = {"Helmet", "Body Armour", "Gloves", "Boots"}
WEAPON_SLOTS = {"Weapon 1", "Weapon 1 Swap", "Weapon 2", "Weapon 2 Swap"}

CATEGORY_TO_SLOTS = {
    "Ring": ["Ring 1", "Ring 2"], "Amulet": ["Amulet"], "Belt": ["Belt"], "Helmet": ["Helmet"],
    "Gloves": ["Gloves"], "Boots": ["Boots"], "Body Armour": ["Body Armour"],
    "Crossbow": ["Weapon 1"], "Bow": ["Weapon 1"], "Quarterstaff": ["Weapon 1"],
    "Two Hand Mace": ["Weapon 1"], "Spear": ["Weapon 1"],
}
SLOT_TO_CATEGORY = {"Ring 1": "Ring", "Ring 2": "Ring", "Amulet": "Amulet", "Belt": "Belt",
                    "Helmet": "Helmet", "Gloves": "Gloves", "Boots": "Boots",
                    "Body Armour": "Body Armour", "Weapon 1": "Crossbow", "Weapon 1 Swap": "Crossbow"}
TRADE_CATEGORY = {"Ring": "accessory.ring", "Amulet": "accessory.amulet", "Belt": "accessory.belt",
                  "Helmet": "armour.helmet", "Gloves": "armour.gloves", "Boots": "armour.boots",
                  "Body Armour": "armour.chest", "Crossbow": "weapon.crossbow"}

# Trade2 stat ids verified against Kvan7/Exiled-Exchange-2 renderer/public/data/en/stats.ndjson
# (commit a025aeb, 2026-12-17).  Text is the trade-site display text.
TRADE_STATS = {
    "life":        ("pseudo.pseudo_total_life", "+# total maximum Life"),
    "fire_res":    ("pseudo.pseudo_total_fire_resistance", "+#% total to Fire Resistance"),
    "cold_res":    ("pseudo.pseudo_total_cold_resistance", "+#% total to Cold Resistance"),
    "light_res":   ("pseudo.pseudo_total_lightning_resistance", "+#% total to Lightning Resistance"),
    "chaos_res":   ("pseudo.pseudo_total_chaos_resistance", "+#% total to Chaos Resistance"),
    "ele_res":     ("pseudo.pseudo_total_elemental_resistance", "+#% total Elemental Resistance"),
    "str":         ("pseudo.pseudo_total_strength", "+# total to Strength"),
    "dex":         ("pseudo.pseudo_total_dexterity", "+# total to Dexterity"),
    "int":         ("pseudo.pseudo_total_intelligence", "+# total to Intelligence"),
    "all_attr":    ("pseudo.pseudo_total_all_attributes", "+# total to all Attributes"),
    "move_speed":  ("pseudo.pseudo_increased_movement_speed", "#% increased Movement Speed"),
    "spirit":      ("explicit.stat_3981240776", "+# to Spirit"),
    "proj_levels": ("explicit.stat_1202301673", "+# to Level of all Projectile Skills"),
    "stun_flat":   ("explicit.stat_915769802", "+# to Stun Threshold"),
    "fire_dmg":    ("explicit.stat_3962278098", "#% increased Fire Damage"),
    "ele_dmg_attacks": ("explicit.stat_387439868", "#% increased Elemental Damage with Attacks"),
    "ignite_mag":  ("explicit.stat_3791899485", "#% increased Ignite Magnitude"),
    "added_fire_attacks": ("explicit.stat_1573130764", "Adds # to # Fire damage to Attacks"),
    "added_fire_local": ("explicit.stat_709508406", "Adds # to # Fire Damage (local)"),
    "phys_pct_local": ("explicit.stat_1509134228", "#% increased Physical Damage (local)"),
    "attack_speed_local": ("explicit.stat_210067635", "#% increased Attack Speed (local)"),
    "armour_flat_global": ("explicit.stat_809229260", "+# to Armour"),
    "armour_to_ele": (None, "+#% of Armour also applies to Elemental Damage"),  # TODO: id not verified
    "life_pct":    ("explicit.stat_983749596", "#% increased maximum Life"),
    # grenade weapon mods: EE2 stats.ndjson (commit a025aeb)
    "grenade_proj": ("explicit.stat_1980802737", "Grenade Skills Fire an additional Projectile"),
    "grenade_twice": ("explicit.stat_538981065", "Grenades have #% chance to activate a second time"),
    "grenade_cdr": ("explicit.stat_1544773869", "#% increased Cooldown Recovery Rate for Grenade Skills"),
    "grenade_dmg": ("explicit.stat_3131442032", "#% increased Grenade Damage"),
}

# =============================================================================
# Mod parsing — regex table.  Each rule: (regex, [(stat_key, group_index or callable)])
# Lines are normalised first (tags stripped, trade markup removed, lower-cased).
# =============================================================================
N = r"([+-]?\d+(?:\.\d+)?)"
ELE = {"fire": "fire_res", "cold": "cold_res", "lightning": "light_res", "chaos": "chaos_res"}
ATTR = {"strength": "str", "dexterity": "dex", "intelligence": "int"}


def _sgn(word: str) -> int:
    return -1 if word in ("reduced", "less") else 1


MOD_RULES: List[Tuple[str, Any]] = [
    (rf"^{N} to maximum life$", lambda m: {"life": float(m[1])}),
    (rf"^{N}% (increased|reduced) maximum life$", lambda m: {"life_pct": _sgn(m[2]) * float(m[1])}),
    (rf"^{N} to maximum mana$", lambda m: {"mana": float(m[1])}),
    (rf"^{N} to maximum energy shield$", lambda m: {"es_flat": float(m[1])}),
    (rf"^{N}% to (fire|cold|lightning|chaos) resistance$", lambda m: {ELE[m[2]]: float(m[1])}),
    (rf"^{N}% to all elemental resistances$",
     lambda m: {"fire_res": float(m[1]), "cold_res": float(m[1]), "light_res": float(m[1])}),
    (rf"^{N}% to all resistances$",
     lambda m: {"fire_res": float(m[1]), "cold_res": float(m[1]), "light_res": float(m[1]), "chaos_res": float(m[1])}),
    (rf"^{N}% to (fire|cold|lightning|chaos) and (fire|cold|lightning|chaos) resistances$",
     lambda m: {ELE[m[2]]: float(m[1]), ELE[m[3]]: float(m[1])}),
    (rf"^{N} to (strength|dexterity|intelligence)$", lambda m: {ATTR[m[2]]: float(m[1])}),
    (rf"^{N} to (strength|dexterity|intelligence) and (strength|dexterity|intelligence)$",
     lambda m: {ATTR[m[2]]: float(m[1]), ATTR[m[3]]: float(m[1])}),
    (rf"^{N} to all attributes$", lambda m: {"str": float(m[1]), "dex": float(m[1]), "int": float(m[1])}),
    (rf"^{N} to spirit$", lambda m: {"spirit": float(m[1])}),
    (rf"^{N} to armour$", lambda m: {"armour_flat": float(m[1])}),
    (rf"^{N} to evasion rating$", lambda m: {"evasion_flat": float(m[1])}),
    (rf"^{N} to armour and evasion rating$", lambda m: {"armour_flat": float(m[1]), "evasion_flat": float(m[1])}),
    (rf"^{N}% (increased|reduced) armour$", lambda m: {"armour_inc": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) evasion rating$", lambda m: {"evasion_inc": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) armour and evasion(?: rating)?$",
     lambda m: {"armour_inc": _sgn(m[2]) * float(m[1]), "evasion_inc": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) (?:armour and energy shield|evasion and energy shield|armour, evasion and energy shield)$",
     lambda m: {"armour_inc": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) global armour, evasion and energy shield$",
     lambda m: {"global_def_inc": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) energy shield$", lambda m: {}),
    (rf"^{N} to stun threshold$", lambda m: {"stun_flat": float(m[1])}),
    (rf"^{N}% (increased|reduced) stun threshold$", lambda m: {"stun_pct": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) fire damage$", lambda m: {"fire_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) elemental damage with attacks$", lambda m: {"ele_dmg_attacks": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) elemental damage$", lambda m: {"ele_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) attack damage$", lambda m: {"attack_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) projectile damage$", lambda m: {"proj_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) damage with crossbows$", lambda m: {"crossbow_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) (?:grenade damage|damage with grenades)$", lambda m: {"grenade_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) (?:ignite magnitude|magnitude of ignite(?: you inflict)?|magnitude of (?:damaging )?ailments you inflict)$",
     lambda m: {"ignite_mag": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) flammability magnitude$", lambda m: {"ignite_chance": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) (?:ignite duration on enemies|duration of (?:damaging )?ailments on enemies)$",
     lambda m: {"ailment_duration": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% more ignite duration$", lambda m: {"ailment_duration": float(m[1])}),
    (rf"^{N} to level of all projectile skills$", lambda m: {"proj_levels": float(m[1])}),
    (rf"^{N} to level of all attack skills$", lambda m: {"attack_levels": float(m[1])}),
    (rf"^{N} to level of all fire skills$", lambda m: {"fire_levels": float(m[1])}),
    (rf"^{N}% (increased|reduced) attack speed$", lambda m: {"attack_speed": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) physical damage$", lambda m: {"phys_pct": _sgn(m[2]) * float(m[1])}),
    (rf"^adds {N} to {N} fire damage$", lambda m: {"added_fire": (float(m[1]) + float(m[2])) / 2}),
    (rf"^adds {N} to {N} fire damage to attacks$", lambda m: {"added_fire_attacks": (float(m[1]) + float(m[2])) / 2}),
    (rf"^adds {N} to {N} physical damage$", lambda m: {"added_phys": (float(m[1]) + float(m[2])) / 2}),
    (rf"^adds {N} to {N} physical damage to attacks$", lambda m: {"added_phys_attacks": (float(m[1]) + float(m[2])) / 2}),
    (rf"^adds {N} to {N} (?:cold|lightning) damage(?: to attacks)?$", lambda m: {"added_other_ele": (float(m[1]) + float(m[2])) / 2}),
    (rf"^gain {N}% of damage as extra fire damage$", lambda m: {"gain_as_fire": float(m[1])}),
    (rf"^{N} to accuracy rating$", lambda m: {"accuracy": float(m[1])}),
    (rf"^{N}% (increased|reduced) critical hit chance(?: for attacks)?$", lambda m: {"crit_chance": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) critical damage bonus$", lambda m: {"crit_dmg": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) movement speed$", lambda m: {"move_speed": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% of damage taken recouped as life$", lambda m: {"recoup": float(m[1])}),
    (rf"^regenerate {N} life per second$", lambda m: {"life_regen_flat": float(m[1])}),
    (rf"^regenerate {N}% of maximum life per second$", lambda m: {"life_regen_pct": float(m[1])}),
    (rf"^{N}% (increased|reduced) life recovery from flasks$", lambda m: {"flask_life": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) mana regeneration rate$", lambda m: {"mana_regen": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) cooldown recovery rate$", lambda m: {"cdr": _sgn(m[2]) * float(m[1])}),
    # grenades (EE2 stats.ndjson: explicit.stat_1980802737 / 538981065 / 1544773869 / 1365232741 / 2250681686,
    # rune.stat_3268281424); Redemption, Trarthan Cannon and grenade jewels use this wording
    (r"^grenade skills fire an additional projectile$", lambda m: {"grenade_proj": 1.0}),
    (rf"^grenade skills fire {N} additional projectiles$", lambda m: {"grenade_proj": float(m[1])}),
    (rf"^grenades have {N}% chance to activate a second time$", lambda m: {"grenade_twice": float(m[1])}),
    (r"^grenades activate a second time$", lambda m: {"grenade_twice": 100.0}),
    (rf"^{N}% (increased|reduced) cooldown recovery rate for grenade skills$",
     lambda m: {"grenade_cdr": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) skill effect duration for grenade skills$",
     lambda m: {"grenade_duration": _sgn(m[2]) * float(m[1])}),
    (rf"^grenade skills have {N} cooldown uses?$", lambda m: {"grenade_cd_uses": float(m[1])}),
    (rf"^{N} to level of all grenade skill(?: gem)?s$", lambda m: {"grenade_levels": float(m[1])}),
    (rf"^gain {N}% of physical damage as extra fire damage$", lambda m: {"phys_as_fire": float(m[1])}),
    (rf"^attacks gain {N}% of damage as extra fire damage$", lambda m: {"gain_as_fire": float(m[1])}),
    (rf"^{N}% of physical damage converted to fire damage$", lambda m: {"phys_to_fire": float(m[1])}),
    # Redemption's Explosive Rhythm / Fervour: recognised, not weighted (PoB models it)
    (r"^gain 1 explosive rhythm every \d+ times? you use a grenade skill$", lambda m: {}),
    (r"^remove all explosive rhythm on reaching \d+ to gain explosive fervour for \d+ seconds$", lambda m: {}),
    (rf"^{N}% (increased|reduced) area of effect$", lambda m: {"aoe": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) rarity of items found$", lambda m: {"rarity": _sgn(m[2]) * float(m[1])}),
    (rf"^{N}% of armour also applies to elemental damage$", lambda m: {"armour_to_ele": float(m[1])}),
    (rf"^{N}% (increased|reduced) attribute requirements$", lambda m: {"attr_req_reduction": -_sgn(m[2]) * float(m[1])}),
    (rf"^{N}% (increased|reduced) reload speed$", lambda m: {"reload_speed": _sgn(m[2]) * float(m[1])}),
    (r"^loads an additional bolt$", lambda m: {"extra_bolt": 1.0}),
    (rf"^has {N} charm slots?$", lambda m: {"charm_slots": float(m[1])}),
    (rf"^loads {N} additional bolts$", lambda m: {"extra_bolt": float(m[1])}),
]
MOD_RULES_C = [(re.compile(rx, re.I), fn) for rx, fn in MOD_RULES]

STAT_LABEL = {
    "life": "life", "life_pct": "% max life", "mana": "mana", "es_flat": "ES", "fire_res": "fire res",
    "cold_res": "cold res", "light_res": "lightning res", "chaos_res": "chaos res", "str": "Str",
    "dex": "Dex", "int": "Int", "spirit": "spirit", "armour_flat": "armour", "evasion_flat": "evasion",
    "stun_flat": "stun threshold", "stun_pct": "% stun threshold", "fire_dmg": "% fire dmg",
    "ele_dmg_attacks": "% ele dmg w/ attacks", "ele_dmg": "% ele dmg", "attack_dmg": "% attack dmg",
    "proj_dmg": "% proj dmg", "crossbow_dmg": "% crossbow dmg", "grenade_dmg": "% grenade dmg",
    "ignite_mag": "% ignite magnitude", "ignite_chance": "% flammability", "ailment_duration": "% ailment duration",
    "proj_levels": "proj skill levels", "attack_levels": "attack skill levels", "fire_levels": "fire skill levels",
    "attack_speed": "% attack speed", "phys_pct": "% phys dmg", "added_fire": "avg added fire (local)",
    "added_fire_attacks": "avg added fire to attacks", "added_phys": "avg added phys (local)",
    "added_phys_attacks": "avg added phys to attacks", "added_other_ele": "avg added cold/lightning",
    "gain_as_fire": "% gain as fire", "accuracy": "accuracy", "crit_chance": "% crit chance",
    "crit_dmg": "% crit dmg", "move_speed": "% move speed", "recoup": "% recoup", "life_regen_flat": "life regen/s",
    "life_regen_pct": "% life regen/s", "flask_life": "% flask life", "mana_regen": "% mana regen",
    "cdr": "% cooldown recovery", "aoe": "% AoE", "rarity": "% rarity", "armour_to_ele": "% armour vs ele",
    "attr_req_reduction": "% reduced attr reqs", "reload_speed": "% reload speed", "extra_bolt": "extra bolt", "charm_slots": "charm slots",
    "armour_inc": "% inc armour (local/global)", "evasion_inc": "% inc evasion", "global_def_inc": "% global defences",
    "grenade_proj": "extra grenade projectile", "grenade_twice": "% grenades activate twice",
    "grenade_cdr": "% grenade cooldown recovery", "grenade_duration": "% grenade skill duration",
    "grenade_cd_uses": "grenade cooldown uses", "grenade_levels": "grenade skill levels",
    "phys_as_fire": "% phys as extra fire", "phys_to_fire": "% phys converted to fire",
}
OFFENCE_KEYS = ["proj_levels", "attack_levels", "fire_levels", "fire_dmg", "ele_dmg_attacks", "ele_dmg",
                "attack_dmg", "proj_dmg", "crossbow_dmg", "grenade_dmg", "ignite_mag", "ignite_chance",
                "ailment_duration", "gain_as_fire", "added_fire", "added_fire_attacks", "added_phys",
                "added_phys_attacks", "added_other_ele", "phys_pct", "attack_speed", "crit_chance", "crit_dmg",
                "cdr", "aoe", "reload_speed", "extra_bolt", "accuracy", "grenade_proj", "grenade_twice", "grenade_cdr",
                "grenade_duration", "grenade_cd_uses", "grenade_levels", "phys_as_fire", "phys_to_fire"]
MISC_KEYS = ["charm_slots", "mana", "life_regen_flat", "life_regen_pct", "recoup", "flask_life", "move_speed",
             "armour_to_ele", "attr_req_reduction", "mana_regen", "rarity"]

META_PREFIXES = (
    "item class:", "rarity:", "item level:", "levelreq:", "level:", "quality:", "sockets:", "rune:",
    "unique id:", "implicits:", "requires", "requirements:", "str:", "dex:", "int:", "strength:",
    "dexterity:", "intelligence:", "armour:", "evasion:", "evasion rating:", "energy shield:",
    "charm slots:", "physical damage:", "elemental damage:", "fire damage:", "cold damage:",
    "lightning damage:", "chaos damage:", "critical hit chance:", "attacks per second:", "reload time:",
    "note:", "stack size:", "radius:", "block chance:", "grants skill:", "selected variant:", "variant:",
    "prefix:", "suffix:", "crafted:", "league:", "base variant:", "selected base variant:", "has alt variant",
    "limited to:", "item class", "spirit:", "--------", "corrupted", "mirrored", "unidentified", "sanctified",
    "catalyst:", "talisman tier:", "search:", "~price", "~b/o", "new item", "unscalable value",
)

_BASES: Optional[Dict[str, str]] = None


def bases() -> Dict[str, str]:
    global _BASES
    if _BASES is None:
        try:
            with open(os.path.join(HERE, "bases.json"), encoding="utf-8") as f:
                _BASES = json.load(f)["bases"]
        except (OSError, ValueError, KeyError):
            _BASES = {}
    return _BASES


def category_for_base(text: str) -> Optional[str]:
    """Find the item category from a base type / type line (longest match)."""
    if not text:
        return None
    b = bases()
    t = text.strip()
    if t in b:
        return b[t]
    best = None
    for name, cat in b.items():
        if name in t and (best is None or len(name) > len(best[0])):
            best = (name, cat)
    if best:
        return best[1]
    low = t.lower()
    for kw, cat in (("ring", "Ring"), ("amulet", "Amulet"), ("belt", "Belt"), ("crossbow", "Crossbow"),
                    ("helm", "Helmet"), ("gloves", "Gloves"), ("gauntlets", "Gloves"), ("boots", "Boots"),
                    ("greaves", "Boots")):
        if kw in low:
            return cat
    return None


# =============================================================================
# Line normalisation and parsing
# =============================================================================
_RANGE_RX = re.compile(r"\{range:([0-9.]+)\}")
_TAG_RX = re.compile(r"^(\{[^}]*\})+")
_PAREN_TAG_RX = re.compile(r"\s*\((implicit|rune|enchant|crafted|desecrated|fractured|augmented|"
                           r"unmet|scourge|mutated|sanctified|veiled)\)\s*$", re.I)
_TRADE_MARKUP_RX = re.compile(r"\[([^\]|]+)\|([^\]]+)\]")
_TRADE_MARKUP2_RX = re.compile(r"\[([^\]]+)\]")
_RANGE_VAL_RX = re.compile(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)")


def normalise_line(raw: str, selected_variant: Optional[str] = None) -> Optional[str]:
    """Return a normalised mod line or None if the line should be ignored."""
    line = html.unescape(raw.strip())
    if not line:
        return None
    if re.match(r"^\{\s*(prefix|suffix|implicit|unique|crafted|desecrated)\b.*\}$", line, re.I):
        return None  # advanced copy header like "{ Prefix Modifier "Hale" (Tier: 3) }"
    if line.startswith("{base:"):
        return None
    vm = re.search(r"\{variant:([0-9,]+)\}", line)
    if vm and selected_variant and selected_variant not in vm.group(1).split(","):
        return None
    rng = 0.5
    rm = _RANGE_RX.search(line)
    if rm:
        rng = float(rm.group(1))
    line = _TAG_RX.sub("", line).strip()
    # PoB range syntax "(7-13)" -> value at the roll position
    def _lerp(m):
        lo, hi = float(m.group(1)), float(m.group(2))
        v = lo + (hi - lo) * rng
        return str(int(v)) if float(v).is_integer() or abs(hi - lo) >= 1 else f"{v:.2f}"
    line = _RANGE_VAL_RX.sub(_lerp, line)
    line = _TRADE_MARKUP_RX.sub(lambda m: m.group(2), line)
    line = _TRADE_MARKUP2_RX.sub(lambda m: m.group(1), line)
    line = re.sub(r"\s*—\s*unscalable value\s*$", "", line, flags=re.I)
    while True:
        new = _PAREN_TAG_RX.sub("", line)
        if new == line:
            break
        line = new
    if line.lower().startswith("bonded:"):
        if not CONFIG["count_bonded_mods"]:
            return None
        line = line[7:].strip()
    line = re.sub(r"\s+", " ", line).strip().rstrip(".")
    return line or None


def mod_text(x: Any) -> str:
    """One mod line from trade/PoB data as text. The live trade2 API can put objects (not strings)
    in mod arrays, e.g. {"text": ...}; anything else becomes str(x)."""
    if x is None:
        return ""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        for k in ("text", "description", "name", "value"):
            v = x.get(k)
            if isinstance(v, str) and v.strip():
                return v
        return ""
    if isinstance(x, (list, tuple)):
        return " ".join(mod_text(v) for v in x).strip()
    return str(x)


def mod_texts(lines: Any) -> List[str]:
    if lines is None:
        return []
    if not isinstance(lines, (list, tuple)):
        lines = [lines]
    return [t for t in (mod_text(x) for x in lines) if t.strip()]


def parse_mod_lines(lines: List[str], selected_variant: Optional[str] = None) -> Tuple[Dict[str, float], List[str]]:
    stats: Dict[str, float] = {}
    unparsed: List[str] = []
    for raw in mod_texts(lines):
        line = normalise_line(raw, selected_variant)
        if not line:
            continue
        low = line.lower()
        if low.startswith(META_PREFIXES):
            continue
        matched = False
        for rx, fn in MOD_RULES_C:
            m = rx.match(low)
            if m:
                for k, v in fn(m).items():
                    stats[k] = stats.get(k, 0.0) + v
                matched = True
                break
        if not matched and re.search(r"\d", line):
            unparsed.append(line)
    return stats, unparsed


class Item:
    def __init__(self):
        self.name = ""
        self.base = ""
        self.rarity = ""
        self.category: Optional[str] = None
        self.stats: Dict[str, float] = {}
        self.unparsed: List[str] = []
        self.props: Dict[str, float] = {}   # armour / evasion / es from item header
        self.reqs: Dict[str, float] = {}    # level / str / dex / int
        self.price: Optional[Tuple[float, str]] = None
        self.source = ""
        self.mod_lines: List[str] = []
        self.raw = ""                       # the item's own PoB text (builds only), e.g. for PoB calculations

    @property
    def label(self) -> str:
        if self.name and self.base and self.name != self.base:
            return f"{self.name} ({self.base})"
        return self.name or self.base or "?"

    def summary(self, keys_max: int = 8) -> str:
        parts = []
        order = ["life", "fire_res", "cold_res", "light_res", "chaos_res", "str", "dex", "int", "spirit",
                 "stun_flat", "proj_levels"]
        shown = set()
        for k in order + sorted(self.stats):
            if k in self.stats and k not in shown and abs(self.stats[k]) > 1e-9:
                shown.add(k)
                v = self.stats[k]
                lab = STAT_LABEL.get(k, k)
                if k.endswith("_res"):
                    parts.append(f"{v:+.0f}% {lab}")
                else:
                    parts.append(f"{v:+.0f} {lab}" if v.is_integer() else f"{v:+.1f} {lab}")
        if self.props.get("armour") or self.props.get("evasion"):
            parts.append(f"{self.props.get('armour', 0):.0f}AR/{self.props.get('evasion', 0):.0f}EV")
        return ", ".join(parts[:keys_max]) + (" ..." if len(parts) > keys_max else "")


def _parse_reqs(line: str, reqs: Dict[str, float]):
    for m in re.finditer(r"(level|str|dex|int|strength|dexterity|intelligence)\s*:?\s*(\d+)|(\d+)\s*(str|dex|int)\b",
                         line, re.I):
        if m.group(1):
            key, val = m.group(1).lower()[:3], float(m.group(2))
        else:
            key, val = m.group(4).lower(), float(m.group(3))
        key = "level" if key == "lev" else key
        reqs[key] = val


CURRENCY_ALIASES = {
    "ex": "exalted", "exa": "exalted", "exalt": "exalted", "exalted": "exalted", "exalts": "exalted",
    "div": "divine", "divine": "divine", "divines": "divine", "d": "divine",
    "c": "chaos", "chaos": "chaos", "regal": "regal", "alch": "alch", "alchemy": "alch",
    "annul": "annul", "vaal": "vaal", "mirror": "mirror", "gold": "gold",
}


def parse_price(s: str) -> Optional[Tuple[float, str]]:
    m = re.search(r"(\d+(?:\.\d+)?)\s*([a-zA-Z]+)", s or "")
    if not m:
        return None
    cur = CURRENCY_ALIASES.get(m.group(2).lower(), m.group(2).lower())
    return float(m.group(1)), cur


def price_in_ex(price: Optional[Tuple[float, str]]) -> Optional[float]:
    if not price:
        return None
    rate = CONFIG["currency_to_exalted"].get(price[1])
    return None if rate is None else price[0] * rate


def parse_item_text(text: str, source: str = "text") -> Item:
    """Parse PoE2 Ctrl+C / Ctrl+Alt+C item text or PoB raw item text."""
    it = Item()
    it.source = source
    text = html.unescape(re.sub(r"<ModRange[^>]*/>", "", text))
    lines = [l.strip() for l in text.strip().splitlines()]
    selected_variant = None
    item_class = None
    header: List[str] = []
    body: List[str] = []
    i = 0
    in_req_block = False
    while i < len(lines):
        l = lines[i]
        low = l.lower()
        if low.startswith("item class:"):
            item_class = l.split(":", 1)[1].strip()
        elif low.startswith("rarity:"):
            it.rarity = l.split(":", 1)[1].strip().title()
            j = i + 1
            while j < len(lines) and len(header) < 2 and lines[j] and lines[j] != "--------" and ":" not in lines[j] \
                    and not lines[j].startswith("{"):
                header.append(lines[j])
                j += 1
            i = j
            continue
        elif low.startswith("selected variant:"):
            selected_variant = l.split(":", 1)[1].strip()
        elif re.match(r"^(armour|evasion rating|evasion|energy shield)\s*:", low):
            key = {"armour": "armour", "evasion rating": "evasion", "evasion": "evasion",
                   "energy shield": "es"}[low.split(":")[0].strip()]
            m = re.search(r"(\d+)", l.split(":", 1)[1])
            if m:
                it.props[key] = float(m.group(1))
        elif low.startswith("requires") or low.startswith("levelreq:"):
            _parse_reqs(l.replace("LevelReq", "Level"), it.reqs)
        elif low.startswith("requirements:"):
            in_req_block = True
        elif in_req_block and re.match(r"^(level|str|dex|int|strength|dexterity|intelligence)\s*:", low):
            _parse_reqs(l, it.reqs)
        elif low.startswith("note:"):
            it.price = parse_price(l.split(":", 1)[1])
        elif l == "--------":
            in_req_block = False
        else:
            body.append(l)
        i += 1
    if header:
        if len(header) >= 2 and it.rarity in ("Rare", "Unique"):
            it.name, it.base = header[0], header[1]
        else:
            it.name = header[0]
            it.base = header[-1]
    it.stats, it.unparsed = parse_mod_lines(body, selected_variant)
    it.mod_lines = [l for l in body if l and l != "--------"]
    cat = None
    if item_class:
        ic = item_class.rstrip("s") if not item_class.lower().endswith("armours") else "Body Armour"
        ic = {"Ring": "Ring", "Amulet": "Amulet", "Belt": "Belt", "Helmet": "Helmet", "Glove": "Gloves",
              "Gloves": "Gloves", "Boot": "Boots", "Boots": "Boots", "Body Armour": "Body Armour",
              "Crossbow": "Crossbow"}.get(ic, ic)
        cat = ic
    it.category = cat or category_for_base(it.base) or category_for_base(it.name)
    return it


def parse_trade_json(obj: Any) -> List[Item]:
    """Parse api/trade2/fetch response ({result:[...]}), a list of results, or one result/item."""
    if isinstance(obj, dict) and "result" in obj:
        results = obj["result"]
    elif isinstance(obj, list):
        results = obj
    else:
        results = [obj]
    items = []
    for r in results:
        if not r:
            continue
        item = r.get("item", r)
        listing = r.get("listing", {}) or {}
        it = Item()
        it.source = "trade"
        it.name = mod_text(item.get("name", "")) or ""
        it.base = mod_text(item.get("baseType")) or mod_text(item.get("typeLine", ""))
        it.rarity = str(item.get("rarity", "")).title()
        lines: List[str] = []
        for key in ("enchantMods", "runeMods", "implicitMods", "fracturedMods", "explicitMods",
                    "desecratedMods", "craftedMods", "mutatedMods"):
            lines.extend(mod_texts(item.get(key)))
        it.stats, it.unparsed = parse_mod_lines(lines)
        it.mod_lines = lines
        for p in item.get("properties", []) or []:
            pname = _TRADE_MARKUP2_RX.sub(lambda m: m.group(1).split("|")[-1], str(p.get("name", ""))).lower()
            vals = p.get("values") or []
            if vals and vals[0]:
                m = re.search(r"(\d+)", str(vals[0][0]))
                if m:
                    if pname == "armour":
                        it.props["armour"] = float(m.group(1))
                    elif pname.startswith("evasion"):
                        it.props["evasion"] = float(m.group(1))
                    elif pname == "energy shield":
                        it.props["es"] = float(m.group(1))
        for rq in item.get("requirements", []) or []:
            rname = _TRADE_MARKUP2_RX.sub(lambda m: m.group(1).split("|")[-1], str(rq.get("name", ""))).lower()
            vals = rq.get("values") or []
            if vals and vals[0]:
                m = re.search(r"(\d+)", str(vals[0][0]))
                if m:
                    key = {"level": "level", "str": "str", "strength": "str", "dex": "dex", "dexterity": "dex",
                           "int": "int", "intelligence": "int"}.get(rname)
                    if key:
                        it.reqs[key] = float(m.group(1))
        price = listing.get("price") or {}
        if price.get("amount") is not None:
            cur = CURRENCY_ALIASES.get(str(price.get("currency", "")).lower(), str(price.get("currency", "")).lower())
            it.price = (float(price["amount"]), cur)
        it.category = category_for_base(it.base) or category_for_base(mod_text(item.get("typeLine", "")))
        items.append(it)
    return items


def split_item_texts(text: str) -> List[str]:
    """Split a file containing several copied items.

    Items start at an 'Item Class:' line (or a 'Rarity:' line not preceded by one).
    Explicit separators '=====' / '#####' lines are also honoured.
    """
    text = text.replace("\r\n", "\n")
    chunks = re.split(r"\n\s*(?:={5,}|#{5,})\s*\n", "\n" + text + "\n")
    out = []
    for ch in chunks:
        lines = ch.strip().splitlines()
        cur: List[str] = []
        for idx, l in enumerate(lines):
            s = l.strip().lower()
            starts = s.startswith("item class:") or (
                s.startswith("rarity:") and not (idx > 0 and lines[idx - 1].strip().lower().startswith("item class:")))
            if starts and any(x.strip() and x.strip() != "--------" for x in cur):
                out.append("\n".join(cur))
                cur = []
            cur.append(l)
        if any(x.strip() for x in cur):
            out.append("\n".join(cur))
    return [o for o in out if re.search(r"rarity:", o, re.I)]


def load_candidates(paths: List[str]) -> List[Item]:
    items: List[Item] = []
    for p in paths:
        if p == "-":
            data = sys.stdin.read()
        elif os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                data = f.read()
        else:
            data = p  # literal item text
        s = data.lstrip()
        if s.startswith("{") or s.startswith("["):
            try:
                obj = json.loads(s)
            except ValueError:
                obj = None
            if obj is not None:
                if isinstance(obj, list) and obj and isinstance(obj[0], str):
                    for t in obj:
                        items.append(parse_item_text(t, source=os.path.basename(p)))
                else:
                    items.extend(parse_trade_json(obj))
                continue
        for chunk in split_item_texts(data):
            items.append(parse_item_text(chunk, source=os.path.basename(p) if os.path.exists(p) else "text"))
    return items


# =============================================================================
# PoB loading (code / file / XML / URL)
# =============================================================================
_CODE_RX = re.compile(r"e[NJ][A-Za-z0-9_\-+/]{40,}={0,2}")


def decode_pob_code(code: str) -> str:
    code = code.strip().replace("+", "-").replace("/", "_")
    code += "=" * (-len(code) % 4)
    return zlib.decompress(base64.urlsafe_b64decode(code)).decode("utf-8")


def encode_pob_xml(xml: str) -> str:
    return base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8"), 9)).decode()


def _http_get(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "poe2-item-scorer/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _xml_or_code_from_text(s: str) -> Optional[str]:
    if "<PathOfBuilding" in s:
        start = s.index("<PathOfBuilding")
        end = s.rfind("</PathOfBuilding")
        return s[start: (s.index(">", end) + 1) if end >= 0 else len(s)]
    for m in sorted(_CODE_RX.findall(s), key=len, reverse=True):
        try:
            xml = decode_pob_code(m)
            if "<PathOfBuilding" in xml:
                return xml
        except Exception:
            continue
    return None


def fetch_pob_from_url(url: str) -> str:
    """Try to pull a PoB export from a build-site URL.  Raises ValueError with advice on failure."""
    candidates = []
    m = re.search(r"pobb\.in/(?:u/[^/]+/)?([A-Za-z0-9_\-]+)", url)
    if m:
        candidates.append(f"https://pobb.in/{m.group(1)}/raw")
    m = re.search(r"poe\.ninja/poe2/pob/([A-Za-z0-9_\-]+)", url)
    if m:
        candidates += [f"https://poe.ninja/poe2/pob/raw/{m.group(1)}", f"https://poe.ninja/pob/raw/{m.group(1)}"]
    candidates.append(url)
    errors = []
    for u in candidates:
        try:
            body = _http_get(u)
        except (urllib.error.URLError, OSError, ValueError) as e:
            errors.append(f"{u}: {e}")
            continue
        xml = _xml_or_code_from_text(body)
        if xml:
            return xml
        # look for a linked pobb.in / poe.ninja pob link inside the page and follow once
        link = re.search(r"https?://(?:pobb\.in|poe\.ninja/poe2/pob)/[A-Za-z0-9_\-]+", body)
        if link and link.group(0) != url and link.group(0) not in candidates:
            try:
                return fetch_pob_from_url(link.group(0))
            except ValueError as e:
                errors.append(str(e))
        errors.append(f"{u}: no PoB code found in page")
    raise ValueError("Could not fetch a PoB code from the URL (site blocked/JS-rendered?). "
                     "Open the page, use its 'Copy PoB code' / export button and paste the code instead.\n  "
                     + "\n  ".join(errors))


def load_pob_xml(src: str) -> str:
    """Accept a raw PoB code, a file containing code/XML (with surrounding text), or a URL."""
    if re.match(r"^https?://", src.strip()):
        return fetch_pob_from_url(src.strip())
    if os.path.exists(src):
        with open(src, encoding="utf-8", errors="replace") as f:
            data = f.read()
    else:
        data = src
    xml = _xml_or_code_from_text(data)
    if not xml:
        raise ValueError(f"No PoB code or XML found in {src[:60]!r}")
    return xml


# =============================================================================
# Build profile
# =============================================================================
class Profile:
    def __init__(self, xml: str, name: str = "build"):
        self.name = name
        self.xml = xml
        b = re.search(r"<Build ([^>]*)>", xml)
        battrs = dict(re.findall(r'(\w+)="([^"]*)"', b.group(1))) if b else {}
        self.cls = battrs.get("className", "?")
        self.ascendancy = battrs.get("ascendClassName", "?")
        self.level = int(float(battrs.get("level", "0") or 0))
        self.stats: Dict[str, float] = {}
        for k, v in re.findall(r'<PlayerStat stat="([^"]+)" value="([^"]+)"', xml):
            try:
                self.stats[k] = float(v)
            except ValueError:
                pass
        # items + active item set
        items_raw = {m.group(1): m.group(2) for m in re.finditer(r'<Item id="(\d+)"[^>]*>(.*?)</Item>', xml, re.S)}
        am = re.search(r'<Items [^>]*activeItemSet="(\d+)"', xml)
        active = am.group(1) if am else "1"
        wm = re.search(r'<Items [^>]*weaponSet="(\d+)"', xml)
        self.active_weapon_set = int(wm.group(1)) if wm else 1     # the set PoB had switched to
        sm = re.search(rf'<ItemSet [^>]*id="{active}"[^>]*>(.*?)</ItemSet>', xml, re.S)
        slot_xml = sm.group(1) if sm else xml
        self.slots: Dict[str, Item] = {}
        for m in re.finditer(r"<Slot ([^>]*)/?>", slot_xml):
            a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
            iid, sname = a.get("itemId", "0"), html.unescape(a.get("name", ""))
            if iid != "0" and iid in items_raw:
                it = parse_item_text(items_raw[iid], source="pob")
                it.raw = items_raw[iid]
                if sname in SLOT_TO_CATEGORY and not it.category:
                    it.category = SLOT_TO_CATEGORY[sname]
                self.slots[sname] = it
        # skills (index = PoB's socket group number, counting disabled groups like PoB does)
        self.skill_groups: List[Dict[str, Any]] = []
        bm = re.search(r'<Build [^>]*mainSocketGroup="(\d+)"', xml)
        self.main_group = int(bm.group(1)) if bm else 1
        self.main_group_sets: Optional[Dict[int, bool]] = None
        sk = re.search(r'<Skills [^>]*activeSkillSet="(\d+)"', xml)
        sset = re.search(rf'<SkillSet [^>]*id="{sk.group(1)}"[^>]*>(.*?)</SkillSet>', xml, re.S) if sk else None
        for idx, m in enumerate(re.finditer(r"<Skill ([^>]*)>(.*?)</Skill>", sset.group(1) if sset else xml, re.S), 1):
            a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
            sets = {n: a.get(f"set{n}", "true") != "false" for n in (1, 2, 3)}
            if idx == self.main_group:
                self.main_group_sets = sets
            if a.get("enabled", "true") != "true":
                continue
            gems = []
            for g in re.finditer(r"<Gem ([^>]*)/?>", m.group(2)):
                ga = dict(re.findall(r'(\w+)="([^"]*)"', g.group(1)))
                if ga.get("enabled", "true") == "true" and ga.get("nameSpec"):
                    gems.append((html.unescape(ga["nameSpec"]), int(float(ga.get("level", "1") or 1))))
            if gems:
                self.skill_groups.append({"slot": html.unescape(a.get("slot", "")), "gems": gems, "sets": sets,
                                          "index": idx, "main": idx == self.main_group})
        self.gem_names = {g for grp in self.skill_groups for g, _ in grp["gems"]}
        # weapon-set passives (<WeaponSet1/2 nodes="..."/> inside the active <Spec>)
        self.set_nodes: Dict[int, List[int]] = {}
        tm = re.search(r'<Tree [^>]*activeSpec="(\d+)"', xml)
        specs = re.findall(r"<Spec [^>]*>.*?</Spec>", xml, re.S)
        spec = specs[int(tm.group(1)) - 1] if tm and 0 < int(tm.group(1)) <= len(specs) else (specs[0] if specs else "")
        for n, ids in re.findall(r'<WeaponSet(\d) nodes="([^"]*)"', spec):
            self.set_nodes[int(n)] = [int(x) for x in ids.split(",") if x.strip().isdigit()]

    # convenience
    def s(self, k: str, default: float = 0.0) -> float:
        return self.stats.get(k, default)

    def res_cap(self, ele: str) -> float:
        key = {"fire": "Fire", "cold": "Cold", "light": "Lightning", "chaos": "Chaos"}[ele]
        for mk in (f"{key}ResistTotal", f"Max{key}Resist", f"{key}ResistMax"):
            if mk in self.stats:
                return self.stats[mk]
        if ele == "chaos":
            return CONFIG["chaos_cap"]
        if self.s(f"{key}ResistOverCap") > 0:
            return self.s(f"{key}Resist")
        return CONFIG["res_cap"]

    def res_uncapped(self, ele: str) -> float:
        key = {"fire": "Fire", "cold": "Cold", "light": "Lightning", "chaos": "Chaos"}[ele]
        return self.s(f"{key}Resist") + self.s(f"{key}ResistOverCap")

    @property
    def life_inc(self) -> float:
        return self.s("Spec:LifeInc")

    @property
    def armour_inc(self) -> float:
        return max(self.s("Spec:ArmourInc"), self.s("Spec:EvasionInc"))

    @property
    def defence_total(self) -> float:
        return self.s("Armour") + self.s("Evasion") * CONFIG["evasion_counts_as_armour"]

    @property
    def spirit_reserved(self) -> float:
        return self.s("Spirit") - self.s("SpiritUnreserved")

    @property
    def spirit_available(self) -> float:
        """Spirit you really have: PoB's number plus quest Spirit PoB missed (counted once)."""
        extra = 0.0 if getattr(self, "spirit_bonus", None) is not None else CONFIG["spirit_not_in_pob"]
        return self.s("Spirit") + extra

    def main_skills(self) -> List[str]:
        """Active damage skills (groups with supports, excluding utility)."""
        utility = {"Virtuous Barrier", "Emergency Reload", "Berserk", "Eternal Rage", "Overwhelming Presence",
                   "Elemental Weakness", "Tornado", "Intimidate", "Crossbow Shot", "Mobility", "Arctic Armour",
                   "Blasphemy", "Temporal Chains", "Withering Presence", "Raging Cry", "Werewolf Pack", ""}
        found = []
        for grp in self.skill_groups:
            first, lvl = grp["gems"][0]
            if first in utility or len(grp["gems"]) < 2:
                continue
            if re.search(r"Grenade|Shot|Bolt|Rounds|Barrage|Volley|Pin|Blast", first):
                found.append((len(grp["gems"]), lvl, first))
        found.sort(key=lambda x: (-x[0], -x[1]))
        return list(dict.fromkeys(f[2] for f in found))

    def key_supports(self) -> List[str]:
        mains = set(self.main_skills())
        return sorted({g for grp in self.skill_groups if grp["gems"][0][0] in mains for g, _ in grp["gems"][1:]})

    def uniques(self) -> List[str]:
        return sorted({it.name for sn, it in self.slots.items() if it.rarity == "Unique" and sn in GEAR_SLOTS})

    # ---- weapon sets -------------------------------------------------------------------------
    @property
    def computed_weapon_set(self) -> int:
        """The weapon set PoB computed the exported stats with: the active set if the main skill may be
        used there, else the first set it is allowed in (PoB SkillsTab:GetSocketGroupWeaponSet)."""
        sets = self.main_group_sets
        if not sets or sets.get(self.active_weapon_set, True):
            return self.active_weapon_set
        return next((n for n in (1, 2, 3) if sets.get(n)), self.active_weapon_set)

    def set_groups(self, weapon_set: int) -> List[Dict[str, Any]]:
        """Enabled skill groups usable with that weapon set (PoB's per-group set1/set2/set3 flags)."""
        out = []
        for g in self.skill_groups:
            if not g.get("sets", {}).get(weapon_set, True):
                continue
            ws = slot_weapon_set(g.get("slot") or "")
            if ws and ws != weapon_set:           # a weapon's own default attack belongs to that weapon's set
                continue
            out.append(g)
        return out

    def set_skills(self, weapon_set: int) -> List[str]:
        """Active skill names usable with that weapon set (first gem of each group, in PoB order)."""
        return list(dict.fromkeys(g["gems"][0][0] for g in self.set_groups(weapon_set)))

    def weapon_sets(self) -> List[int]:
        """Weapon sets that hold a weapon (1 always counts)."""
        out = [1]
        for n in (2, 3):
            if any(self.slots.get(weapon_set_slot(b, n)) for b in ("Weapon 1", "Weapon 2")):
                out.append(n)
        return out

    def flags(self, weapon_set: Optional[int] = None) -> Dict[str, bool]:
        """Mechanics the build uses. weapon_set=N looks only at skills usable with that set and its weapon."""
        groups = self.skill_groups if weapon_set is None else self.set_groups(weapon_set)
        names = " ".join(g for grp in groups for g, _ in grp["gems"]) if weapon_set is not None else " ".join(self.gem_names)
        w1 = self.slots.get(weapon_set_slot("Weapon 1", weapon_set or 1))
        return {
            "fire": bool(re.search(r"Incendiary|Oil Grenade|Fire|Searing|Ignite|Flame|Wildfire|Explosive Grenade", names)),
            "ignite": bool(re.search(r"Ignite|Incendiary|Searing|Oil Grenade|Wildfire|Swift Affliction", names)),
            "grenade": "Grenade" in names,
            "projectile": bool(re.search(r"Shot|Grenade|Projectile|Bolt|Rounds", names)),
            "crossbow": bool(w1 and w1.category == "Crossbow"),
            "cannon": weapon_kind(w1) == "Cannon",
            # Oil Grenade's oil ground converts 100% of physical damage to fire (PoB act_str.lua statSet 2)
            "phys_to_fire": "Oil Grenade" in names,
            "crit": self.s("CritChance") >= 20,
        }

    def archetype(self) -> str:
        f = self.flags()
        skills = self.main_skills()
        dmg = []
        if f["fire"]:
            dmg.append("fire")
        if f["ignite"]:
            dmg.append("ignite")
        if not dmg:
            dmg.append("hit")
        w = []
        for sname in ("Weapon 1", "Weapon 1 Swap"):
            it = self.slots.get(sname)
            if it:
                w.append(f"{it.name if it.rarity == 'Unique' else it.base} [{it.category or '?'}]")
        main = " + ".join(skills[:2]) + (f" (+{', '.join(skills[2:])})" if len(skills) > 2 else "")
        return (f"{self.cls} / {self.ascendancy} L{self.level} — {main or 'unknown skills'}; "
                f"{' '.join(dmg)}; weapons: {' / swap: '.join(w) if w else 'none'}")

    def signature(self) -> set:
        sig = {f"asc:{self.ascendancy}"}
        sig |= {f"skill:{s}" for s in self.main_skills()}
        sig |= {f"flag:{k}" for k, v in self.flags().items() if v}
        sig |= {f"weapon:{it.category}" for sn, it in self.slots.items() if sn in WEAPON_SLOTS and it.category}
        return sig


def weapon_set_slot(slot: str, weapon_set: int) -> str:
    """'Weapon 1', 2 -> 'Weapon 1 Swap' (PoB's slot names for weapon sets 1/2/3)."""
    base = re.sub(r" (Swap|Set 3)$", "", slot)
    return {1: base, 2: base + " Swap", 3: base + " Set 3"}.get(weapon_set, base)


def slot_weapon_set(slot: str) -> Optional[int]:
    """1/2/3 for a weapon slot of that set, None for other slots."""
    if not slot or not slot.startswith("Weapon "):
        return None
    return 2 if slot.endswith(" Swap") else 3 if slot.endswith(" Set 3") else 1


_POB_BASES: Optional[Dict[str, Any]] = None


def pob_bases() -> Dict[str, Any]:
    """{base name: [type, [level, str, dex, int], weapon or None, tags]} from pob_bases.json (PoB item data)."""
    global _POB_BASES
    if _POB_BASES is None:
        try:
            with open(os.path.join(HERE, "pob_bases.json"), encoding="utf-8") as f:
                _POB_BASES = json.load(f)["bases"]
        except (OSError, ValueError, KeyError):
            _POB_BASES = {}
    return _POB_BASES


def weapon_kind(it: Optional[Item]) -> Optional[str]:
    """'Cannon' for cannons (Trarthan Cannon, Redemption; PoB base tag 'cannon'), else the item category."""
    if it is None:
        return None
    b = pob_bases().get(it.base or "")
    if (b and "cannon" in (b[3] or [])) or re.search(r"\bCannon$", it.base or ""):
        return "Cannon"
    return it.category


def apply_spirit_bonus(p: Profile, bonus: Optional[float] = None) -> Profile:
    """Return a copy of `p` with quest Spirit that the PoB export misses added to Spirit and
    SpiritUnreserved (reserved Spirit is unchanged). bonus=None uses CONFIG["spirit_not_in_pob"].
    Blockers, slot needs and the spirit hard-fail in evaluate() then all see the adjusted value.
    Applying twice does not add twice: the bonus is set, not accumulated."""
    import copy as _copy
    bonus = float(CONFIG["spirit_not_in_pob"] if bonus is None else bonus)
    q = _copy.copy(p)
    q.stats = dict(p.stats)
    prev = getattr(p, "spirit_bonus", None) or 0.0
    if "Spirit" in q.stats or bonus:
        q.stats["Spirit"] = q.s("Spirit") - prev + bonus
    if "SpiritUnreserved" in q.stats:
        q.stats["SpiritUnreserved"] = q.s("SpiritUnreserved") - prev + bonus
    q.spirit_bonus = bonus
    return q


def _jacc(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if (a | b) else 1.0


SIM_WEIGHTS = {"ascendancy": 0.25, "main_skills": 0.35, "supports": 0.15, "weapons": 0.15, "uniques": 0.10}


def similarity_parts(a: Profile, b: Profile) -> Dict[str, float]:
    wa = {it.category for sn, it in a.slots.items() if sn in WEAPON_SLOTS and it.category}
    wb = {it.category for sn, it in b.slots.items() if sn in WEAPON_SLOTS and it.category}
    return {
        "ascendancy": 1.0 if a.ascendancy == b.ascendancy else (0.3 if a.cls == b.cls else 0.0),
        "main_skills": _jacc(set(a.main_skills()), set(b.main_skills())),
        "supports": _jacc(set(a.key_supports()), set(b.key_supports())),
        "weapons": _jacc(wa, wb),
        "uniques": _jacc(set(a.uniques()), set(b.uniques())),
    }


def similarity(a: Profile, b: Profile) -> float:
    parts = similarity_parts(a, b)
    return sum(SIM_WEIGHTS[k] * v for k, v in parts.items())


# =============================================================================
# Weights derived from the build
# =============================================================================
RELEVANCE = {
    "fire_dmg": ["fire"], "fire_levels": ["fire"], "gain_as_fire": ["fire"], "added_fire": ["fire"],
    "added_fire_attacks": ["fire"], "ignite_mag": ["ignite"], "ignite_chance": ["ignite"],
    "ailment_duration": ["ignite"], "proj_levels": ["projectile"], "proj_dmg": ["projectile"],
    "crossbow_dmg": ["crossbow"], "grenade_dmg": ["grenade"], "extra_bolt": ["crossbow"],
    "reload_speed": ["crossbow"], "crit_chance": ["crit"], "crit_dmg": ["crit"],
    "grenade_proj": ["grenade"], "grenade_twice": ["grenade"], "grenade_cdr": ["grenade"],
    "grenade_duration": ["grenade"], "grenade_cd_uses": ["grenade"], "grenade_levels": ["grenade"],
    "phys_as_fire": ["fire"], "phys_to_fire": ["fire"],
}


def derive_weights(p: Profile, weapon_set: Optional[int] = None) -> Tuple[Dict[str, float], List[str]]:
    """Weights for this build. weapon_set=N: damage relevance from the skills that use weapon set N only
    (grenades on a Redemption set, Incendiary Shot on a crossbow set), for scoring that set's weapon."""
    w = dict(CONFIG["weights"])
    notes = []
    f = p.flags(weapon_set)
    on = [k for k, v in f.items() if v]
    if weapon_set is not None:
        notes.append(f"weapon set {weapon_set} skills: {', '.join(p.set_skills(weapon_set)) or 'none'}")
    notes.append(f"mechanics detected: {', '.join(on) or 'none'}")
    if weapon_set is not None and f.get("phys_to_fire") and f.get("fire"):
        m = CONFIG["phys_to_fire_bonus"]
        for k in ("phys_pct", "added_phys", "added_phys_attacks"):
            w[k] *= m
        notes.append(f"physical weapon damage x{m:g} (Oil Grenade converts physical to fire, so it ignites)")
    for key, needs in RELEVANCE.items():
        if not any(f.get(n) for n in needs):
            w[key] *= CONFIG["irrelevant_factor"]
            notes.append(f"{key} x{CONFIG['irrelevant_factor']} (build doesn't use {'/'.join(needs)})")
    for name, rule in CONFIG["pain_points"].items():
        val = p.s(rule["stat"], None)
        if val is not None and val < rule["below"]:
            for k, m in rule["mult"].items():
                w[k] *= m
            notes.append(f"pain point {name}: {rule['stat']}={val:g} < {rule['below']} -> "
                         + ", ".join(f"{k} x{m}" for k, m in rule["mult"].items()))
    return w, notes


# =============================================================================
# Weapon sets: which skills, passives and weapons count for a set
# =============================================================================
_TREE: Optional[Dict[str, Any]] = None
_TREE_GRAPH: Optional[Dict[str, Any]] = None


def _load_tree() -> None:
    global _TREE, _TREE_GRAPH
    try:
        with open(os.path.join(HERE, "tree_nodes.json"), encoding="utf-8") as f:
            d = json.load(f)
        _TREE, _TREE_GRAPH = d["nodes"], d.get("graph") or {}
    except (OSError, ValueError, KeyError):
        _TREE, _TREE_GRAPH = {}, {}


def tree_nodes() -> Dict[str, Any]:
    """{node id (str): [name, kind, ascendancy, [stat lines]]} from tree_nodes.json (PoB 1_0 tree)."""
    if _TREE is None:
        _load_tree()
    return _TREE


def tree_graph() -> Dict[str, Any]:
    """The tree's connections from tree_nodes.json: {"adj": {id: [linked ids]}, "class_starts": {class: id},
    "asc_starts": {ascendancy: id}, "flags": {id: "fwMmtj"}, "unlock": {id: [ids]}} (ids as str keys)."""
    if _TREE_GRAPH is None:
        _load_tree()
    return _TREE_GRAPH


def set_passive_stats(p: Profile, weapon_set: int) -> Tuple[Dict[str, float], List[str]]:
    """Summed scorer stats of the passives allocated only for that weapon set (+ their stat lines)."""
    nodes = tree_nodes()
    lines: List[str] = []
    for nid in p.set_nodes.get(weapon_set, []):
        n = nodes.get(str(nid))
        if n:
            lines.extend(n[3])
    return parse_mod_lines(lines)[0], lines


SET_VIEW_KEYS = ("fire_res", "cold_res", "light_res", "chaos_res", "str", "dex", "int", "spirit", "life", "mana")
_SET_VIEW_STAT = {"fire_res": "FireResist", "cold_res": "ColdResist", "light_res": "LightningResist",
                  "chaos_res": "ChaosResist", "str": "Str", "dex": "Dex", "int": "Int", "spirit": "Spirit",
                  "mana": "Mana"}


def set_view(p: Profile, weapon_set: int) -> Profile:
    """The profile as it is while `weapon_set` is active. PoB exports totals for one set only (the one the
    main skill uses); for another set this swaps that set's weapons and set-only passives for the other's
    (resistances, attributes, Spirit, life, mana; approximate). Same object when nothing changes."""
    base = p.computed_weapon_set
    if weapon_set == base or getattr(p, "view_weapon_set", None) == weapon_set:
        return p
    import copy as _copy
    q = _copy.copy(p)
    q.stats = dict(p.stats)
    q.view_weapon_set = weapon_set
    delta: Dict[str, float] = {}

    def add(stats: Dict[str, float], sign: float):
        for k in SET_VIEW_KEYS:
            if stats.get(k):
                delta[k] = delta.get(k, 0.0) + sign * stats[k]
    for b in ("Weapon 1", "Weapon 2"):
        old, new = p.slots.get(weapon_set_slot(b, base)), p.slots.get(weapon_set_slot(b, weapon_set))
        if old:
            add(old.stats, -1)
        if new:
            add(new.stats, +1)
    add(set_passive_stats(p, base)[0], -1)
    add(set_passive_stats(p, weapon_set)[0], +1)
    for k, dv in delta.items():
        if k == "life":
            q.stats["Life"] = q.s("Life") + dv * (1 + p.life_inc / 100)
        elif k.endswith("_res"):
            key = _SET_VIEW_STAT[k]
            u = p.s(key) + p.s(key + "OverCap") + dv
            cap = p.res_cap(k[:-4])
            q.stats[key], q.stats[key + "OverCap"] = min(u, cap), max(0.0, u - cap)
        else:
            q.stats[_SET_VIEW_STAT[k]] = q.s(_SET_VIEW_STAT[k]) + dv
            if k == "spirit" and "SpiritUnreserved" in q.stats:
                q.stats["SpiritUnreserved"] = q.s("SpiritUnreserved") + dv
    return q


def weights_for_slot(p: Profile, slot: str, weights: Optional[Dict[str, float]] = None
                     ) -> Tuple[Dict[str, float], List[str]]:
    """Weapon slots get damage weights from the skills that use that weapon set; other slots keep `weights`."""
    ws = slot_weapon_set(slot)
    if ws is None:
        return (weights if weights is not None else derive_weights(p)[0]), []
    w, notes = derive_weights(p, ws)
    return w, notes


def resolve_weapon_slot(p: Profile, item: Item, slot: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Pick the weapon set a weapon candidate belongs to: the set whose weapon is the same kind (a cannon
    next to your Redemption, a crossbow next to your crossbow). Returns (slot, note). A slot other than
    'Weapon 1' (or None) is kept as given."""
    if slot not in (None, "Weapon 1") or not item.category or item.category not in CATEGORY_TO_SLOTS \
            or CATEGORY_TO_SLOTS[item.category] != ["Weapon 1"]:
        return slot, None
    kind = weapon_kind(item)
    k1, k2 = weapon_kind(p.slots.get("Weapon 1")), weapon_kind(p.slots.get("Weapon 1 Swap"))
    if k2 and kind == k2 and kind != k1:
        sw = p.slots["Weapon 1 Swap"]
        return "Weapon 1 Swap", (f"compared with weapon set 2 ({sw.label}): it's a {kind.lower()} like that one, "
                                 f"used by {', '.join(p.set_skills(2)[:4]) or 'no skills'}")
    return slot or "Weapon 1", None


# =============================================================================
# Benchmark from reference builds
# =============================================================================
BENCH_STATS = ["Life", "Armour", "ChaosResist", "Str", "Dex", "Int", "Spirit", "PhysicalMaximumHitTaken",
               "TotalEHP", "EnergyShield"]


def slot_summary_stats(it: Item, slot: str) -> Dict[str, float]:
    s = it.stats
    d = {
        "life": s.get("life", 0),
        "ele_res": s.get("fire_res", 0) + s.get("cold_res", 0) + s.get("light_res", 0),
        "chaos_res": s.get("chaos_res", 0),
        "attributes": s.get("str", 0) + s.get("dex", 0) + s.get("int", 0),
        "spirit": s.get("spirit", 0),
        "proj_levels": s.get("proj_levels", 0),
        "stun_flat": s.get("stun_flat", 0),
        "move_speed": s.get("move_speed", 0),
        "added_fire": s.get("added_fire", 0) + s.get("added_fire_attacks", 0),
        "phys_pct": s.get("phys_pct", 0) if slot in WEAPON_SLOTS else 0,
        "ignite_mag": s.get("ignite_mag", 0),
    }
    if slot in ARMOUR_SLOTS:
        d["defence"] = it.props.get("armour", 0) + it.props.get("evasion", 0) * CONFIG["evasion_counts_as_armour"]
    return {k: v for k, v in d.items() if v}


class Benchmark:
    def __init__(self, me: Profile, refs: List[Profile]):
        self.me = me
        minsim = CONFIG["benchmark"]["min_similarity"]
        self.all_refs = [(r, similarity(me, r)) for r in refs]
        self.refs = [r for r, sim in self.all_refs if sim >= minsim]
        self.stat_values: Dict[str, List[float]] = {k: [r.s(k) for r in self.refs if k in r.stats] for k in BENCH_STATS}
        # per slot-category pools
        self.slot_pool: Dict[str, List[Dict[str, float]]] = {}
        self.uniques: Dict[str, List[str]] = {}
        for r in self.refs:
            for sname, it in r.slots.items():
                cat = SLOT_TO_CATEGORY.get(sname)
                if not cat or sname == "Weapon 1 Swap":
                    continue
                key = "Ring" if cat == "Ring" else sname
                if it.rarity == "Unique":
                    self.uniques.setdefault(key, []).append(f"{it.name} ({r.name})")
                    continue
                self.slot_pool.setdefault(key, []).append(slot_summary_stats(it, sname))

    def median(self, stat: str) -> Optional[float]:
        v = self.stat_values.get(stat) or []
        return statistics.median(v) if v else None

    def rng(self, stat: str) -> Optional[Tuple[float, float]]:
        v = self.stat_values.get(stat) or []
        return (min(v), max(v)) if v else None

    def slot_profile(self, slot: str) -> Dict[str, Tuple[float, float]]:
        """stat -> (median value, frequency) for rares in that slot across refs (freq >= 50%)."""
        key = "Ring" if slot.startswith("Ring") else slot
        pool = self.slot_pool.get(key, [])
        if not pool:
            return {}
        keys = {k for d in pool for k in d}
        out = {}
        for k in keys:
            vals = [d[k] for d in pool if k in d]
            freq = len(vals) / len(pool)
            if freq >= 0.5:
                out[k] = (statistics.median(vals), freq)
        return out

    def coverage(self, it: Optional[Item], slot: str) -> Optional[float]:
        prof = self.slot_profile(slot)
        if not prof:
            return None
        if it is None:
            return 0.0
        s = slot_summary_stats(it, slot)
        return sum(min(1.0, max(0.0, s.get(k, 0) / med)) for k, (med, _) in prof.items() if med > 0) / len(prof)


def load_ref_profiles(extra: List[str], use_store: bool = True) -> List[Profile]:
    refs: List[Profile] = []
    seen = set()
    if use_store and os.path.isdir(REFS_DIR):
        for fn in sorted(os.listdir(REFS_DIR)):
            if fn.endswith(".xml"):
                with open(os.path.join(REFS_DIR, fn), encoding="utf-8") as f:
                    xml = f.read()
                h = hashlib.sha1(xml.encode()).hexdigest()
                if h not in seen:
                    seen.add(h)
                    refs.append(Profile(xml, name=fn[:-4]))
    for src in extra:
        try:
            xml = load_pob_xml(src)
        except ValueError as e:
            print(f"[ref] {e}", file=sys.stderr)
            continue
        h = hashlib.sha1(xml.encode()).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        name = save_ref(xml, None)
        refs.append(Profile(xml, name=name))
    return refs


def save_ref(xml: str, name: Optional[str]) -> str:
    os.makedirs(REFS_DIR, exist_ok=True)
    if not name:
        p = Profile(xml)
        h = hashlib.sha1(xml.encode()).hexdigest()[:6]
        name = re.sub(r"[^A-Za-z0-9]+", "-", f"{p.ascendancy}-L{p.level}-{h}").strip("-").lower()
    path = os.path.join(REFS_DIR, name + ".xml")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(xml)
    return name


# =============================================================================
# Swap evaluation
# =============================================================================
def effective(it: Optional[Item], slot: str, p: Profile) -> Dict[str, float]:
    e: Dict[str, float] = {}
    if it is None:
        return e
    s = it.stats
    inc = p.life_inc
    life_base = p.s("Life") / (1 + inc / 100) if p.s("Life") else 0
    e["life_raw"] = s.get("life", 0)
    e["life_eff"] = s.get("life", 0) * (1 + inc / 100) + s.get("life_pct", 0) / 100 * life_base
    conv = CONFIG["evasion_counts_as_armour"]
    ainc = p.armour_inc
    if slot in ARMOUR_SLOTS and (it.props.get("armour") or it.props.get("evasion")):
        local = it.props.get("armour", 0) + it.props.get("evasion", 0) * conv
        e["defence_local"] = local
        dflat = local * (1 + ainc / 100)
        dpct = 0.0
    else:
        flat = s.get("armour_flat", 0) + s.get("evasion_flat", 0) * conv
        dflat = flat * (1 + ainc / 100)
        dpct = 0.0 if slot in ARMOUR_SLOTS else s.get("armour_inc", 0)
    dpct += s.get("global_def_inc", 0)
    base_def = p.defence_total / (1 + ainc / 100) if p.defence_total else 0
    e["defence_eff"] = dflat + dpct / 100 * base_def
    e["es"] = it.props.get("es", 0) if slot in ARMOUR_SLOTS else s.get("es_flat", 0)
    for k in ("fire_res", "cold_res", "light_res", "chaos_res", "str", "dex", "int", "spirit"):
        e[k] = s.get(k, 0)
    e["stun_eff"] = s.get("stun_flat", 0) + s.get("stun_pct", 0) / 100 * p.s("Life")
    for k in OFFENCE_KEYS + MISC_KEYS:
        e[k] = s.get(k, 0)
    return e


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


class Contribution:
    def __init__(self, key: str, pts: float, text: str, short: str = ""):
        self.key, self.pts, self.text, self.short = key, pts, text, short
        self.score = 0.0


class Result:
    def __init__(self, item: Item, slot: str, old: Optional[Item]):
        self.item, self.slot, self.old = item, slot, old
        self.contribs: List[Contribution] = []
        self.fails: List[str] = []
        self.fixes: List[str] = []
        self.notes: List[str] = []
        self.points = 0.0
        self.score = 5.0
        self.raw_score = 5.0
        self.paper_score = 5.0
        self.short: List[str] = []
        self.price_ex: Optional[float] = None


RUNE_FOR = {"fire": "Greater Desert Rune (fire res)", "cold": "Greater Glacial Rune (cold res)",
            "light": "Greater Storm Rune (lightning res)"}
ELE_NAME = {"fire": "fire", "cold": "cold", "light": "lightning", "chaos": "chaos"}


def evaluate(p: Profile, item: Item, slot: str, weights: Dict[str, float],
             bench: Optional[Benchmark]) -> Result:
    old = p.slots.get(slot)
    r = Result(item, slot, old)
    eo, en = effective(old, slot, p), effective(item, slot, p)
    d = {k: en.get(k, 0) - eo.get(k, 0) for k in set(eo) | set(en)}
    add = r.contribs.append

    # --- life ---
    if abs(d["life_eff"]) > 0.5:
        newlife = p.s("Life") + d["life_eff"]
        txt = (f"Life {d['life_raw']:+.0f} on item (≈{d['life_eff']:+.0f} effective with {p.life_inc:.0f}% inc) "
               f"→ {p.s('Life'):,.0f} → {newlife:,.0f}")
        add(Contribution("life", weights["life_eff"] * d["life_eff"], txt))
        r.contribs[-1].short = f"{d['life_raw']:+.0f} life"
    # --- defence ---
    if abs(d["defence_eff"]) > 1:
        txt = (f"Armour/evasion ≈{d['defence_eff']:+.0f} effective → {p.defence_total:,.0f} → "
               f"{p.defence_total + d['defence_eff']:,.0f}")
        add(Contribution("defence", weights["defence_eff"] * d["defence_eff"], txt))
        r.contribs[-1].short = f"{d['defence_eff']:+.0f} armour"
    if abs(d["es"]) > 0.5:
        add(Contribution("es", weights["es"] * d["es"], f"Energy shield {d['es']:+.0f}"))
    # --- elemental resistances ---
    capped_ok = True
    buf = CONFIG["overcap_buffer"]
    for ele in ("fire", "cold", "light"):
        dv = d[f"{ele}_res"]
        if abs(dv) < 0.5:
            continue
        cap = p.res_cap(ele)
        old_u = p.res_uncapped(ele)
        new_u = old_u + dv
        pts = (weights["ele_res_to_cap"] * (min(new_u, cap) - min(old_u, cap)) +
               weights["ele_res_overcap"] * (_clamp(new_u, cap, cap + buf) - _clamp(old_u, cap, cap + buf)))
        state = f"{min(new_u, cap):.0f}%" + (f" (+{new_u - cap:.0f} over)" if new_u > cap else "")
        txt = f"{ELE_NAME[ele].title()} res {dv:+.0f} → uncapped {old_u:.0f}% → {new_u:.0f}%, i.e. {state}"
        if new_u < cap and new_u < old_u:
            capped_ok = False
            short = cap - new_u
            txt += f" — under the {cap:.0f}% cap ✗ HARD FAIL"
            r.fails.append(f"{ELE_NAME[ele]} res would be {new_u:.0f}% (< {cap:.0f}% cap by {short:.0f})")
            fix = f"need +{short:.0f}% more {ELE_NAME[ele]} res elsewhere"
            fix += f" (e.g. a {RUNE_FOR[ele]} in a gear socket" if slot in ARMOUR_SLOTS | WEAPON_SLOTS or True else ""
            fix += f", or pick a {slot.split(' ')[0].lower()} with {(item.stats.get(ele + '_res', 0) + short):.0f}+ {ELE_NAME[ele]} res)"
            r.fixes.append(fix)
        add(Contribution(f"{ele}_res", pts, txt))
        if new_u >= cap and dv < 0:
            r.contribs[-1].short = f"{dv:+.0f} {ELE_NAME[ele]} overcap"
        elif dv > 0 and pts > 0:
            r.contribs[-1].short = f"{dv:+.0f}% {ELE_NAME[ele]} res"

    # --- chaos ---
    dv = d["chaos_res"]
    if abs(dv) >= 0.5:
        cur = p.s("ChaosResist") + p.s("ChaosResistOverCap")
        new = cur + dv
        soft, cap = CONFIG["chaos_soft_target"], p.res_cap("chaos")
        def chaos_val(x):
            return (weights["chaos_res_low"] * min(x, soft) + weights["chaos_res_high"] * _clamp(x - soft, 0, cap - soft))
        pts = chaos_val(new) - chaos_val(cur)
        add(Contribution("chaos_res", pts, f"Chaos res {dv:+.0f} → {cur:.0f}% → {min(new, cap):.0f}%"))
        r.contribs[-1].short = f"{dv:+.0f} chaos res"
    # --- attributes (+ Str life) ---
    red_total = sum(it.stats.get("attr_req_reduction", 0) for it in p.slots.values())
    red_new = red_total + d.get("attr_req_reduction", 0)
    for a, pk in (("str", "Str"), ("dex", "Dex"), ("int", "Int")):
        dv = d[a]
        cur, req = p.s(pk), p.s("Req" + pk)
        # requirement change if attribute-requirement reduction changes
        base_req = req / (1 - red_total / 100) if red_total < 100 else req
        new_req = base_req * (1 - red_new / 100)
        new = cur + dv
        item_req = item.reqs.get(a, 0)
        if item_req and new < item_req:
            r.fails.append(f"can't equip: needs {item_req:.0f} {pk}, you'd have {new:.0f}")
        old_def, new_def = max(0, req - cur), max(0, new_req - new)
        if abs(dv) < 0.5 and abs(new_req - req) < 0.5:
            continue
        pts = (weights["attr_deficit"] * (min(new, new_req) - min(cur, req) if abs(new_req - req) < 0.5 else old_def - new_def)
               + weights["attr_surplus"] * (max(0, new - new_req) - max(0, cur - req)))
        txt = f"{pk} {dv:+.0f} → {cur:.0f} → {new:.0f} (gems/gear need {new_req:.0f}"
        txt += f", was {req:.0f})" if abs(new_req - req) >= 0.5 else ")"
        if a == "str" and abs(dv) >= 0.5:
            life_from_str = dv * CONFIG["str_life_per_point"] * (1 + p.life_inc / 100)
            pts += weights["life_eff"] * life_from_str
            txt += f" incl. ≈{life_from_str:+.0f} life from Str"
        if new_def > old_def + 0.5:
            r.fails.append(f"{pk} shortfall grows {old_def:.0f} → {new_def:.0f} (gems/gear would lose requirements)")
            txt += " ✗ HARD FAIL"
        add(Contribution(a, pts, txt))
        r.contribs[-1].short = f"{dv:+.0f} {pk}"
    # --- spirit ---
    dv = d["spirit"]
    if abs(dv) >= 0.5:
        have = p.spirit_available
        reserved = p.spirit_reserved
        new = have + dv
        txt = f"Spirit {dv:+.0f} → {have:.0f} → {new:.0f} (reserved {reserved:.0f})"
        if dv < 0 and new < reserved:
            r.fails.append(f"spirit would drop to {new:.0f} < {reserved:.0f} reserved (auras/persistent skills turn off)")
            txt += " ✗ HARD FAIL"
        add(Contribution("spirit", weights["spirit"] * dv, txt))
        r.contribs[-1].short = f"{dv:+.0f} spirit"
    # --- stun ---
    if abs(d["stun_eff"]) >= 1:
        add(Contribution("stun", weights["stun_eff"] * d["stun_eff"], f"Stun threshold ≈{d['stun_eff']:+.0f}"))
        r.contribs[-1].short = f"{d['stun_eff']:+.0f} stun thr"
    # --- offence + misc ---
    for k in OFFENCE_KEYS + MISC_KEYS:
        dv = d.get(k, 0)
        if abs(dv) < 0.01:
            continue
        wk = {"life_regen_flat": "life_regen_flat", "life_regen_pct": "life_regen_pct"}.get(k, k)
        if wk not in weights:
            continue
        pts = weights[wk] * dv
        local = " (local weapon mod)" if slot in WEAPON_SLOTS and k in ("attack_speed", "phys_pct", "crit_chance", "accuracy") else ""
        add(Contribution(k, pts, f"{STAT_LABEL.get(k, k)} {dv:+g}{local}"))
        if abs(pts) >= 15:
            r.contribs[-1].short = f"{dv:+g} {STAT_LABEL.get(k, k)}"
    if d.get("attr_req_reduction", 0) < 0:
        r.notes.append(f"loses {-d['attr_req_reduction']:.0f}% reduced Attribute Requirements → gem requirements rise")
    if d.get("move_speed", 0) < 0 and slot == "Boots":
        r.notes.append(f"movement speed drops by {-d['move_speed']:.0f}%")
    # level requirement
    if item.reqs.get("level") and item.reqs["level"] > p.level:
        r.fails.append(f"needs level {item.reqs['level']:.0f} (you are {p.level})")

    # --- benchmark gap closing ---
    if bench and bench.refs and CONFIG["benchmark"]["enabled"]:
        gp = CONFIG["benchmark"]["gap_points"]
        deltas = {"Life": d["life_eff"] + d["str"] * CONFIG["str_life_per_point"] * (1 + p.life_inc / 100),
                  "Armour": d["defence_eff"], "ChaosResist": d["chaos_res"], "Str": d["str"], "Dex": d["dex"],
                  "Int": d["int"], "Spirit": d["spirit"]}
        for stat, dv in deltas.items():
            med = bench.median(stat)
            if med is None or abs(dv) < 0.5:
                continue
            cur = p.s(stat) if stat != "Armour" else p.defence_total
            gap = med - cur
            if gap <= 0:
                continue
            covered = min(dv, gap)
            frac = _clamp(covered / gap, -1.0, 1.0)
            pts = gp.get(stat, 0) * covered / max(gap, CONFIG["benchmark"]["gap_floor"].get(stat, 0))
            if abs(pts) >= 0.05:
                add(Contribution(f"bench_{stat}", pts,
                                 f"Benchmark {stat}: you {cur:,.0f} vs ref median {med:,.0f} — this "
                                 f"{'closes' if frac > 0 else 'widens'} {abs(frac) * 100:.0f}% of the gap"))
        cov_old, cov_new = bench.coverage(old, slot), bench.coverage(item, slot)
        if cov_old is not None and cov_new is not None and abs(cov_new - cov_old) > 0.005:
            pts = CONFIG["benchmark"]["slot_profile_points"] * (cov_new - cov_old)
            prof = bench.slot_profile(slot)
            pk = ", ".join(f"{k} {v[0]:.0f}" for k, v in sorted(prof.items()))
            add(Contribution("bench_slot", pts, f"Ref {slot.split(' ')[0].lower()} profile match "
                             f"{cov_old * 100:.0f}% → {cov_new * 100:.0f}% (ref medians: {pk})"))

    # --- short reasons, biggest effect first ---
    r.short = [c.short for c in sorted(r.contribs, key=lambda c: -abs(c.pts)) if c.short]
    if capped_ok:
        r.short.insert(min(2, len(r.short)), "keeps res capped")
    # --- score ---
    r.points = sum(c.pts for c in r.contribs)
    scale = CONFIG["score_scale"]
    r.raw_score = 5 + 5 * math.tanh(r.points / scale)
    dscore = r.raw_score - 5
    for c in r.contribs:
        c.score = (c.pts / r.points * dscore) if abs(r.points) > 1e-9 else 0.0
    r.score = r.raw_score
    res_pen = sum(c.pts for c in r.contribs if c.key in ("fire_res", "cold_res", "light_res") and c.pts < 0)
    r.paper_score = 5 + 5 * math.tanh((r.points - res_pen) / scale)
    if r.fails:
        r.score = min(r.raw_score, CONFIG["fail_cap"]) - 0.25 * (len(r.fails) - 1)
        r.score = max(0.0, r.score)
    r.price_ex = price_in_ex(item.price)
    return r


def candidate_slots(item: Item, forced: Optional[str]) -> List[str]:
    if forced:
        return [forced]
    return CATEGORY_TO_SLOTS.get(item.category or "", [])


def evaluate_in_slot(p: Profile, item: Item, slot: str, weights: Dict[str, float],
                     bench: Optional[Benchmark]) -> Result:
    """evaluate() with the weapon-set rules: a weapon slot is compared with the item in THAT slot, on the
    character as it is while that set is active, with damage weights from the skills that use the set."""
    ws = slot_weapon_set(slot)
    if ws is None:
        return evaluate(p, item, slot, weights, bench)
    pv = set_view(p, ws)
    w, wnotes = weights_for_slot(pv, slot, weights)
    r = evaluate(pv, item, slot, w, bench if ws == p.computed_weapon_set else None)
    skills = p.set_skills(ws)
    r.notes.append(f"weapon set {ws}: scored for {', '.join(skills[:5]) or 'no skills'}"
                   + ("" if ws == p.computed_weapon_set else " (stats shown are while this set is active)"))
    return r


def best_evaluation(p: Profile, item: Item, forced: Optional[str], weights, bench) -> Optional[Result]:
    forced, route_note = resolve_weapon_slot(p, item, forced)
    slots = candidate_slots(item, forced)
    if not slots:
        return None
    results = [evaluate_in_slot(p, item, s, weights, bench) for s in slots]
    if route_note:
        results[0].notes.insert(0, route_note)
    results.sort(key=lambda r: (not r.fails, r.score, r.points), reverse=True)
    best = results[0]
    if len(results) > 1:
        others = ", ".join(f"{x.slot}: {x.score:.1f}" for x in results[1:])
        best.notes.append(f"also checked {others}")
    return best


# =============================================================================
# Output
# =============================================================================
def fmt_price(r: Result) -> str:
    if not r.item.price:
        return "-"
    amt, cur = r.item.price
    return f"{amt:g} {cur}"


def efficiency(r: Result) -> Optional[str]:
    if r.price_ex is None or r.price_ex <= 0:
        return None
    if r.fails:
        return "n/a (fails constraints)"
    return f"{r.points / r.price_ex:.1f} pts/ex, {max(0.0, r.score - 5) / r.price_ex:.3f} score-above-sidegrade/ex"


def explain(r: Result) -> str:
    out = []
    it = r.item
    title = f"{r.slot} candidate '{it.label}'"
    if it.price:
        title += f" — {fmt_price(r)}" + (f" (≈{r.price_ex:g} ex)" if r.price_ex is not None else "")
    out.append(title)
    if r.old:
        out.append(f"  - Replaces {r.old.label}: {r.old.summary()}")
    else:
        out.append("  - Slot is empty in the PoB build")
    out.append(f"  - Candidate: {it.summary(12)}")
    for c in sorted(r.contribs, key=lambda c: -abs(c.pts)):
        out.append(f"  - {c.text}  → {c.pts:+.1f} pts → {c.score:+.2f}")
    if it.unparsed:
        out.append(f"  - (not scored: {'; '.join(it.unparsed[:4])}{' ...' if len(it.unparsed) > 4 else ''})")
    for n in r.notes:
        out.append(f"  - note: {n}")
    out.append(f"  = total {r.points:+.1f} pts → 5 + 5·tanh({r.points:.1f}/{CONFIG['score_scale']:g}) = {r.raw_score:.1f}")
    if r.fails:
        verdict = f"  Verdict {r.score:.1f}/10 ✗ HARD FAIL (capped at {CONFIG['fail_cap']:g}): " + "; ".join(r.fails)
        if r.paper_score > r.raw_score + 0.3:
            verdict += f" (on paper, ignoring the lost res, it would rate {r.paper_score:.1f})"
        if r.fixes:
            verdict += ". Fix: " + "; ".join(r.fixes)
    else:
        tag = ("clear upgrade" if r.score >= 7 else "upgrade" if r.score >= 5.75 else
               "sidegrade" if r.score >= 4.25 else "downgrade")
        verdict = f"  Verdict {r.score:.1f}/10 — {tag}: " + ", ".join(r.short[:7])
    out.append(verdict)
    eff = efficiency(r)
    if eff:
        out.append(f"  Price efficiency: {eff}")
    return "\n".join(out)


def table(results: List[Result]) -> str:
    rows = [("#", "score", "slot", "item", "price", "pts/ex", "why")]
    for i, r in enumerate(results, 1):
        eff = "-"
        if r.price_ex and not r.fails:
            eff = f"{r.points / r.price_ex:.1f}"
        why = ("FAIL: " + "; ".join(r.fails)) if r.fails else ", ".join(r.short[:5])
        rows.append((str(i), f"{r.score:.1f}", r.slot, r.item.label[:34], fmt_price(r), eff, why[:90]))
    widths = [max(len(row[c]) for row in rows) for c in range(len(rows[0]) - 1)]
    lines = []
    for j, row in enumerate(rows):
        lines.append("  ".join(row[c].ljust(widths[c]) for c in range(len(widths))) + "  " + row[-1])
        if j == 0:
            lines.append("-" * (sum(widths) + 2 * len(widths) + 20))
    return "\n".join(lines)


# =============================================================================
# needs
# =============================================================================
def slot_needs(p: Profile, slot: str, bench: Optional[Benchmark]) -> Tuple[List[str], Dict[str, Any]]:
    lines, query, _prefill = slot_needs_detail(p, slot, bench)
    return lines, query


def slot_needs_detail(p: Profile, slot: str, bench: Optional[Benchmark]
                      ) -> Tuple[List[str], Dict[str, Any], List[Dict[str, Any]]]:
    """slot_needs plus a prefill list for search forms: one entry per stat filter,
    {"stat", "min", "group": "and"|"count", "why"} where "why" is a one-line player-facing reason."""
    it = p.slots.get(slot)
    prefill: List[Dict[str, Any]] = []
    where = slot.lower()
    plural = where in ("gloves", "boots")
    gives, it_ = ("give", "they") if plural else ("gives", "it")
    cat = SLOT_TO_CATEGORY.get(slot)
    lines: List[str] = []
    and_filters: List[Dict[str, Any]] = []
    count_filters: List[Dict[str, Any]] = []

    def f(key, mn, why="", group="and"):
        sid, text = TRADE_STATS[key]
        entry = {"id": sid if sid else f"TODO:{text}", "text": text, "value": {"min": int(round(mn))}}
        prefill.append({"stat": key, "min": int(round(mn)), "group": group, "why": why})
        return entry

    s = it.stats if it else {}
    # resistances that are load-bearing
    for ele in ("fire", "cold", "light"):
        v = s.get(f"{ele}_res", 0)
        over = p.res_uncapped(ele) - p.res_cap(ele)
        need = v - max(0, over)
        if need > 0:
            lines.append(f"{ELE_NAME[ele]} res {need:.0f}+ to keep the cap (current item gives {v:.0f}, overcap {over:.0f})")
            and_filters.append(f(f"{ele}_res", need,
                                 f"keeps {ELE_NAME[ele]} at {p.res_cap(ele):.0f}% when you swap out your current "
                                 f"{where} ({it_} {gives} {v:.0f}; "
                                 + (f"you're {over:.0f} over the cap)" if over > 0 else "you have no spare res)")))
    life_cur = s.get("life", 0)
    if slot in WEAPON_SLOTS:
        pass
    else:
        tgt = life_cur
        prof = bench.slot_profile(slot) if bench else {}
        bl = prof.get("life", (0, 0))[0]
        if bl > tgt:
            lines.append(f"life {bl:.0f}+ (ref median for this slot; yours {life_cur:.0f})")
            tgt = bl
        else:
            lines.append(f"life {max(life_cur, 1):.0f}+ (match current; ref median {bl:.0f})" if bl else
                         f"life {life_cur:.0f}+ (match current)")
        if tgt > 0:
            why = (f"similar builds run ~{bl:.0f} life here; yours has {life_cur:.0f}" if tgt == bl and bl > life_cur
                   else f"don't lose life: your current {where} {gives} {life_cur:.0f}")
            and_filters.append(f("life", tgt * 0.95, why))
    # chaos
    chaos_cur = p.s("ChaosResist")
    if slot not in WEAPON_SLOTS:
        if chaos_cur < CONFIG["chaos_soft_target"]:
            want = max(s.get("chaos_res", 0), 10)
            lines.append(f"chaos res {want:.0f}+ (you're at {chaos_cur:.0f}%; every slot that can roll it helps)")
            count_filters.append(f("chaos_res", want, f"you're at {chaos_cur:.0f}% chaos res; every slot "
                                                       f"that can roll it helps", "count"))
    # attributes
    for a, pk in (("str", "Str"), ("dex", "Dex"), ("int", "Int")):
        deficit = p.s("Req" + pk) - p.s(pk)
        if s.get(a, 0) > 0 and slot not in WEAPON_SLOTS:
            lines.append(f"{pk} {s[a]:.0f}+ (current item provides it; you're {max(0, deficit):.0f} short of gem reqs)")
            and_filters.append(f(a, s[a], f"your current {where} {gives} {s[a]:.0f} {pk}"
                                 + (f"; you're {deficit:.0f} short of gem requirements" if deficit > 0 else
                                    "; without it you may miss gem requirements")))
        elif deficit > 0 and slot not in WEAPON_SLOTS:
            count_filters.append(f(a, max(10, deficit), f"you're {deficit:.0f} {pk} short of gem requirements",
                                   "count"))
    if any(p.s("Req" + pk) > p.s(pk) for pk in ("Str", "Dex", "Int")) and slot not in WEAPON_SLOTS:
        short = ", ".join(f"{pk} {p.s('Req' + pk) - p.s(pk):.0f}" for pk in ("Str", "Dex", "Int")
                          if p.s("Req" + pk) > p.s(pk))
        lines.append(f"bonus: attributes (short by {short})")
    # spirit
    if s.get("spirit", 0) > 0:
        lines.append(f"spirit {s['spirit']:.0f}+ (reserved {p.spirit_reserved:.0f} vs available {p.spirit_available:.0f})")
        and_filters.append(f("spirit", s["spirit"], f"your current {where} {gives} {s['spirit']:.0f} Spirit; you "
                             f"reserve {p.spirit_reserved:.0f} of {p.spirit_available:.0f}"))
    # slot specifics
    if slot == "Boots":
        ms = s.get("move_speed", 0)
        if ms:
            lines.append(f"movement speed {ms:.0f}%+")
            and_filters.append(f("move_speed", ms, f"keeps your {ms:.0f}% movement speed"))
    ws = slot_weapon_set(slot)
    if ws is not None:
        skills = p.set_skills(ws)
        lines.insert(0, f"weapon set {ws}: used by {', '.join(skills) or 'no skills'}"
                        + (" (the set your PoB stats are computed with)" if ws == p.computed_weapon_set else ""))
    if slot == "Amulet" or ws is not None:
        pl = s.get("proj_levels", 0)
        if pl:
            lines.append(f"+{pl:.0f} projectile skill levels (keep)")
            and_filters.append(f("proj_levels", pl, f"keeps +{pl:.0f} to your projectile skill levels"))
    if ws is not None:
        fl = p.flags(ws)
        if s.get("added_fire"):
            lines.append(f"added fire ≥ {s['added_fire']:.0f} avg, physical/ele-with-attacks %, ignite magnitude")
            count_filters.append(f("ele_dmg_attacks", 60, "your build scales elemental attack damage", "count"))
            count_filters.append(f("ignite_mag", 20, "your build ignites", "count"))
        if fl.get("grenade"):
            gren = [x for x in p.set_skills(ws) if "Grenade" in x]
            have = ", ".join(f"{STAT_LABEL[k]} {s[k]:+g}" for k in ("grenade_proj", "grenade_twice", "grenade_cdr",
                                                                   "grenade_dmg") if s.get(k))
            lines.append(f"grenade mods for {', '.join(gren)}: extra grenade projectile, chance to activate a second "
                         f"time, grenade cooldown recovery" + (f" (current: {have})" if have else ""))
            count_filters.append(f("grenade_proj", 1, f"an extra grenade for {', '.join(gren)}", "count"))
            count_filters.append(f("grenade_twice", 15, "grenades activating twice is more damage per use", "count"))
            count_filters.append(f("grenade_cdr", 20, "faster grenade cooldowns", "count"))
        if fl.get("phys_to_fire") and s.get("phys_pct"):
            lines.append(f"physical damage {s['phys_pct']:.0f}%+ on the weapon (Oil Grenade converts it to fire, "
                         f"so it ignites)")
    if slot in ("Ring 1", "Ring 2", "Gloves"):
        count_filters.append(f("added_fire_attacks", 1, "your attacks scale with added fire damage", "count"))
    if slot in ARMOUR_SLOTS:
        if it and (it.props.get("armour") or it.props.get("evasion")):
            dl = it.props.get("armour", 0) + it.props.get("evasion", 0)
            lines.append(f"armour+evasion {dl:.0f}+ on the item (current), armour-applies-to-ele is a bonus")
    if slot == "Body Armour":
        if s.get("stun_flat"):
            lines.append(f"stun threshold {s['stun_flat']:.0f}+ helps vs stuns")
        if s.get("attr_req_reduction"):
            lines.append(f"NOTE: current body has {s['attr_req_reduction']:.0f}% reduced attribute requirements; "
                         f"losing it raises gem requirements")
    if bench:
        prof = bench.slot_profile(slot)
        if prof:
            lines.append("ref builds' rares here: " + ", ".join(f"{k} ~{v[0]:.0f}" for k, v in sorted(prof.items())))
        uq = bench.uniques.get("Ring" if slot.startswith("Ring") else slot)
        if uq:
            lines.append("ref uniques here: " + ", ".join(sorted(set(uq))))

    query: Dict[str, Any] = {
        "query": {
            "status": {"option": "online"},
            "stats": [{"type": "and", "filters": and_filters}],
            "filters": {
                "type_filters": {"filters": {"category": {"option": TRADE_CATEGORY.get(cat, "TODO")}}},
                "req_filters": {"filters": {"lvl": {"max": p.level}}},
            },
        },
        "sort": {"price": "asc"},
    }
    if count_filters:
        query["query"]["stats"].append({"type": "count", "value": {"min": 1}, "filters": count_filters})
    return lines, query, prefill


def benchmark_section(p: Profile, bench: Benchmark) -> str:
    out = ["BENCHMARK (reference builds similar to yours)"]
    for r, sim in bench.all_refs:
        used = "used" if r in bench.refs else "ignored (too different)"
        out.append(f"  ref {r.name}: {r.archetype()}  [similarity {sim:.2f}, {used}]")
    if not bench.refs:
        out.append("  (no refs — add some with: scorer.py refs add <code|file|url>)")
        return "\n".join(out)
    out.append(f"  {'stat':<24}{'you':>9}{'ref median':>12}{'ref range':>18}   gap")
    for k in BENCH_STATS:
        med = bench.median(k)
        if med is None:
            continue
        lo, hi = bench.rng(k)
        cur = p.s(k) if k != "Armour" else p.defence_total
        gap = med - cur
        flag = "  ← behind" if gap > 0.05 * max(1, med) else ""
        out.append(f"  {k:<24}{cur:>9,.0f}{med:>12,.0f}{f'{lo:,.0f}–{hi:,.0f}':>18}   {gap:+,.0f}{flag}")
    # skills / uniques
    skills = {}
    for r in bench.refs:
        for s in r.main_skills():
            skills[s] = skills.get(s, 0) + 1
    out.append("  ref main skills: " + ", ".join(f"{k} ({v}/{len(bench.refs)})" for k, v in sorted(skills.items(), key=lambda x: -x[1])))
    uq = sorted({u for v in bench.uniques.values() for u in v})
    if uq:
        out.append("  ref key uniques: " + "; ".join(uq))
    return "\n".join(out)



# =============================================================================
# similar — discover / aggregate builds like yours
# =============================================================================
# Sources (see README "How it finds similar builds"):
#   * refs/*.xml           reference builds you saved (offline; seeded with 3 Gemling ignite builds)
#   * --from FILE          lines of PoB codes / pobb.in or poe.ninja-pob links / file paths, optionally
#                          labelled "Name | link | code", or JSON files saved from a character page
#                          (shape: {account, name, level, pathOfBuildingExport, ...})
#   * --ref SRC            same, one at a time
# The tool deliberately does NOT crawl poe.ninja's internal builds API: poe.ninja documents it as
# "undocumented, unsupported, and not available for third-party use" (https://poe.ninja/docs/api).
NINJA_BUILDS_URL = "https://poe.ninja/poe2/builds"


class RefBuild:
    def __init__(self, profile: Profile, label: str, link: str = "", source: str = ""):
        self.p, self.label, self.link, self.source = profile, label, link, source


_last_fetch = [0.0]


def polite_get(url: str, retries: int = 3, min_interval: float = 1.0) -> str:
    """GET with >=1s spacing between requests and simple retry/backoff."""
    import time
    err = None
    for attempt in range(retries):
        wait = _last_fetch[0] + min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_fetch[0] = time.time()
        try:
            return _http_get(url, timeout=15)
        except urllib.error.HTTPError as e:
            err = e
            if e.code in (403, 404):
                break
        except (urllib.error.URLError, OSError) as e:
            err = e
        time.sleep(2 ** attempt)
    raise ValueError(f"{url}: {err}")


def _ref_from_json(obj: Dict[str, Any], src: str) -> Optional[RefBuild]:
    code = obj.get("pathOfBuildingExport") or obj.get("pob") or obj.get("code")
    if not code:
        return None
    xml = _xml_or_code_from_text(code)
    if not xml:
        return None
    acct, char = obj.get("account", ""), obj.get("name", "")
    league = obj.get("league", "")
    link = obj.get("link") or (f"{NINJA_BUILDS_URL}/{league.lower().replace(' ', '-')}/character/{acct}/{char}"
                               if acct and char else "")
    label = f"{acct}/{char}" if acct else (char or os.path.basename(src))
    return RefBuild(Profile(xml, name=label), label, link, src)


def collect_ref_builds(from_files: List[str], refs: List[str], use_store: bool, offline: bool) -> List[RefBuild]:
    out: List[RefBuild] = []
    seen = set()

    def add(xml: Optional[str], label: str, link: str, src: str):
        if not xml:
            return
        h = hashlib.sha1(xml.encode()).hexdigest()
        if h in seen:
            return
        seen.add(h)
        out.append(RefBuild(Profile(xml, name=label), label, link, src))

    if use_store and os.path.isdir(REFS_DIR):
        for fn in sorted(os.listdir(REFS_DIR)):
            if fn.endswith(".xml"):
                with open(os.path.join(REFS_DIR, fn), encoding="utf-8") as f:
                    xml = f.read()
                meta = {}
                mp = os.path.join(REFS_DIR, fn[:-4] + ".meta.json")
                if os.path.exists(mp):
                    with open(mp, encoding="utf-8") as f:
                        meta = json.load(f)
                add(xml, meta.get("label", fn[:-4]), meta.get("link", ""), "refs/" + fn)

    def handle(src: str, label: str = "", link: str = ""):
        src = src.strip()
        if not src or src.startswith("#"):
            return
        if re.match(r"^https?://", src):
            if offline:
                print(f"[similar] offline: skipping URL {src}", file=sys.stderr)
                return
            try:
                xml = fetch_pob_from_url(src)
            except ValueError as e:
                print(f"[similar] {e}", file=sys.stderr)
                return
            add(xml, label or src.rstrip("/").split("/")[-1], link or src, src)
            return
        if os.path.exists(src) and src.lower().endswith(".json"):
            with open(src, encoding="utf-8") as f:
                obj = json.load(f)
            objs = obj if isinstance(obj, list) else obj.get("characters", [obj]) if isinstance(obj, dict) else []
            for o in objs:
                rb = _ref_from_json(o, src)
                if rb:
                    add(rb.p.xml, label or rb.label, link or rb.link, src)
            return
        try:
            xml = load_pob_xml(src)
        except ValueError as e:
            print(f"[similar] {e}", file=sys.stderr)
            return
        add(xml, label or (os.path.basename(src) if os.path.exists(src) else f"code-{len(out) + 1}"), link, src[:40])

    for ff in from_files:
        with open(ff, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "|" in line:
                    parts = [x.strip() for x in line.split("|")]
                    if len(parts) >= 3:
                        handle(parts[2], parts[0], parts[1])
                    else:
                        handle(parts[-1], parts[0])
                else:
                    handle(line)
    for r in refs:
        handle(r)
    return out


def aggregate_similar(me: Profile, builds: List[RefBuild], top: int, min_level: int) -> Dict[str, Any]:
    scored = []
    for rb in builds:
        if rb.p.level < min_level:
            continue
        parts = similarity_parts(me, rb.p)
        sim = sum(SIM_WEIGHTS[k] * v for k, v in parts.items())
        scored.append((sim, parts, rb))
    scored.sort(key=lambda x: -x[0])
    kept = scored[:top]
    n = len(kept)
    slots: Dict[str, Any] = {}
    for sname in [s for s in GEAR_SLOTS]:
        key = "Ring" if sname.startswith("Ring") else sname
        if key in slots:
            continue
        uniq: Dict[str, int] = {}
        rares: List[Dict[str, float]] = []
        examples = []
        holders = 0
        for sim, parts, rb in kept:
            names = ["Ring 1", "Ring 2"] if key == "Ring" else [sname]
            for sn in names:
                it = rb.p.slots.get(sn)
                if not it:
                    continue
                holders += 1
                if it.rarity == "Unique":
                    uniq[it.name] = uniq.get(it.name, 0) + 1
                else:
                    st = slot_summary_stats(it, sn)
                    st["_res_types"] = sum(1 for e in ("fire_res", "cold_res", "light_res") if it.stats.get(e))
                    rares.append(st)
                if len(examples) < 3 and all(e["build"] != rb.label for e in examples):
                    lab = it.label if it.rarity == "Unique" else f"rare {it.base}: {it.summary(5)}"
                    examples.append({"build": rb.label, "level": rb.p.level, "link": rb.link,
                                     "item": lab, "summary": it.summary(8)})
        pattern = {}
        if rares:
            for k in sorted({k for d in rares for k in d}):
                vals = [d[k] for d in rares if d.get(k)]
                if vals and len(vals) / len(rares) >= 0.34:
                    pattern[k] = {"median": statistics.median(vals), "share": round(len(vals) / len(rares), 2)}
        slots[key] = {"items_seen": holders, "uniques": dict(sorted(uniq.items(), key=lambda x: -x[1])),
                      "rare_count": len(rares), "rare_pattern": pattern, "examples": examples}
    stat_meds = {}
    for k in ("Life", "Armour", "Evasion", "ChaosResist", "EnergyShield", "Spirit", "Str", "Dex", "Int",
              "PhysicalMaximumHitTaken", "TotalEHP"):
        vals = [rb.p.s(k) for _, _, rb in kept if k in rb.p.stats]
        if vals:
            stat_meds[k] = {"median": statistics.median(vals), "min": min(vals), "max": max(vals)}
    return {
        "generated": __import__("datetime").date.today().isoformat(),
        "me": {"archetype": me.archetype(), "main_skills": me.main_skills(), "supports": me.key_supports()},
        "considered": len(scored), "kept": n,
        "builds": [{"label": rb.label, "link": rb.link, "level": rb.p.level, "similarity": round(sim, 3),
                    "parts": {k: round(v, 2) for k, v in parts.items()}, "archetype": rb.p.archetype(),
                    "source": rb.source} for sim, parts, rb in kept],
        "stats": stat_meds,
        "slots": slots,
    }


def describe_pattern(pattern: Dict[str, Any]) -> str:
    bits = []
    for k in ("life", "ele_res", "_res_types", "chaos_res", "defence", "attributes", "spirit", "proj_levels",
              "added_fire", "ignite_mag", "phys_pct", "move_speed", "stun_flat"):
        if k in pattern:
            m = pattern[k]["median"]
            sh = pattern[k]["share"]
            lab = {"ele_res": "total ele res", "_res_types": "ele res types", "chaos_res": "chaos res",
                   "defence": "armour+evasion", "attributes": "attributes", "added_fire": "avg added fire",
                   "ignite_mag": "% ignite mag", "phys_pct": "% phys", "move_speed": "% move speed",
                   "proj_levels": "proj levels", "stun_flat": "stun thr"}.get(k, k)
            share = "" if sh >= 0.99 else f" [{sh * 100:.0f}%]"
            mv = f"{m:.0f}" if abs(m) >= 10 else f"{m:g}"
            bits.append(f"{mv} {lab}{share}" if k != "_res_types" else f"{mv}× ele res{share}")
    return ", ".join(bits)


def similar_report(agg: Dict[str, Any]) -> str:
    out = [f"Similar builds: kept {agg['kept']} of {agg['considered']} considered (generated {agg['generated']})"]
    for b in agg["builds"]:
        out.append(f"  {b['similarity']:.2f}  {b['label']} L{b['level']}  {b['archetype']}" + (f"  {b['link']}" if b['link'] else ""))
    out.append("  stat medians: " + ", ".join(f"{k} {v['median']:,.0f}" for k, v in agg["stats"].items()))
    for key, sd in agg["slots"].items():
        if not sd["items_seen"]:
            continue
        n = agg["kept"] * (2 if key == "Ring" else 1)
        u = ", ".join(f"{name} {c}/{n}" for name, c in sd["uniques"].items())
        line = f"  {key:<14} uniques: {u or '-'}"
        if sd["rare_count"]:
            line += f" | rares ({sd['rare_count']}): {describe_pattern(sd['rare_pattern'])}"
        out.append(line)
    return "\n".join(out)


def latest_similar_cache() -> Optional[Dict[str, Any]]:
    if not os.path.isdir(REFS_DIR):
        return None
    files = sorted(f for f in os.listdir(REFS_DIR) if f.startswith("similar_") and f.endswith(".json"))
    if not files:
        return None
    with open(os.path.join(REFS_DIR, files[-1]), encoding="utf-8") as f:
        return json.load(f)


def slot_examples_text(agg: Dict[str, Any], slot: str) -> Optional[str]:
    key = "Ring" if slot.startswith("Ring") else slot
    sd = agg.get("slots", {}).get(key)
    if not sd or not sd["items_seen"]:
        return None
    n = agg["kept"] * (2 if key == "Ring" else 1)
    what = key.lower() if key != "Ring" else "ring"
    parts = []
    for name, c in list(sd["uniques"].items())[:3]:
        parts.append(f"{c}/{n} use {name}")
    if sd["rare_count"]:
        parts.append(f"rare {what}s ({sd['rare_count']}/{n}) median: {describe_pattern(sd['rare_pattern'])}")
    ex = "; ".join(f"{e['build']} L{e['level']}: {e['item']}" + (f" <{e['link']}>" if e["link"] else "")
                   for e in sd["examples"][:3])
    return f"Similar builds ({agg['kept']}): " + "; ".join(parts) + (f"\n      e.g. {ex}" if ex else "")


def cmd_similar(args):
    me = Profile(load_pob_xml(args.pob), name="you")
    print(header(me))
    print(f"  main skills: {', '.join(me.main_skills())}; key supports: {', '.join(me.key_supports())}")
    print(f"  uniques: {', '.join(me.uniques()) or '-'}")
    builds = collect_ref_builds(args.from_file or [], args.ref or [], not args.no_stored_refs, args.offline)
    if not builds:
        print("No candidate builds. Add some: refs add <code>, or --from codes.txt (see README).")
        return
    agg = aggregate_similar(me, builds, args.top, args.min_level)
    print()
    print(similar_report(agg))
    os.makedirs(REFS_DIR, exist_ok=True)
    path = os.path.join(REFS_DIR, f"similar_{agg['generated']}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(agg, f, indent=2, ensure_ascii=False)
    print(f"\nCached to {path} — score/rank will show these examples automatically.")
    print(f"To add more real ladder builds: open {NINJA_BUILDS_URL} in your browser, filter "
          f"Class={me.ascendancy}, Skills={' + '.join(me.main_skills()[:2])}, open characters and use "
          f"'Copy PoB code'; paste each as a line 'name | page-url | code' into a text file and run "
          f"'similar --from that.txt'.")

# =============================================================================
# CLI
# =============================================================================
def build_context(args) -> Tuple[Profile, Dict[str, float], List[str], Optional[Benchmark]]:
    for kv in getattr(args, "rate", None) or []:
        k, _, v = kv.partition("=")
        CONFIG["currency_to_exalted"][CURRENCY_ALIASES.get(k.lower(), k.lower())] = float(v)
    if getattr(args, "spirit_bonus", None) is not None:
        CONFIG["spirit_not_in_pob"] = args.spirit_bonus
    if getattr(args, "no_bonded", False):
        CONFIG["count_bonded_mods"] = False
    xml = load_pob_xml(args.pob)
    p = Profile(xml, name="you")
    if CONFIG["spirit_not_in_pob"]:
        p = apply_spirit_bonus(p)          # every report below sees the quest Spirit
    weights, notes = derive_weights(p)
    bench = None
    if not getattr(args, "no_bench", False):
        refs = load_ref_profiles(getattr(args, "ref", None) or [], use_store=not getattr(args, "no_stored_refs", False))
        bench = Benchmark(p, refs)
    return p, weights, notes, bench


def header(p: Profile) -> str:
    return f"Detected: {p.archetype()}"


def cmd_profile(args):
    p, weights, notes, bench = build_context(args)
    print(header(p))
    print(f"Life {p.s('Life'):.0f} (+{p.life_inc:.0f}% inc) | Armour+Evasion {p.defence_total:.0f} (+{p.armour_inc:.0f}% inc) | "
          f"ES {p.s('EnergyShield'):.0f} | phys max hit {p.s('PhysicalMaximumHitTaken'):.0f}")
    print("Resistances: " + ", ".join(
        f"{ELE_NAME[e]} {p.res_uncapped(e) if e != 'chaos' else p.s('ChaosResist'):.0f}% (cap {p.res_cap(e):.0f})"
        for e in ("fire", "cold", "light", "chaos")))
    print("Attributes: " + ", ".join(f"{k} {p.s(k):.0f}/{p.s('Req' + k):.0f} req" for k in ("Str", "Dex", "Int")))
    bonus = getattr(p, "spirit_bonus", None)
    print(f"Spirit: {p.s('Spirit'):.0f} total, {p.spirit_reserved:.0f} reserved "
          f"({p.s('SpiritUnreserved'):+.0f} unreserved"
          + (f", incl. +{bonus:.0f} quest Spirit)" if bonus else " in PoB; set --spirit-bonus if PoB misses quest spirit)"))
    print("\nWeight derivation:")
    for n in notes:
        print("  - " + n)
    print("\nSlots:")
    for sname in GEAR_SLOTS:
        it = p.slots.get(sname)
        if it:
            print(f"  {sname:<14} {it.label[:44]:<46} {it.summary(9)}")
            if it.unparsed:
                print(f"  {'':<14} (unscored: {'; '.join(it.unparsed[:3])})")
    if args.weights:
        print("\nEffective weights:")
        for k, v in sorted(weights.items()):
            print(f"  {k:<22}{v:g}")
    if bench:
        print()
        print(benchmark_section(p, bench))


def cmd_score(args, ranked: bool):
    p, weights, _, bench = build_context(args)
    print(header(p))
    items = load_candidates(args.items)
    if args.price and len(items) == 1:
        items[0].price = parse_price(args.price)
    results = []
    for it in items:
        r = best_evaluation(p, it, args.slot, weights, bench)
        if r is None:
            print(f"! could not determine slot for '{it.label}' (category {it.category}); use --slot", file=sys.stderr)
            continue
        results.append(r)
    if ranked:
        results.sort(key=lambda r: (r.score, r.points), reverse=True)
    if ranked or args.brief:
        print()
        print(table(results))
    agg = None if args.no_similar else latest_similar_cache()
    if not args.brief:
        for r in results:
            print()
            print(explain(r))
            if agg:
                ex = slot_examples_text(agg, r.slot)
                if ex:
                    print("  " + ex)
    if args.json:
        print(json.dumps([{
            "item": r.item.label, "slot": r.slot, "score": round(r.score, 2), "points": round(r.points, 1),
            "fails": r.fails, "reasons": r.short, "price": r.item.price, "price_ex": r.price_ex,
            "contributions": [{"key": c.key, "pts": round(c.pts, 1), "score": round(c.score, 3), "text": c.text}
                              for c in r.contribs]} for r in results], indent=2, ensure_ascii=False))


def cmd_needs(args):
    p, weights, _, bench = build_context(args)
    print(header(p))
    print()
    slots = [args.slot] if args.slot else [s for s in GEAR_SLOTS if s != "Weapon 1 Swap"]
    queries = {}
    for sname in slots:
        it = p.slots.get(sname)
        lines, q = slot_needs(p, sname, bench)
        print(f"{sname}: (now: {it.label if it else 'empty'})")
        for l in lines:
            print(f"    - {l}")
        queries[sname] = q
    print("\nNOTE: res needs assume only that one slot changes (overcap is shared between slots).")
    if bench:
        print()
        print(benchmark_section(p, bench))
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        for sname, q in queries.items():
            fn = os.path.join(args.out, re.sub(r"\W+", "_", sname.lower()) + ".json")
            with open(fn, "w", encoding="utf-8") as f:
                json.dump(q, f, indent=2)
        print(f"\nWrote {len(queries)} trade queries to {args.out}/")
    if not args.no_queries:
        print("\nDRAFT trade2 queries (POST to https://www.pathofexile.com/api/trade2/search/poe2/<league>):")
        for sname, q in queries.items():
            print(f"# {sname}")
            print(json.dumps(q, separators=(",", ":")))


def cmd_refs(args):
    if args.action == "add":
        for src in args.src:
            try:
                xml = load_pob_xml(src)
            except ValueError as e:
                print(f"! {e}")
                continue
            name = save_ref(xml, args.name if len(args.src) == 1 else None)
            print(f"saved refs/{name}.xml — {Profile(xml).archetype()}")
    elif args.action == "list":
        if not os.path.isdir(REFS_DIR):
            print("(no refs)")
            return
        for fn in sorted(os.listdir(REFS_DIR)):
            if fn.endswith(".xml"):
                with open(os.path.join(REFS_DIR, fn), encoding="utf-8") as f:
                    p = Profile(f.read(), fn[:-4])
                print(f"{fn[:-4]:<28} {p.archetype()}  | life {p.s('Life'):.0f}, armour {p.defence_total:.0f}, chaos {p.s('ChaosResist'):.0f}%")
    elif args.action == "rm":
        for n in args.src:
            path = os.path.join(REFS_DIR, n if n.endswith(".xml") else n + ".xml")
            if os.path.exists(path):
                os.remove(path)
                print(f"removed {path}")
            else:
                print(f"! not found: {path}")


# =============================================================================
# What-if plan simulator
# =============================================================================
PLAN_SLOTS = [s for s in GEAR_SLOTS if s != "Weapon 1 Swap"]      # weapon set 1 + the rest of the gear
_NON_WEAPON_PLAN_SLOTS = [s for s in GEAR_SLOTS if s not in WEAPON_SLOTS]


def plan_slots_for(weapon_set: int) -> List[str]:
    """Slots whose items count while `weapon_set` is active: that set's weapons plus all other gear."""
    return [weapon_set_slot("Weapon 1", weapon_set), weapon_set_slot("Weapon 2", weapon_set)] + _NON_WEAPON_PLAN_SLOTS
ELE_KEYS = ("fire", "cold", "light")
ATTRS = (("str", "Str"), ("dex", "Dex"), ("int", "Int"))
_JEWELLERY_ARMOUR = ["Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"]
# Where a missing stat can come from (explicit mods; heuristic, PoE2 1.0).
CAN_CARRY = {
    "fire_res": _JEWELLERY_ARMOUR, "cold_res": _JEWELLERY_ARMOUR, "light_res": _JEWELLERY_ARMOUR,
    "chaos_res": _JEWELLERY_ARMOUR, "str": _JEWELLERY_ARMOUR, "dex": _JEWELLERY_ARMOUR, "int": _JEWELLERY_ARMOUR,
    "spirit": ["Body Armour", "Amulet"], "life": _JEWELLERY_ARMOUR,
}
PLAN_STAT_ALIASES = {
    "lightning_res": "light_res", "lightning": "light_res", "light": "light_res", "light_res": "light_res",
    "fire": "fire_res", "fire_res": "fire_res", "cold": "cold_res", "cold_res": "cold_res",
    "chaos": "chaos_res", "chaos_res": "chaos_res", "life": "life", "mana": "mana", "spirit": "spirit",
    "str": "str", "strength": "str", "dex": "dex", "dexterity": "dex", "int": "int", "intelligence": "int",
    "armour": "defence", "evasion": "defence", "defence": "defence", "es": "es", "energy_shield": "es",
}
_SLOT_ALIASES = {"ring1": "Ring 1", "ring 1": "Ring 1", "ring2": "Ring 2", "ring 2": "Ring 2", "amulet": "Amulet",
                 "amu": "Amulet", "belt": "Belt", "helmet": "Helmet", "helm": "Helmet", "body": "Body Armour",
                 "body armour": "Body Armour", "body armor": "Body Armour", "chest": "Body Armour",
                 "gloves": "Gloves", "boots": "Boots", "weapon": "Weapon 1", "weapon 1": "Weapon 1",
                 "weapon1": "Weapon 1", "weapon 1 swap": "Weapon 1 Swap", "weapon swap": "Weapon 1 Swap",
                 "swap": "Weapon 1 Swap", "swap weapon": "Weapon 1 Swap", "weapon set 2": "Weapon 1 Swap",
                 "weapon 2 swap": "Weapon 2 Swap", "offhand": "Weapon 2", "off hand": "Weapon 2",
                 "weapon 2": "Weapon 2", "offhand swap": "Weapon 2 Swap", "weapon set 1": "Weapon 1"}
STAT_NAME = {"fire_res": "fire res", "cold_res": "cold res", "light_res": "lightning res", "chaos_res": "chaos res",
             "str": "Str", "dex": "Dex", "int": "Int", "spirit": "Spirit", "life": "life", "mana": "mana",
             "defence": "armour/evasion", "es": "energy shield"}


class PlanError(ValueError):
    pass


def plan_slot(name: Any) -> str:
    n = re.sub(r"\s+", " ", str(name or "")).strip()
    if n in GEAR_SLOTS or n in WEAPON_SLOTS:
        return n
    s = _SLOT_ALIASES.get(n.lower())
    if not s:
        raise PlanError(f"unknown slot {name!r} (use e.g. 'Ring 1', 'Amulet', 'Body Armour')")
    return s


def _plan_item(obj: Any, slot: str) -> Item:
    if isinstance(obj, Item):
        return obj
    if isinstance(obj, dict):
        items = parse_trade_json(obj)
        if not items:
            raise PlanError(f"{slot}: the listing JSON has no item")
        it = items[0]
    elif isinstance(obj, str) and obj.strip():
        it = parse_item_text(obj, source="plan")
    else:
        raise PlanError(f"{slot}: item must be item text, trade-listing JSON or null")
    if not it.category:
        it.category = SLOT_TO_CATEGORY.get(slot)
    return it


def _copy_item(it: Item) -> Item:
    import copy as _copy
    c = _copy.copy(it)
    c.stats, c.props, c.reqs = dict(it.stats), dict(it.props), dict(it.reqs)
    return c


def normalise_changes(changes: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Plan JSON -> [{kind: item|rune|stat, ...}] with parsed items. Raises PlanError on bad input."""
    out, notes = [], []
    if isinstance(changes, dict):
        changes = changes.get("changes", [])
    for i, ch in enumerate(changes or []):
        if not isinstance(ch, dict):
            raise PlanError(f"change #{i + 1} must be an object")
        label = ch.get("label")
        if "slot" in ch and ("rune_add" in ch or "rune_remove" in ch):
            slot = plan_slot(ch["slot"])
            add, _ = parse_mod_lines([ch["rune_add"]]) if ch.get("rune_add") else ({}, [])
            rem, _ = parse_mod_lines([ch["rune_remove"]]) if ch.get("rune_remove") else ({}, [])
            if not add and not rem:
                raise PlanError(f"{slot}: couldn't read the rune mod {ch.get('rune_add') or ch.get('rune_remove')!r}")
            delta = {k: add.get(k, 0) - rem.get(k, 0) for k in set(add) | set(rem)}
            txt = " / ".join(x for x in (f"remove {ch['rune_remove']}" if ch.get("rune_remove") else "",
                                         f"add {ch['rune_add']}" if ch.get("rune_add") else "") if x)
            out.append({"i": i, "kind": "rune", "slot": slot, "delta": delta, "label": label or f"{slot} rune: {txt}"})
        elif "slot" in ch:
            slot = plan_slot(ch["slot"])
            it = None if ch.get("item") is None else _plan_item(ch["item"], slot)
            if slot_weapon_set(slot) not in (None, 1):
                notes.append(f"{slot} is weapon set {slot_weapon_set(slot)}: checked on your character while "
                             f"that set is active (see weapon_sets)")
            out.append({"i": i, "kind": "item", "slot": slot, "item": it,
                        "label": label or (f"{slot} → {it.label}" if it else f"remove {slot}")})
        else:
            raw = ch.get("stats") if isinstance(ch.get("stats"), dict) else {k: v for k, v in ch.items() if k != "label"}
            stats = {}
            for k, v in raw.items():
                key = PLAN_STAT_ALIASES.get(str(k).lower().replace(" ", "_"))
                if not key:
                    raise PlanError(f"unknown stat {k!r} in change #{i + 1}")
                try:
                    stats[key] = stats.get(key, 0) + float(v)
                except (TypeError, ValueError):
                    raise PlanError(f"{k}: {v!r} is not a number")
            out.append({"i": i, "kind": "stat", "stats": stats,
                        "label": label or ", ".join(f"{v:+g} {STAT_NAME.get(k, k)}" for k, v in stats.items())})
    seen: Dict[str, int] = {}
    for c in out:
        if c["kind"] == "item":
            if c["slot"] in seen:
                raise PlanError(f"two items for {c['slot']} (changes #{seen[c['slot']] + 1} and #{c['i'] + 1}); keep one")
            seen[c["slot"]] = c["i"]
    return out, notes


def apply_plan_slots(p: Profile, changes: List[Dict[str, Any]]) -> Tuple[Dict[str, Optional[Item]], Dict[str, float]]:
    """Cumulative result of the changes, order-independent: items first, then runes, then tweaks."""
    slots: Dict[str, Optional[Item]] = dict(p.slots)
    for c in changes:
        if c["kind"] == "item":
            slots[c["slot"]] = c["item"]
    for c in changes:
        if c["kind"] == "rune":
            it = slots.get(c["slot"])
            if it is None:
                it = Item()
                it.base, it.category = "(empty)", SLOT_TO_CATEGORY.get(c["slot"])
            it = _copy_item(it)
            for k, v in c["delta"].items():
                it.stats[k] = it.stats.get(k, 0) + v
            slots[c["slot"]] = it
    tweaks: Dict[str, float] = {}
    for c in changes:
        if c["kind"] == "stat":
            for k, v in c["stats"].items():
                tweaks[k] = tweaks.get(k, 0) + v
    return slots, tweaks


def plan_sheet(p: Profile, slots: Dict[str, Optional[Item]], tweaks: Dict[str, float],
               weapon_set: Optional[int] = None) -> Dict[str, Any]:
    """Every total that matters for hard constraints, recomputed from PoB's totals + per-slot deltas.
    weapon_set: which set's weapons count (default: the set PoB's stats are computed with). Pass the
    set_view() profile for a set other than that one."""
    d: Dict[str, float] = {}
    new_items = []
    plan_slots = plan_slots_for(weapon_set or p.computed_weapon_set)
    for slot in plan_slots:
        old, new = p.slots.get(slot), slots.get(slot)
        if old is new:
            continue
        eo, en = effective(old, slot, p), effective(new, slot, p)
        for k in set(eo) | set(en):
            d[k] = d.get(k, 0) + en.get(k, 0) - eo.get(k, 0)
        if new is not None:
            new_items.append((slot, new))
    t = lambda k: tweaks.get(k, 0.0)
    inc = p.life_inc
    sheet: Dict[str, Any] = {}
    sheet["life"] = p.s("Life") + d.get("life_eff", 0) + d.get("str", 0) * CONFIG["str_life_per_point"] * (1 + inc / 100) + t("life")
    sheet["defence"] = p.defence_total + d.get("defence_eff", 0) + t("defence")
    sheet["es"] = p.s("EnergyShield") + d.get("es", 0) + t("es")
    sheet["mana"] = p.s("Mana") + d.get("mana", 0) + t("mana")
    for ele in ELE_KEYS:
        cap = p.res_cap(ele)
        u = p.res_uncapped(ele) + d.get(f"{ele}_res", 0) + t(f"{ele}_res")
        sheet[f"{ele}_res"] = {"uncapped": u, "cap": cap, "value": min(u, cap), "overcap": max(0.0, u - cap)}
    ccap = p.res_cap("chaos")
    cu = p.s("ChaosResist") + p.s("ChaosResistOverCap") + d.get("chaos_res", 0) + t("chaos_res")
    sheet["chaos_res"] = {"uncapped": cu, "cap": ccap, "value": min(cu, ccap), "overcap": max(0.0, cu - ccap)}
    red_total = sum(it.stats.get("attr_req_reduction", 0) for s, it in p.slots.items() if s in plan_slots and it)
    red_new = red_total + d.get("attr_req_reduction", 0)
    for a, pk in ATTRS:
        req = p.s("Req" + pk)
        base_req = req / (1 - red_total / 100) if red_total < 100 else req
        req_new = base_req * (1 - red_new / 100) if red_new < 100 else 0.0
        gear_req = max([it.reqs.get(a, 0) for _, it in new_items] or [0])
        sheet[a] = {"value": p.s(pk) + d.get(a, 0) + t(a), "req": max(req_new, gear_req), "req_gems": req_new}
    sheet["spirit"] = {"value": p.spirit_available + d.get("spirit", 0) + t("spirit"), "reserved": p.spirit_reserved,
                       "quest_bonus": getattr(p, "spirit_bonus", None) or (0 if getattr(p, "spirit_bonus", None) is not None
                                                                           else CONFIG["spirit_not_in_pob"])}
    sheet["_offence"] = {k: d.get(k, 0) for k in OFFENCE_KEYS + MISC_KEYS if abs(d.get(k, 0)) > 1e-9}
    sheet["_new_items"] = [(s, it) for s, it in new_items]
    return sheet


def _flat(sheet: Dict[str, Any]) -> Dict[str, float]:
    """Comparable numbers of a sheet (uncapped res, attribute values, spirit available)."""
    out = {}
    for k, v in sheet.items():
        if k.startswith("_"):
            continue
        out[k] = v["uncapped"] if isinstance(v, dict) and "uncapped" in v else (v["value"] if isinstance(v, dict) else v)
    return out


def sheet_delta(a: Dict[str, Any], b: Dict[str, Any]) -> Dict[str, float]:
    fa, fb = _flat(a), _flat(b)
    return {k: round(fb[k] - fa[k], 2) for k in fa if abs(fb[k] - fa[k]) >= 0.5}


def plan_violations(p: Profile, before: Dict[str, Any], after: Dict[str, Any]) -> List[Dict[str, Any]]:
    v: List[Dict[str, Any]] = []

    def add(stat, kind, value, required, text, before_short):
        short = required - value
        v.append({"stat": stat, "kind": kind, "value": round(value, 1), "required": round(required, 1),
                  "shortfall": round(short, 1), "text": text,
                  "pre_existing": before_short > 0.5, "worse": short > before_short + 0.5,
                  "new": before_short <= 0.5})
    for ele in ELE_KEYS:
        r, b = after[f"{ele}_res"], before[f"{ele}_res"]
        if r["uncapped"] < r["cap"] - 0.5:
            need = r["cap"] - r["uncapped"]
            add(f"{ele}_res", "res", r["uncapped"], r["cap"],
                f"{ELE_NAME[ele]} {r['uncapped']:.0f}%: needs +{need:.0f} (cap {r['cap']:.0f}%)",
                b["cap"] - b["uncapped"])
    for a, pk in ATTRS:
        r, b = after[a], before[a]
        if r["value"] < r["req"] - 0.5:
            add(a, "attr", r["value"], r["req"],
                f"{pk} {r['value']:.0f}/{r['req']:.0f}: needs +{r['req'] - r['value']:.0f} "
                f"(gems or gear needing more {pk} stop working)", b["req"] - b["value"])
    sp, bsp = after["spirit"], before["spirit"]
    if sp["value"] < sp["reserved"] - 0.5:
        add("spirit", "spirit", sp["value"], sp["reserved"],
            f"Spirit {sp['value']:.0f} vs {sp['reserved']:.0f} reserved: needs +{sp['reserved'] - sp['value']:.0f} "
            f"(persistent skills switch off)", bsp["reserved"] - bsp["value"])
    for slot, it in after["_new_items"]:
        for a, pk in ATTRS:
            need = it.reqs.get(a, 0)
            if need and after[a]["value"] < need - 0.5:
                v.append({"stat": a, "kind": "equip", "slot": slot, "value": round(after[a]["value"], 1),
                          "required": need, "shortfall": round(need - after[a]["value"], 1),
                          "text": f"{it.label} needs {need:.0f} {pk}; you'd have {after[a]['value']:.0f} (can't equip)",
                          "pre_existing": False, "worse": True, "new": True})
        lvl = it.reqs.get("level")
        if lvl and lvl > p.level:
            v.append({"stat": "level", "kind": "level", "slot": slot, "value": p.level, "required": lvl,
                      "shortfall": lvl - p.level, "text": f"{it.label} needs level {lvl:.0f} (you are {p.level})",
                      "pre_existing": False, "worse": True, "new": True})
    return v


def _plan_points(p: Profile, before, after, weights) -> List[Contribution]:
    cs: List[Contribution] = []
    dl = after["life"] - before["life"]
    if abs(dl) >= 0.5:
        cs.append(Contribution("life", weights["life_eff"] * dl, f"Life {before['life']:,.0f} → {after['life']:,.0f} ({dl:+.0f})"))
    dd = after["defence"] - before["defence"]
    if abs(dd) >= 1:
        cs.append(Contribution("defence", weights["defence_eff"] * dd,
                               f"Armour/evasion {before['defence']:,.0f} → {after['defence']:,.0f} ({dd:+.0f})"))
    de = after["es"] - before["es"]
    if abs(de) >= 0.5:
        cs.append(Contribution("es", weights["es"] * de, f"Energy shield {de:+.0f}"))
    buf = CONFIG["overcap_buffer"]
    for ele in ELE_KEYS:
        b, a = before[f"{ele}_res"], after[f"{ele}_res"]
        if abs(a["uncapped"] - b["uncapped"]) < 0.5:
            continue
        cap = a["cap"]
        pts = (weights["ele_res_to_cap"] * (min(a["uncapped"], cap) - min(b["uncapped"], cap)) +
               weights["ele_res_overcap"] * (_clamp(a["uncapped"], cap, cap + buf) - _clamp(b["uncapped"], cap, cap + buf)))
        cs.append(Contribution(f"{ele}_res", pts, f"{ELE_NAME[ele].title()} res {b['uncapped']:.0f}% → {a['uncapped']:.0f}% "
                               f"uncapped ({a['value']:.0f}% capped" + (f", +{a['overcap']:.0f} over)" if a["overcap"] else ")")))
    b, a = before["chaos_res"]["uncapped"], after["chaos_res"]["uncapped"]
    if abs(a - b) >= 0.5:
        soft, cap = CONFIG["chaos_soft_target"], before["chaos_res"]["cap"]
        val = lambda x: weights["chaos_res_low"] * min(x, soft) + weights["chaos_res_high"] * _clamp(x - soft, 0, cap - soft)
        cs.append(Contribution("chaos_res", val(a) - val(b), f"Chaos res {b:.0f}% → {min(a, cap):.0f}%"))
    for k, pk in ATTRS:
        b, a = before[k], after[k]
        if abs(a["value"] - b["value"]) < 0.5 and abs(a["req"] - b["req"]) < 0.5:
            continue
        pts = (weights["attr_deficit"] * (max(0, b["req"] - b["value"]) - max(0, a["req"] - a["value"]))
               + weights["attr_surplus"] * (max(0, a["value"] - a["req"]) - max(0, b["value"] - b["req"])))
        cs.append(Contribution(k, pts, f"{pk} {b['value']:.0f} → {a['value']:.0f} (needs {a['req']:.0f})"))
    ds = after["spirit"]["value"] - before["spirit"]["value"]
    if abs(ds) >= 0.5:
        cs.append(Contribution("spirit", weights["spirit"] * ds,
                               f"Spirit {before['spirit']['value']:.0f} → {after['spirit']['value']:.0f} "
                               f"(reserved {after['spirit']['reserved']:.0f})"))
    dm = after["mana"] - before["mana"]
    if abs(dm) >= 0.5:
        cs.append(Contribution("mana", weights["mana"] * dm, f"Mana {dm:+.0f}"))
    for k, dv in after["_offence"].items():
        if k in weights and abs(weights[k] * dv) >= 0.5:
            cs.append(Contribution(k, weights[k] * dv, f"{STAT_LABEL.get(k, k)} {dv:+g}"))
    return cs


def plan_fixes(p: Profile, violations: List[Dict[str, Any]], slots: Dict[str, Optional[Item]],
               changed: set, bench: Optional[Benchmark] = None) -> List[Dict[str, Any]]:
    """For each violation: the slots that could carry the missing stat, weakest first."""
    out = []
    for v in violations:
        stat = v["stat"] if v["kind"] != "equip" else v["stat"]
        cands = CAN_CARRY.get(stat)
        if not cands or v["kind"] == "level":
            continue
        need = max(1.0, v["shortfall"])
        ranked = []
        for slot in cands:
            it = slots.get(slot)
            has = it.stats.get(stat, 0) if it else 0.0
            cov = bench.coverage(it, slot) if bench else None
            life = it.stats.get("life", 0) if it else 0.0
            ranked.append((slot in changed, has, cov if cov is not None else 1.0, life, slot, it))
        ranked.sort(key=lambda r: (r[0], r[1], r[2], r[3]))
        sug = []
        for changed_slot, has, cov, life, slot, it in ranked[:3]:
            target = has + need
            keep = []
            try:
                lines, _q = slot_needs(p, slot, bench)
                keep = [l for l in lines if re.search(r"res|Str|Dex|Int|spirit", l) and STAT_NAME.get(stat, stat).split()[0] not in l][:2]
            except Exception:
                pass
            text = (f"{slot}: now {has:.0f} {STAT_NAME.get(stat, stat)}"
                    f"{' (' + it.label + ')' if it else ' (empty)'} — look for {target:.0f}+")
            sug.append({"slot": slot, "has": has, "target": round(target), "text": text, "keep": keep,
                        "search": {"slot": slot, "stats": {stat: round(target)}}})
        extra = []
        if stat in ("fire_res", "cold_res", "light_res"):
            extra.append(f"or socket a {RUNE_FOR[stat[:-4]]} in a helmet/body/gloves/boots/weapon socket")
        if stat in ("str", "dex", "int"):
            extra.append(f"or allocate {STAT_NAME[stat]} passive nodes")
        if stat == "spirit":
            extra.append("or drop a persistent skill; if PoB misses quest Spirit, raise the quest Spirit setting")
        out.append({"violation": v["text"], "stat": stat, "need": round(need), "slots": sug, "other": extra})
    return out


def simulate_plan(p: Profile, changes: List[Dict[str, Any]], weights: Optional[Dict[str, float]] = None,
                  bench: Optional[Benchmark] = None) -> Dict[str, Any]:
    """Apply slot changes / rune swaps / stat tweaks cumulatively and recompute the character's totals.

    changes: [{slot, item: text|listing JSON|None}, {slot, rune_add|rune_remove: mod text},
              {stat: delta} or {stats: {stat: delta}}, ...]. Order does not matter.
    Returns before/after sheets, violations (with shortfalls), per-change deltas, a 0-10 score with
    reasons and fix suggestions. Stat tweaks are added to the totals as given."""
    norm, notes = normalise_changes(changes)
    if weights is None:
        weights, _ = derive_weights(p)
    main_set = p.computed_weapon_set
    before = plan_sheet(p, p.slots, {})
    slots, tweaks = apply_plan_slots(p, norm)
    after = plan_sheet(p, slots, tweaks)
    # other weapon sets touched by the plan: the character while that set is active
    other_sets = sorted({slot_weapon_set(c["slot"]) for c in norm if c.get("slot")} - {None, main_set})
    set_sheets = {}
    for ws in other_sets:
        pv = set_view(p, ws)
        b2, a2 = plan_sheet(pv, pv.slots, {}, ws), plan_sheet(pv, slots, tweaks, ws)
        set_sheets[ws] = (pv, b2, a2)
    per_change = []
    for c in norm:
        s1, t1 = apply_plan_slots(p, [c])
        ws = slot_weapon_set(c.get("slot") or "")
        if ws in set_sheets:
            pv, b2, _a2 = set_sheets[ws]
            dl = sheet_delta(b2, plan_sheet(pv, s1, t1, ws))
        else:
            dl = sheet_delta(before, plan_sheet(p, s1, t1))
        per_change.append({"index": c["i"], "label": c["label"], "kind": c["kind"], "slot": c.get("slot"),
                           "weapon_set": ws, "delta": dl})
    viol = plan_violations(p, before, after)
    blocking = [v for v in viol if v["new"] or v["worse"]]
    contribs = _plan_points(p, before, after, weights)
    weapon_sets = []
    for ws, (pv, b2, a2) in set_sheets.items():
        v2 = plan_violations(pv, b2, a2)
        for v in v2:
            v["text"] = f"[weapon set {ws}] {v['text']}"
            v["weapon_set"] = ws
        blk2 = [v for v in v2 if v["new"] or v["worse"]]
        blocking += blk2
        viol += blk2                     # shortfalls the active set already has are listed once, above
        w2, _ = derive_weights(pv, ws)
        for c in _plan_points(pv, b2, a2, w2):
            c.text = f"[weapon set {ws}] {c.text}"
            contribs.append(c)
        clean2 = lambda sh: {k: v for k, v in sh.items() if not k.startswith("_")}
        weapon_sets.append({"set": ws, "skills": p.set_skills(ws), "before": clean2(b2), "after": clean2(a2),
                            "delta": sheet_delta(b2, a2), "ok": not blk2,
                            "note": "approximate: PoB exports totals for one weapon set; use the PoB engine for "
                                    "exact numbers"})
    points = sum(c.pts for c in contribs)
    raw = 5 + 5 * math.tanh(points / CONFIG["score_scale"])
    score = raw
    if blocking:
        score = max(0.0, min(raw, CONFIG["fail_cap"]) - 0.25 * (len(blocking) - 1))
    reasons = [f"{c.text} → {c.pts:+.0f} pts" for c in sorted(contribs, key=lambda c: -abs(c.pts))]
    reasons += [f"FAIL: {v['text']}" for v in blocking]
    reasons += [f"Already short before this plan: {v['text']}" for v in viol if v["pre_existing"] and not v["worse"]]
    changed = {c["slot"] for c in norm if c.get("slot")}
    clean = lambda sh: {k: v for k, v in sh.items() if not k.startswith("_")}
    return {"before": clean(before), "after": clean(after), "delta": sheet_delta(before, after),
            "changes": per_change, "violations": viol, "blocking": len(blocking),
            "ok": not blocking, "score": round(score, 1), "raw_score": round(raw, 2), "points": round(points, 1),
            "reasons": reasons, "fixes": plan_fixes(p, viol, slots, changed, bench), "notes": notes,
            "quest_spirit": before["spirit"]["quest_bonus"], "weapon_set": main_set, "weapon_sets": weapon_sets}


def plan_report(r: Dict[str, Any]) -> str:
    b, a = r["before"], r["after"]
    lines = [f"Plan score {r['score']:.1f}/10 — {'OK, no new violations' if r['ok'] else str(r['blocking']) + ' violation(s)'}", ""]
    lines.append(f"{'stat':<16}{'before':>10}{'after':>10}")
    for k in ("life", "defence", "es", "mana"):
        lines.append(f"{STAT_NAME.get(k, k):<16}{b[k]:>10,.0f}{a[k]:>10,.0f}")
    for k in ("fire_res", "cold_res", "light_res", "chaos_res"):
        lines.append(f"{STAT_NAME[k]:<16}{b[k]['uncapped']:>9.0f}%{a[k]['uncapped']:>9.0f}%  (cap {a[k]['cap']:.0f})")
    for k, pk in ATTRS:
        lines.append(f"{pk:<16}{b[k]['value']:>10.0f}{a[k]['value']:>10.0f}  (needs {a[k]['req']:.0f})")
    lines.append(f"{'Spirit':<16}{b['spirit']['value']:>10.0f}{a['spirit']['value']:>10.0f}  (reserved {a['spirit']['reserved']:.0f})")
    lines.append("\nChanges:")
    for c in r["changes"]:
        lines.append(f"  {c['index'] + 1}. {c['label']}: " + (", ".join(f"{k} {v:+g}" for k, v in c["delta"].items()) or "no stat change"))
    if r["violations"]:
        lines.append("\nViolations:")
        for v in r["violations"]:
            tag = "NEW" if v["new"] else ("WORSE" if v["worse"] else "already")
            lines.append(f"  [{tag}] {v['text']}")
    if r["fixes"]:
        lines.append("\nFixes:")
        for f in r["fixes"]:
            lines.append(f"  {f['violation']}")
            for s in f["slots"]:
                lines.append(f"    - {s['text']}")
            for o in f["other"]:
                lines.append(f"    - {o}")
    lines.append("\nWhy:")
    lines += [f"  - {x}" for x in r["reasons"][:12]]
    return "\n".join(lines)


def cmd_plan(args):
    p, weights, _, bench = build_context(args)
    src = args.plan
    if src == "-":
        text = sys.stdin.read()
    else:
        with open(src, encoding="utf-8") as f:
            text = f.read()
    try:
        plan = json.loads(text)
    except ValueError as e:
        raise ValueError(f"plan file is not JSON: {e}")
    r = simulate_plan(p, plan, weights, bench)
    print(header(p))
    print()
    print(plan_report(r))
    if args.json:
        print(json.dumps(r, indent=2, default=str))


# =============================================================================
# Character sheet: everything in the PoB export, compact (Ask Claude's get_character_detail)
# =============================================================================
SHEET_SECTIONS = ("items", "skills", "passives", "stats", "config")
_ITEM_HEADER_KEYS = {
    "unique id", "item level", "quality", "sockets", "rune", "levelreq", "implicits", "league", "crafted",
    "prefix", "suffix", "selected variant", "has alt variant", "has alt variant two", "selected alt variant",
    "selected alt variant two", "variant", "catalyst", "catalystquality", "radius", "limited to", "talisman tier",
    "requires class", "item class", "selected base variant", "base variant", "has variants", "evasion",
    "armour", "energy shield", "ward", "spirit", "charm slots", "item version", "corruptedimplicits",
}
_ITEM_FLAG_LINES = {"corrupted", "mirrored", "sanctified", "unidentified", "split", "fractured item",
                    "desecrated item", "synthesised item"}
_LINE_TAG_RX = re.compile(r"^\{([^}]*)\}")
_SHEET_MOD_GROUPS = ("implicit", "rune", "enchant", "explicit", "corrupted")


def _display_mod(raw: str, selected_variant: Optional[str]) -> Optional[Tuple[str, List[str]]]:
    """PoB raw mod line -> (game-like text with rolled values, tags) or None if not active."""
    line = html.unescape(raw.strip())
    tags: List[str] = []
    rng = 0.5
    while True:
        m = _LINE_TAG_RX.match(line)
        if not m:
            break
        t = m.group(1)
        if t.startswith("variant:"):
            if selected_variant and selected_variant not in t[8:].split(","):
                return None
        elif t.startswith("range:"):
            try:
                rng = float(t[6:])
            except ValueError:
                pass
        elif t.startswith("base:"):
            return None                     # a base-variant name line, not a mod
        elif not t.startswith("tags:"):
            tags.append(t.lower())
        line = line[m.end():]

    def lerp(mm):
        lo, hi = float(mm.group(1)), float(mm.group(2))
        v = lo + (hi - lo) * rng
        return str(int(round(v))) if abs(hi - lo) >= 1 or float(v).is_integer() else f"{v:.2f}"
    line = _RANGE_VAL_RX.sub(lerp, line).strip()
    return (line, tags) if line else None


def parse_pob_item_full(raw: str) -> Dict[str, Any]:
    """Every detail of one PoB item: rarity, name/base, ilvl, quality, sockets, runes, requirements and
    the mods grouped as implicit / rune / enchant / explicit / corrupted (rolled values filled in)."""
    text = re.sub(r"<ModRange[^>]*/>", "", raw)
    lines = [l.strip() for l in html.unescape(text).strip().splitlines() if l.strip()]
    it: Dict[str, Any] = {"rarity": "", "name": "", "base": "", "ilvl": None, "quality": None, "sockets": None,
                          "runes": [], "level_req": None, "corrupted": False, "flags": [],
                          "mods": {g: [] for g in _SHEET_MOD_GROUPS}}
    i = 0
    if lines and lines[0].lower().startswith("item class:"):
        i = 1
    if i < len(lines) and lines[i].lower().startswith("rarity:"):
        it["rarity"] = lines[i].split(":", 1)[1].strip().title()
        i += 1
    names = []
    while i < len(lines) and len(names) < 2:
        l = lines[i]
        m = re.match(r"^([A-Za-z][A-Za-z ]*?):\s*(.*)$", l)
        if (m and m.group(1).lower() in _ITEM_HEADER_KEYS) or l.startswith("{"):
            break
        names.append(l)
        i += 1
    if len(names) == 2 and it["rarity"] in ("Rare", "Unique", "Relic"):
        it["name"], it["base"] = names
    elif names:
        it["name"] = names[0]
        it["base"] = names[-1] if len(names) == 2 else names[0]
        if names[-1] not in pob_bases():
            best = max((b for b in pob_bases() if b in names[-1]), key=len, default=None)
            if best:
                it["base"] = best
    if len(names) == 2 and it["rarity"] not in ("Rare", "Unique", "Relic") and names[1] in pob_bases():
        it["name"], it["base"] = names[0], names[1]
    selected_variant = None
    implicit_left = 0
    for l in lines[i:]:
        m = re.match(r"^([A-Za-z][A-Za-z ]*?):\s*(.*)$", l)
        key = m.group(1).lower() if m else ""
        if m and key in _ITEM_HEADER_KEYS:
            val = m.group(2).strip()
            if key == "item level":
                it["ilvl"] = int(float(val)) if re.match(r"^\d+(\.\d+)?$", val) else val
            elif key == "quality":
                qm = re.search(r"(\d+)", val)
                it["quality"] = int(qm.group(1)) if qm else None
            elif key == "sockets":
                it["sockets"] = val
            elif key == "rune":
                if val and val.lower() != "none":
                    it["runes"].append(val)
            elif key == "levelreq":
                it["level_req"] = int(float(val)) if re.match(r"^\d+(\.\d+)?$", val) else None
            elif key == "implicits":
                implicit_left = int(val) if val.isdigit() else 0
            elif key == "selected variant":
                selected_variant = val
            elif key == "league":
                it["league"] = val
            continue
        if l.lower() in _ITEM_FLAG_LINES:
            if l.lower() == "corrupted":
                it["corrupted"] = True
            else:
                it["flags"].append(l)
            continue
        in_implicit = implicit_left > 0
        if in_implicit:
            implicit_left -= 1
        d = _display_mod(l, selected_variant)
        if not d:
            continue
        txt, tags = d
        if "rune" in tags:
            group = "rune"
        elif "corrupted" in tags:
            group = "corrupted"
        elif "enchant" in tags:
            group = "enchant"
        elif in_implicit or "implicit" in tags:
            group = "implicit"
        else:
            group = "explicit"
        extra = [t for t in tags if t in ("fractured", "desecrated", "crafted", "mutated", "custom")]
        it["mods"][group].append(txt + (f" ({', '.join(extra)})" if extra else ""))
    b = pob_bases().get(it["base"])
    req = {}
    if b:
        it["type"] = b[0]
        lvl, st, dx, nt = b[1]
        req = {k: v for k, v in (("level", lvl), ("str", st), ("dex", dx), ("int", nt)) if v}
        if b[2]:
            it["weapon_base"] = {"phys": f"{b[2][0]}-{b[2][1]}", "crit": b[2][2], "aps": b[2][3]}
        if "cannon" in (b[3] or []):
            it["kind"] = "Cannon"
    if it["level_req"]:
        req["level"] = it["level_req"]
    it["req"] = req
    it["mods"] = {g: v for g, v in it["mods"].items() if v}
    return it


def _attrs(s: str) -> Dict[str, str]:
    return {k: html.unescape(v) for k, v in re.findall(r'([\w:]+)="([^"]*)"', s)}


def _sheet_items(xml: str) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    items_raw = {m.group(1): m.group(2) for m in re.finditer(r'<Item id="(\d+)"[^>]*>(.*?)</Item>', xml, re.S)}
    am = re.search(r'<Items [^>]*activeItemSet="(\d+)"', xml)
    active = am.group(1) if am else "1"
    sm = re.search(rf'<ItemSet [^>]*id="{active}"[^>]*>(.*?)</ItemSet>', xml, re.S)
    out = []
    for m in re.finditer(r"<Slot ([^>]*)/?>", sm.group(1) if sm else ""):
        a = _attrs(m.group(1))
        iid, slot = a.get("itemId", "0"), a.get("name", "")
        if iid == "0" or iid not in items_raw:
            continue
        d = parse_pob_item_full(items_raw[iid])
        d["slot"] = slot
        ws = slot_weapon_set(slot)
        if ws:
            d["weapon_set"] = ws
        if a.get("active") == "false":
            d["inactive"] = True
        out.append(d)
    order = {s: i for i, s in enumerate(["Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap", "Weapon 1 Set 3",
                                         "Weapon 2 Set 3", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet",
                                         "Ring 1", "Ring 2", "Ring 3", "Belt"])}
    out.sort(key=lambda d: (order.get(d["slot"], 50), d["slot"]))
    return out, {k: v for k, v in items_raw.items()}


def _sheet_skills(xml: str, main_group: int) -> List[Dict[str, Any]]:
    sk = re.search(r'<Skills [^>]*activeSkillSet="(\d+)"', xml)
    sset = re.search(rf'<SkillSet [^>]*id="{sk.group(1)}"[^>]*>(.*?)</SkillSet>', xml, re.S) if sk else None
    out = []
    for idx, m in enumerate(re.finditer(r"<Skill ([^>]*)>(.*?)</Skill>", sset.group(1) if sset else xml, re.S), 1):
        a = _attrs(m.group(1))
        gems, supports = [], []
        for g in re.finditer(r"<Gem ([^>]*)/?>", m.group(2)):
            ga = _attrs(g.group(1))
            name = ga.get("nameSpec") or ""
            if not name:
                continue
            gid = ga.get("gemId", "") + " " + ga.get("skillId", "") + " " + ga.get("variantId", "")
            gem = {"name": name, "level": int(float(ga.get("level") or 0) or 0),
                   "quality": int(float(ga.get("quality") or 0) or 0)}
            if ga.get("enabled", "true") == "false":
                gem["enabled"] = False
            if ga.get("corrupted") == "true":
                gem["corrupted"] = True
            (supports if re.search(r"SupportGem|Support\b|Support[A-Z]|Support$", gid) else gems).append(gem)
        sets = [n for n in (1, 2, 3) if a.get(f"set{n}", "true") != "false"]
        e = {"index": idx, "enabled": a.get("enabled", "true") != "false", "sets": sets,
             "main": idx == main_group, "active": gems, "supports": supports}
        for k in ("label", "slot", "source"):
            if a.get(k):
                e[k] = a[k]
        if a.get("includeInFullDPS") == "true":
            e["full_dps"] = True
        if not gems and not supports and not e.get("label"):
            continue
        out.append(e)
    return out


def _sheet_passives(xml: str, p: Profile, items_raw: Dict[str, str]) -> Dict[str, Any]:
    tm = re.search(r'<Tree [^>]*activeSpec="(\d+)"', xml)
    specs = re.findall(r"<Spec ([^>]*)>(.*?)</Spec>", xml, re.S)
    if not specs:
        return {}
    k = int(tm.group(1)) - 1 if tm and 0 < int(tm.group(1)) <= len(specs) else 0
    attrs_s, body = specs[k]
    a = _attrs(attrs_s)
    nodes_db = tree_nodes()
    alloc = [int(x) for x in a.get("nodes", "").split(",") if x.strip().isdigit()]
    set_nodes = {int(n): [int(x) for x in ids.split(",") if x.strip().isdigit()]
                 for n, ids in re.findall(r'<WeaponSet(\d) nodes="([^"]*)"', body)}
    in_set = {nid: n for n, ids in set_nodes.items() for nid in ids}

    def nm(nid):
        n = nodes_db.get(str(nid))
        return n[0] if n else f"node {nid}"
    attr_pick: Dict[int, str] = {}
    am = re.search(r"<AttributeOverride ([^>]*)/?>", body)
    if am:
        for key, label in (("strNodes", "Strength"), ("dexNodes", "Dexterity"), ("intNodes", "Intelligence")):
            for x in _attrs(am.group(1)).get(key, "").split(","):
                if x.strip().isdigit():
                    attr_pick[int(x)] = label
    graph = tree_graph()
    flags = graph.get("flags") or {}
    asc, keys, notables, sockets, small, attr_nodes, unknown = [], [], [], [], 0, 0, 0
    small_names: Dict[str, int] = {}
    main_cost = 0
    for nid in alloc:
        n = nodes_db.get(str(nid))
        if not n:
            unknown += 1
            continue
        name, kind, ascname, stats = n
        tag = f" [weapon set {in_set[nid]}]" if nid in in_set else ""
        if not ascname and kind != "C" and "f" not in flags.get(str(nid), ""):
            main_cost += 1
        if kind in ("A", "a"):
            asc.append({"name": name, "notable": kind == "A", "stats": stats, "set": in_set.get(nid)})
        elif kind == "K":
            keys.append({"name": name, "stats": stats, "id": nid})
        elif kind == "N":
            notables.append({"name": name + tag, "stats": stats, "id": nid, "set": in_set.get(nid)})
        elif kind == "S":
            sockets.append(nid)
        elif kind == "T":
            attr_nodes += 1
            nm_ = "+5 " + attr_pick[nid] if nid in attr_pick else name
            small_names[nm_] = small_names.get(nm_, 0) + 1
        elif kind == "s":
            small += 1
            small_names[name] = small_names.get(name, 0) + 1
    jewels = []
    for m in re.finditer(r'<Socket ([^>]*)/?>', body):
        sa = _attrs(m.group(1))
        nid, iid = sa.get("nodeId"), sa.get("itemId", "0")
        if iid != "0" and iid in items_raw:
            d = parse_pob_item_full(items_raw[iid])
            d["socket"] = f"{nm(nid)} ({nid})" + ("" if nid and int(nid) in alloc else " — socket not allocated")
            if nid and nid.isdigit():
                d["socket_id"] = int(nid)
            jewels.append(d)
    attr_choice = {}
    for label in ("Strength", "Dexterity", "Intelligence"):
        c = sum(1 for x in alloc if attr_pick.get(x) == label)
        if c:
            attr_choice[{"Strength": "str", "Dexterity": "dex", "Intelligence": "int"}[label]] = c
    sets = {}
    for n, ids in sorted(set_nodes.items()):
        stats, lines = set_passive_stats(p, n) if p.set_nodes else ({}, [])
        sets[n] = {"nodes": [nm(x) for x in ids], "stat_lines": _merge_stat_lines(lines)}
    ws_used = {n: len(ids) for n, ids in set_nodes.items()}
    shared = sum(ws_used.values()) - max(ws_used.values()) if ws_used else 0
    level = p.level or 1
    points = {"used": main_cost - shared, "available": max(0, level - 1) + 24,
              "ascendancy": sum(1 for x in asc), "ascendancy_max": 8,
              "weapon_set": ws_used, "weapon_set_max": 24}
    points["unspent"] = points["available"] - points["used"]
    out = {"tree_version": a.get("treeVersion"), "allocated": len(alloc), "points": points, "ascendancy": asc,
           "keystones": keys, "notables": notables, "weapon_set_nodes": sets,
           "jewel_sockets": [{"id": s, "name": nm(s), "set": in_set.get(s)} for s in sockets], "jewels": jewels,
           "small_passives": small, "attribute_nodes": attr_nodes, "attribute_choices": attr_choice,
           "small_by_name": [{"name": k, "count": v} for k, v in sorted(small_names.items(), key=lambda kv: (-kv[1], kv[0]))]}
    if unknown:
        out["unknown_nodes"] = unknown
    if a.get("masteryEffects"):
        out["mastery_effects"] = a["masteryEffects"]
    return out


def _merge_stat_lines(lines: List[str]) -> List[str]:
    """Add up identical stat lines that differ only in the number ('+5 to Str' x3 -> '+15 to Str')."""
    tot: Dict[str, float] = {}
    order: List[str] = []
    other: List[str] = []
    for l in lines:
        m = re.match(r"^([+-]?)(\d+(?:\.\d+)?)(.*)$", l)
        if not m:
            other.append(l)
            continue
        key = m.group(1) + "#" + m.group(3)
        if key not in tot:
            order.append(key)
            tot[key] = 0.0
        tot[key] += float(m.group(2))
    out = []
    for key in order:
        v = tot[key]
        out.append(key.replace("#", f"{v:g}", 1))
    return out + list(dict.fromkeys(other))


def _sheet_stats(xml: str) -> Dict[str, Any]:
    def grab(tag):
        d: Dict[str, Any] = {}
        for k, v in re.findall(rf'<{tag} stat="([^"]+)" value="([^"]*)"', xml):
            try:
                f = float(v)
                d[html.unescape(k)] = int(f) if f.is_integer() else round(f, 2)
            except ValueError:
                d[html.unescape(k)] = v
        return d
    out: Dict[str, Any] = {"player": grab("PlayerStat")}
    mn = grab("MinionStat")
    if mn:
        out["minion"] = mn
    full = [_attrs(m.group(1)) for m in re.finditer(r"<FullDPSSkill ([^>]*)/?>", xml)]
    if full:
        out["full_dps_skills"] = full
    bm = re.search(r"<Buffs ([^>]*)/?>", xml)
    if bm:
        out["buffs"] = {k: v for k, v in _attrs(bm.group(1)).items() if v}
    return out


def _sheet_config(xml: str) -> Dict[str, Any]:
    cm = re.search(r'<Config [^>]*activeConfigSet="(\d+)"[^>]*>(.*?)</Config>', xml, re.S)
    if not cm:
        cm2 = re.search(r"<Config[^>]*>(.*?)</Config>", xml, re.S)
        body = cm2.group(1) if cm2 else ""
    else:
        cs = re.search(rf'<ConfigSet [^>]*id="{cm.group(1)}"[^>]*>(.*?)</ConfigSet>', cm.group(2), re.S)
        body = cs.group(1) if cs else cm.group(2)
    inputs, quests, placeholders = {}, {}, {}
    for m in re.finditer(r"<Input ([^>]*)/?>", body):
        a = _attrs(m.group(1))
        name = a.pop("name", "")
        val: Any = a.get("number") or a.get("string") or a.get("boolean")
        if "number" in a:
            try:
                val = float(a["number"])
                val = int(val) if val.is_integer() else val
            except ValueError:
                pass
        if name.startswith("quest"):
            if val not in ("false", None):
                quests[re.sub(r"\s+", " ", name[5:]).strip()] = re.sub(r"\s*\n\s*", " / ", str(val)).strip()
            continue
        inputs[name] = val
    for m in re.finditer(r"<Placeholder ([^>]*)/?>", body):
        a = _attrs(m.group(1))
        placeholders[a.get("name", "")] = a.get("number") or a.get("string")
    out: Dict[str, Any] = {"set": inputs, "quest_rewards": quests, "defaults_shown": placeholders}
    cust = [c.strip() for c in re.findall(r"<CustomModifierBlock[^>]*>(.*?)</CustomModifierBlock>", body, re.S)
            if c.strip()]
    if cust:
        out["custom_mods"] = cust
    return out


def character_sheet(src: Any, section: str = "all") -> Dict[str, Any]:
    """The whole character from a PoB export (XML/code/path or a Profile): summary, items in every slot
    (both weapon sets, flasks, charms, jewels, runes), skills per weapon set, passives (ascendancy,
    keystones, notables, weapon-set passives, jewel sockets), every exported stat and the config."""
    p = src if isinstance(src, Profile) else Profile(load_pob_xml(src))
    xml = p.xml
    section = (section or "all").lower()
    if section not in SHEET_SECTIONS + ("all", "summary"):
        raise ValueError(f"unknown section {section!r}; use one of {', '.join(SHEET_SECTIONS)} or all")
    items, items_raw = _sheet_items(xml)
    skills = _sheet_skills(xml, p.main_group)
    stats = p.stats
    main = next((g for g in skills if g["main"]), None)
    sets = {}
    for ws in p.weapon_sets():
        weps = [f"{d['slot']}: {d['name'] or d['base']}" + (f" ({d['base']})" if d["name"] and d["base"]
                                                              and d["name"] != d["base"] else "")
                for d in items if d.get("weapon_set") == ws]
        sets[ws] = {"weapons": weps, "skills": p.set_skills(ws)}
    summary = {
        "class": p.cls, "ascendancy": p.ascendancy, "level": p.level,
        "main_skill": (main["active"][0]["name"] if main and main["active"] else None),
        "stats_computed_with_weapon_set": p.computed_weapon_set, "active_weapon_set": p.active_weapon_set,
        "weapon_sets": sets,
        "key_stats": {k: stats[k] for k in ("CombinedDPS", "TotalDPS", "TotalDotDPS", "IgniteDPS", "TotalEHP", "Life",
                                            "EnergyShield", "Mana", "Spirit", "SpiritUnreserved", "Armour", "Evasion",
                                            "FireResist", "ColdResist", "LightningResist", "ChaosResist",
                                            "PhysicalMaximumHitTaken", "Str", "ReqStr", "Dex", "ReqDex", "Int",
                                            "ReqInt", "EffectiveMovementSpeedMod") if k in stats},
    }
    out: Dict[str, Any] = {"summary": summary}
    if section in ("all", "items"):
        out["items"] = items
    if section in ("all", "skills"):
        out["skills"] = skills
    if section in ("all", "passives", "items"):
        pas = _sheet_passives(xml, p, items_raw)
        if section in ("all", "passives"):
            out["passives"] = pas
        if section == "items" and pas.get("jewels"):
            out["jewels"] = pas["jewels"]
    if section in ("all", "stats"):
        out["stats"] = _sheet_stats(xml)
    if section in ("all", "config"):
        out["config"] = _sheet_config(xml)
    return out


def _fmt_num(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.1f}" if abs(v) < 1000 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _item_line(d: Dict[str, Any], full: bool) -> str:
    title = d.get("name") or d.get("base") or "?"
    if d.get("base") and d["base"] != title:
        title += f" ({d['base']})"
    meta = [d.get("rarity", "")]
    for k, lab in (("ilvl", "ilvl"), ("quality", "q")):
        if d.get(k) is not None:
            meta.append(f"{lab} {d[k]}")
    if d.get("sockets"):
        meta.append(f"sockets {d['sockets']}")
    if d.get("req"):
        meta.append("req " + " ".join(f"{k} {v}" for k, v in d["req"].items()))
    if d.get("weapon_base"):
        wb = d["weapon_base"]
        meta.append(f"base {wb['phys']} phys, {wb['aps']} APS, {wb['crit']}% crit")
    if d.get("corrupted"):
        meta.append("corrupted")
    meta += d.get("flags", [])
    head = f"{title} [{', '.join(x for x in meta if x)}]"
    parts = []
    if d.get("runes"):
        parts.append("runes: " + ", ".join(d["runes"]))
    for g in _SHEET_MOD_GROUPS:
        mods = d.get("mods", {}).get(g)
        if mods:
            parts.append(f"{g}: " + "; ".join(mods))
    sep = "\n    " if full else " | "
    return head + (sep + sep.join(parts) if parts else "")


def character_sheet_text(sheet: Dict[str, Any], section: str = "all") -> str:
    """Compact text of character_sheet(): a summary first, then the requested sections."""
    s = sheet.get("summary", {})
    ks = s.get("key_stats", {})
    out = [f"SUMMARY: {s.get('class')} / {s.get('ascendancy')} L{s.get('level')}; main skill {s.get('main_skill')}; "
           f"PoB stats computed with weapon set {s.get('stats_computed_with_weapon_set')}"]
    for ws, d in (s.get("weapon_sets") or {}).items():
        out.append(f"  weapon set {ws}: {'; '.join(d['weapons']) or 'empty'} — skills: {', '.join(d['skills']) or 'none'}")
    if ks:
        out.append("  " + ", ".join(f"{k} {_fmt_num(v)}" for k, v in ks.items()))
    if "items" in sheet:
        out.append("\nITEMS (every slot; mods as rolled):")
        for d in sheet["items"]:
            tag = f" (weapon set {d['weapon_set']})" if d.get("weapon_set") else ""
            out.append(f"- {d['slot']}{tag}: " + _item_line(d, True))
    jewels = sheet.get("jewels") or (sheet.get("passives") or {}).get("jewels")
    if jewels and ("items" in sheet or "passives" in sheet):
        out.append("\nJEWELS:")
        for d in jewels:
            out.append(f"- {d.get('socket')}: " + _item_line(d, True))
    if "skills" in sheet:
        out.append("\nSKILLS (sets = weapon sets the group is used with; * = PoB main skill):")
        for g in sheet["skills"]:
            act = ", ".join(f"{x['name']} L{x['level']}" + (f" Q{x['quality']}" if x.get("quality") else "")
                            + (" (off)" if x.get("enabled") is False else "") for x in g["active"]) or g.get("label", "")
            sup = ", ".join(f"{x['name']}" + (f" L{x['level']}" if x.get("level", 1) > 1 else "")
                            + (" (off)" if x.get("enabled") is False else "") for x in g["supports"])
            flags = []
            if not g["enabled"]:
                flags.append("DISABLED")
            if g.get("slot"):
                flags.append(f"from {g['slot']}")
            if g.get("source") and not g.get("slot"):
                flags.append(f"from {g['source']}")
            if g.get("full_dps"):
                flags.append("in Full DPS")
            out.append(f"{'*' if g['main'] else '-'} [{g['index']}] {act}" + (f" + {sup}" if sup else "")
                       + f" | sets {','.join(map(str, g['sets'])) or 'none'}" + (f" | {'; '.join(flags)}" if flags else ""))
    if "passives" in sheet and sheet["passives"]:
        pa = sheet["passives"]
        pts = pa.get("points") or {}
        out.append(f"\nPASSIVES ({pa.get('allocated')} allocated, tree {pa.get('tree_version')}; points used "
                   f"{pts.get('used')}/{pts.get('available')} (level - 1 + 24 quest points), ascendancy "
                   f"{pts.get('ascendancy')}/{pts.get('ascendancy_max')}"
                   + ("".join(f", weapon set {k} {v}/{pts.get('weapon_set_max')}" for k, v in (pts.get("weapon_set") or {}).items()))
                   + "):")
        if pa.get("ascendancy"):
            out.append("  ascendancy: " + "; ".join(f"{x['name']}" + (f" ({' / '.join(x['stats'])})" if x["stats"] else "")
                                                     for x in pa["ascendancy"]))
        if pa.get("keystones"):
            out.append("  keystones: " + "; ".join(f"{x['name']} ({' / '.join(x['stats'])})" for x in pa["keystones"]))
        if pa.get("notables"):
            out.append("  notables: " + "; ".join(f"{x['name']} ({' / '.join(x['stats'])})" for x in pa["notables"]))
        for ws, d in (pa.get("weapon_set_nodes") or {}).items():
            out.append(f"  weapon set {ws} only ({len(d['nodes'])} nodes): {', '.join(d['nodes'])}")
            if d.get("stat_lines"):
                out.append(f"    totals: {'; '.join(d['stat_lines'])}")
        if pa.get("jewel_sockets"):
            out.append("  jewel sockets allocated: " + ", ".join(f"{x['name']} {x['id']}" for x in pa["jewel_sockets"]))
        if pa.get("small_by_name"):
            out.append("  small passives: " + ", ".join(f"{x['name']} ×{x['count']}" if x["count"] > 1 else x["name"]
                                                       for x in pa["small_by_name"]))
        extra = [f"{pa.get('small_passives', 0)} small passives", f"{pa.get('attribute_nodes', 0)} attribute nodes"]
        if pa.get("attribute_choices"):
            extra.append("attribute picks " + ", ".join(f"{k} x{v}" for k, v in pa["attribute_choices"].items()))
        if pa.get("unknown_nodes"):
            extra.append(f"{pa['unknown_nodes']} nodes not in the 1.0 tree data")
        out.append("  " + "; ".join(extra))
    if "stats" in sheet:
        st = sheet["stats"]
        out.append(f"\nSTATS (all {len(st.get('player', {}))} PoB PlayerStat values, for the main skill):")
        out.append("  " + ", ".join(f"{k}={_fmt_num(v)}" for k, v in st.get("player", {}).items()))
        if st.get("minion"):
            out.append("  minion: " + ", ".join(f"{k}={_fmt_num(v)}" for k, v in st["minion"].items()))
        if st.get("full_dps_skills"):
            out.append("  full DPS skills: " + "; ".join(", ".join(f"{k}={v}" for k, v in x.items())
                                                         for x in st["full_dps_skills"]))
        if st.get("buffs"):
            out.append("  " + "; ".join(f"{k}: {v}" for k, v in st["buffs"].items()))
    if "config" in sheet:
        c = sheet["config"]
        out.append("\nCONFIG (options set in PoB):")
        out.append("  " + (", ".join(f"{k}={v}" for k, v in c.get("set", {}).items()) or "none"))
        if c.get("quest_rewards"):
            out.append("  quest rewards: " + "; ".join(f"{v}" for v in c["quest_rewards"].values()))
        if c.get("defaults_shown"):
            out.append("  PoB defaults (not set): " + ", ".join(f"{k}={v}" for k, v in c["defaults_shown"].items()))
        if c.get("custom_mods"):
            out.append("  custom modifiers: " + " / ".join(c["custom_mods"]))
    return "\n".join(out)


def character_sheet_compact(sheet: Dict[str, Any], max_mods: int = 6) -> str:
    """A few lines for a system prompt: gear one line per slot with key mods, skills per weapon set,
    key stats. Full detail stays in character_sheet_text()."""
    s = sheet.get("summary", {})
    out = [f"{s.get('class')} / {s.get('ascendancy')} L{s.get('level')}, main skill (PoB): {s.get('main_skill')}, "
           f"PoB stats are for weapon set {s.get('stats_computed_with_weapon_set')}"]
    for ws, d in (s.get("weapon_sets") or {}).items():
        out.append(f"Weapon set {ws}: {'; '.join(d['weapons']) or 'empty'} | skills: {', '.join(d['skills']) or 'none'}")
    for d in sheet.get("items", []):
        mods = []
        for g in ("explicit", "implicit", "rune", "enchant", "corrupted"):
            mods += d.get("mods", {}).get(g, [])
        title = d.get("name") or d.get("base")
        if d.get("base") and d["base"] != title:
            title += f" ({d['base']})"
        txt = "; ".join(mods[:max_mods]) + (f"; +{len(mods) - max_mods} more" if len(mods) > max_mods else "")
        out.append(f"- {d['slot']}: {title}: {txt}")
    ks = s.get("key_stats", {})
    if ks:
        out.append("Key stats: " + ", ".join(f"{k} {_fmt_num(v)}" for k, v in ks.items()))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Rate PoE2 items 0-10 against your PoB build.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(sp, pob=True):
        if pob:
            sp.add_argument("--pob", required=True, help="PoB code, file with code/XML (any surrounding text ok), or URL")
        sp.add_argument("--ref", action="append", help="reference build (code/file/URL); repeatable; saved to refs/")
        sp.add_argument("--no-bench", action="store_true", help="disable reference-build benchmark")
        sp.add_argument("--no-stored-refs", action="store_true", help="ignore refs/ folder, use only --ref")
        sp.add_argument("--rate", action="append", help="currency rate to exalted, e.g. --rate divine=120")
        sp.add_argument("--spirit-bonus", type=float, help="spirit you have that PoB doesn't count")
        sp.add_argument("--no-bonded", action="store_true", help="don't count 'Bonded:' rune mods")

    sp = sub.add_parser("profile", help="show build profile, archetype, weights and benchmark")
    common(sp)
    sp.add_argument("--weights", action="store_true", help="print all effective weights")
    sp.set_defaults(func=cmd_profile)

    for name, ranked in (("score", False), ("rank", True)):
        sp = sub.add_parser(name, help=f"{name} candidate items")
        common(sp)
        sp.add_argument("items", nargs="+", help="files (item text / trade JSON), '-' for stdin, or literal text")
        sp.add_argument("--slot", help="force slot, e.g. 'Ring 2'")
        sp.add_argument("--price", help="price for a single item, e.g. '5 ex' or '1 div'")
        sp.add_argument("--brief", action="store_true", help="table/verdict only, no step-by-step")
        sp.add_argument("--json", action="store_true", help="also print JSON results")
        sp.add_argument("--no-similar", action="store_true", help="don't show cached similar-build examples")
        sp.set_defaults(func=lambda a, r=ranked: cmd_score(a, r))

    sp = sub.add_parser("needs", help="per-slot targets + draft trade2 queries + benchmark")
    common(sp)
    sp.add_argument("--slot", help="only this slot")
    sp.add_argument("--out", help="write one query JSON per slot into this folder")
    sp.add_argument("--no-queries", action="store_true", help="don't print query JSON")
    sp.set_defaults(func=cmd_needs)

    sp = sub.add_parser("plan", help="what-if: apply several changes at once and recheck caps/attributes/spirit")
    common(sp)
    sp.add_argument("plan", help='plan JSON file ("-" = stdin): [{"slot": "Ring 1", "item": "<item text>"}, '
                                 '{"slot": "Helmet", "rune_add": "+12% to Lightning Resistance"}, {"lightning_res": 10}]')
    sp.add_argument("--json", action="store_true", help="also print the full JSON result")
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("similar", help="find/aggregate builds like yours; caches refs/similar_<date>.json")
    sp.add_argument("--pob", required=True)
    sp.add_argument("--from", dest="from_file", action="append",
                    help="text file: one PoB code / pobb.in link / file per line, or 'name | link | code'; or saved JSON")
    sp.add_argument("--ref", action="append", help="extra build code/file/URL")
    sp.add_argument("--top", type=int, default=15, help="keep the N most similar (default 15)")
    sp.add_argument("--min-level", type=int, default=90)
    sp.add_argument("--offline", action="store_true", help="never touch the network; local refs/ + files only")
    sp.add_argument("--no-stored-refs", action="store_true")
    sp.set_defaults(func=cmd_similar)

    sp = sub.add_parser("refs", help="manage stored reference builds")
    sp.add_argument("action", choices=["add", "list", "rm"])
    sp.add_argument("src", nargs="*", help="code/file/URL (add) or ref name (rm)")
    sp.add_argument("--name", help="name to store under (add, single source)")
    sp.set_defaults(func=cmd_refs)

    args = ap.parse_args(argv)
    try:
        args.func(args)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
