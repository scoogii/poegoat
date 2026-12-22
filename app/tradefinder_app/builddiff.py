"""build_diff(a, b): what differs between two builds (v0.4.6). A is "yours" (now), B the other one: a reference
build, a saved snapshot, a pasted PoB code, or yourself earlier.

    d = build_diff(xml_a, xml_b, scorer_module, labels=("You", "Reference"))
    d["tree"]     nodes only in A / only in B, grouped into clusters by tree links, named by notables; points
    d["gear"]     per slot: item names and the key mod differences
    d["skills"]   gems, supports, levels, quality and weapon sets: added / removed / changed
    d["ascendancy"]
    d["stats"]    every PlayerStat PoB exported, with the delta (B - A)
    diff_text(d)  the same as readable text (Ask Claude, copy)
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .passives import Spec, Tree, TreeError, parse_spec

# Stats shown first (the rest follow in PoB's order)
KEY_STATS = ["CombinedDPS", "TotalDPS", "TotalDotDPS", "IgniteDPS", "TotalEHP", "PhysicalMaximumHitTaken",
             "FireMaximumHitTaken", "ColdMaximumHitTaken", "LightningMaximumHitTaken", "ChaosMaximumHitTaken",
             "Life", "EnergyShield", "Mana", "Spirit", "SpiritUnreserved", "Armour", "Evasion",
             "PhysicalDamageReduction", "FireResist", "ColdResist", "LightningResist", "ChaosResist", "Str", "Dex",
             "Int", "LifeRegenRecovery", "ManaRegenRecovery", "EffectiveMovementSpeedMod"]
STAT_LABEL = {"CombinedDPS": "DPS (combined)", "TotalDPS": "hit DPS", "TotalDotDPS": "DoT DPS", "IgniteDPS": "ignite DPS",
              "TotalEHP": "effective HP", "PhysicalMaximumHitTaken": "max phys hit", "FireMaximumHitTaken": "max fire hit",
              "ColdMaximumHitTaken": "max cold hit", "LightningMaximumHitTaken": "max lightning hit",
              "ChaosMaximumHitTaken": "max chaos hit", "Life": "life", "EnergyShield": "energy shield", "Mana": "mana",
              "Spirit": "Spirit", "SpiritUnreserved": "unreserved Spirit", "Armour": "armour", "Evasion": "evasion",
              "PhysicalDamageReduction": "phys reduction %", "FireResist": "fire res", "ColdResist": "cold res",
              "LightningResist": "lightning res", "ChaosResist": "chaos res", "LifeRegenRecovery": "life regen /s",
              "ManaRegenRecovery": "mana regen /s", "EffectiveMovementSpeedMod": "movement speed"}
SLOT_ORDER = ["Weapon 1", "Weapon 2", "Weapon 1 Swap", "Weapon 2 Swap", "Helmet", "Body Armour", "Gloves", "Boots",
              "Amulet", "Ring 1", "Ring 2", "Ring 3", "Belt", "Charm 1", "Charm 2", "Charm 3", "Flask 1", "Flask 2"]
_NUM = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _template(line: str) -> Tuple[str, List[float]]:
    nums = [float(x) for x in _NUM.findall(line)]
    return _NUM.sub("#", line).strip().lower(), nums


def mod_diff(a: Sequence[str], b: Sequence[str], limit: int = 8) -> List[Dict[str, Any]]:
    """Key differences between two items' mod lists: same mod with other numbers, or only on one side.
    Each entry: {"mod", "a", "b"} (a/b: the line on each side, or None)."""
    ta: "OrderedDict[str, Tuple[str, List[float]]]" = OrderedDict()
    tb: "OrderedDict[str, Tuple[str, List[float]]]" = OrderedDict()
    for src, dst in ((a, ta), (b, tb)):
        for line in src:
            t, nums = _template(line)
            if t in dst:                       # same mod twice (rune + explicit): add the numbers
                old = dst[t]
                dst[t] = (old[0] + " + " + line, [x + y for x, y in zip(old[1], nums)] if len(old[1]) == len(nums) else nums)
            else:
                dst[t] = (line, nums)
    out = []
    for t in list(ta) + [k for k in tb if k not in ta]:
        la, lb = ta.get(t), tb.get(t)
        if la and lb:
            if la[1] == lb[1]:
                continue
            delta = None
            if len(la[1]) == len(lb[1]) and la[1]:
                delta = round(sum(lb[1]) / len(lb[1]) - sum(la[1]) / len(la[1]), 2)
            out.append({"mod": t, "a": la[0], "b": lb[0], "delta": delta})
        else:
            out.append({"mod": t, "a": la[0] if la else None, "b": lb[0] if lb else None})
    # both-sided changes first, then mods only one side has
    out.sort(key=lambda d: (d["a"] is None or d["b"] is None,))
    return out[:limit]


def _item_mods(d: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for g in ("implicit", "enchant", "rune", "explicit", "crafted", "fractured", "desecrated", "corrupted"):
        out += (d.get("mods") or {}).get(g, [])
    return out


def _item_title(d: Optional[Dict[str, Any]]) -> Optional[str]:
    if not d:
        return None
    t = d.get("name") or d.get("base") or "?"
    if d.get("base") and d["base"] != t:
        t += f" ({d['base']})"
    return t


def gear_diff(items_a: List[Dict[str, Any]], items_b: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_a = {d["slot"]: d for d in items_a}
    by_b = {d["slot"]: d for d in items_b}
    slots = sorted(set(by_a) | set(by_b), key=lambda s: (SLOT_ORDER.index(s) if s in SLOT_ORDER else 99, s))
    out = []
    for s in slots:
        a, b = by_a.get(s), by_b.get(s)
        ma, mb = _item_mods(a or {}), _item_mods(b or {})
        same = a and b and _item_title(a) == _item_title(b) and sorted(ma) == sorted(mb)
        e: Dict[str, Any] = {"slot": s, "a": _item_title(a), "b": _item_title(b), "same": bool(same)}
        if a and a.get("rarity"):
            e["a_rarity"] = a["rarity"]
        if b and b.get("rarity"):
            e["b_rarity"] = b["rarity"]
        if not same:
            e["mods"] = mod_diff(ma, mb)
        out.append(e)
    return out


def _skill_key(g: Dict[str, Any]) -> str:
    return (g["active"][0]["name"] if g.get("active") else g.get("label") or "?")


def skills_diff(sa: List[Dict[str, Any]], sb: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    def index(groups):
        out: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        for g in groups:
            k = _skill_key(g)
            n, i = k, 2
            while n in out:                 # Crossbow Shot on set 1 and set 2
                n, i = f"{k} #{i}", i + 1
            out[n] = g
        return out
    ia, ib = index(sa), index(sb)
    added, removed, changed, same = [], [], [], []

    def gem(g):
        a = g["active"][0] if g.get("active") else {}
        return {"skill": _skill_key(g), "level": a.get("level"), "quality": a.get("quality"), "sets": g.get("sets"),
                "supports": [s["name"] for s in g.get("supports", [])], "enabled": g.get("enabled", True)}
    for k, g in ia.items():
        if k not in ib:
            removed.append(gem(g))
    for k, g in ib.items():
        if k not in ia:
            added.append(gem(g))
            continue
        a, b = gem(ia[k]), gem(g)
        ch: Dict[str, Any] = {"skill": k}
        for f in ("level", "quality", "enabled"):
            if a[f] != b[f]:
                ch[f] = {"a": a[f], "b": b[f]}
        if a["sets"] != b["sets"]:
            ch["sets"] = {"a": a["sets"], "b": b["sets"]}
        sa_, sb_ = set(a["supports"]), set(b["supports"])
        lvl_a = {s["name"]: s.get("level") for s in ia[k].get("supports", [])}
        lvl_b = {s["name"]: s.get("level") for s in g.get("supports", [])}
        if sa_ != sb_:
            ch["supports_added"] = sorted(sb_ - sa_)
            ch["supports_removed"] = sorted(sa_ - sb_)
        lv = {s: {"a": lvl_a[s], "b": lvl_b[s]} for s in sa_ & sb_ if lvl_a[s] != lvl_b[s]}
        if lv:
            ch["support_levels"] = lv
        (changed if len(ch) > 1 else same).append(ch if len(ch) > 1 else {"skill": k})
    return {"added": added, "removed": removed, "changed": changed, "same": [x["skill"] for x in same]}


def stats_diff(pa: Dict[str, Any], pb: Dict[str, Any]) -> List[Dict[str, Any]]:
    keys = [k for k in KEY_STATS if k in pa or k in pb]
    keys += [k for k in list(pa) + [x for x in pb if x not in pa] if k not in keys]
    out = []
    for k in keys:
        a, b = pa.get(k), pb.get(k)
        e: Dict[str, Any] = {"stat": k, "label": STAT_LABEL.get(k, k), "a": a, "b": b, "key": k in KEY_STATS}
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            e["delta"] = round(b - a, 2)
            if abs(a) > 1e-9:
                e["pct"] = round((b - a) / abs(a) * 100, 1)
        out.append(e)
    return out


def tree_diff(tree: Tree, a: Spec, b: Spec) -> Dict[str, Any]:
    main = lambda s: {n for n in s.alloc if not tree.asc(n) and tree.kind(n) != "C"}
    only_a, only_b = main(a) - main(b), main(b) - main(a)
    pa, pb = tree.points(a), tree.points(b)
    ws_a = {k: sorted(tree.name(n) for n in v) for k, v in a.weapon_sets.items()}
    ws_b = {k: sorted(tree.name(n) for n in v) for k, v in b.weapon_sets.items()}
    return {"only_a": tree.clusters(only_a, a), "only_b": tree.clusters(only_b, b),
            "only_a_points": tree.path_cost(only_a), "only_b_points": tree.path_cost(only_b),
            "shared_points": tree.path_cost(main(a) & main(b)),
            "points_a": pa, "points_b": pb,
            "jewel_sockets_a": sorted(n for n in a.alloc if tree.kind(n) == "S"),
            "jewel_sockets_b": sorted(n for n in b.alloc if tree.kind(n) == "S"),
            "weapon_set_nodes_a": ws_a, "weapon_set_nodes_b": ws_b}


def ascendancy_diff(tree: Tree, a: Spec, b: Spec) -> Dict[str, Any]:
    pick = lambda s: {tree.name(n) for n in s.alloc if tree.asc(n) and tree.kind(n) != "C"}
    na, nb = pick(a), pick(b)
    return {"a": a.ascendancy, "b": b.ascendancy, "same_class": a.ascendancy == b.ascendancy,
            "only_a": sorted(na - nb), "only_b": sorted(nb - na), "shared": sorted(na & nb),
            "notables_b": [tree.info(n) for n in sorted(b.alloc) if tree.kind(n) == "A" and tree.name(n) in nb - na]}


def build_diff(xml_a: str, xml_b: str, mod: Any, tree: Optional[Tree] = None,
               labels: Tuple[str, str] = ("A", "B")) -> Dict[str, Any]:
    """Compare two PoB exports (XML). `mod` is the scorer module (its PoB export parsers)."""
    tree = tree or Tree.from_scorer(mod)
    sa, sb = parse_spec(xml_a), parse_spec(xml_b)
    pa, pb = mod.Profile(xml_a), mod.Profile(xml_b)
    ia, _ = mod._sheet_items(xml_a)
    ib, _ = mod._sheet_items(xml_b)
    out = {"labels": {"a": labels[0], "b": labels[1]},
           "summary": {"a": {"class": sa.cls, "ascendancy": sa.ascendancy, "level": sa.level,
                             "main_skills": pa.main_skills()},
                       "b": {"class": sb.cls, "ascendancy": sb.ascendancy, "level": sb.level,
                             "main_skills": pb.main_skills()}},
           "tree": tree_diff(tree, sa, sb), "ascendancy": ascendancy_diff(tree, sa, sb),
           "gear": gear_diff(ia, ib),
           "skills": skills_diff(mod._sheet_skills(xml_a, pa.main_group), mod._sheet_skills(xml_b, pb.main_group)),
           "stats": stats_diff(mod._sheet_stats(xml_a)["player"], mod._sheet_stats(xml_b)["player"])}
    out["text"] = diff_text(out)
    return out


def _n(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:,.1f}" if abs(v) < 1000 else f"{v:,.0f}"
    if isinstance(v, int):
        return f"{v:,}"
    return "—" if v is None else str(v)


def diff_text(d: Dict[str, Any], max_stats: int = 40) -> str:
    A, B = d["labels"]["a"], d["labels"]["b"]
    s = d["summary"]
    out = [f"BUILD DIFF: {A} = {s['a']['ascendancy'] or s['a']['class']} L{s['a']['level']} "
           f"({', '.join(s['a']['main_skills'][:3])}) vs {B} = {s['b']['ascendancy'] or s['b']['class']} "
           f"L{s['b']['level']} ({', '.join(s['b']['main_skills'][:3])}). Deltas are {B} minus {A}."]
    t = d["tree"]
    out.append(f"\nPASSIVE TREE: {A} uses {t['points_a']['used']} points, {B} {t['points_b']['used']}; "
               f"{t['shared_points']} shared. Only {A}: {t['only_a_points']} points; only {B}: {t['only_b_points']}.")
    for side, lab in (("only_b", f"Only {B} has"), ("only_a", f"Only {A} has")):
        if t[side]:
            out.append(f"  {lab}:")
            for c in t[side]:
                stats = "; ".join(f"{x['name']}: {' / '.join(x['stats'])}" for x in c["notables"])
                small = ", ".join(f"{x['name']} ×{x['count']}" if x["count"] > 1 else x["name"] for x in c["small"])
                out.append(f"  - {c['name']} ({c['points']} pts)" + (f": {stats}" if stats else "")
                           + (f" | small: {small}" if small else ""))
    a = d["ascendancy"]
    out.append(f"\nASCENDANCY: {A} {a['a']} vs {B} {a['b']}." + (f" Only {B}: {', '.join(a['only_b'])}." if a["only_b"] else "")
               + (f" Only {A}: {', '.join(a['only_a'])}." if a["only_a"] else ""))
    out.append("\nGEAR (per slot; mod differences):")
    for g in d["gear"]:
        if g["same"]:
            out.append(f"- {g['slot']}: same ({g['a']})")
            continue
        out.append(f"- {g['slot']}: {A} {g['a'] or 'empty'} | {B} {g['b'] or 'empty'}")
        for m in g.get("mods", [])[:6]:
            if m["a"] and m["b"]:
                out.append(f"    {m['a']} → {m['b']}")
            elif m["b"]:
                out.append(f"    only {B}: {m['b']}")
            else:
                out.append(f"    only {A}: {m['a']}")
    sk = d["skills"]
    out.append("\nSKILLS:")
    for x in sk["added"]:
        out.append(f"+ only {B}: {x['skill']} L{x['level']} Q{x['quality']} sets {x['sets']} + {', '.join(x['supports'])}")
    for x in sk["removed"]:
        out.append(f"- only {A}: {x['skill']} L{x['level']} Q{x['quality']} sets {x['sets']} + {', '.join(x['supports'])}")
    for x in sk["changed"]:
        parts = []
        for f in ("level", "quality", "sets", "enabled"):
            if f in x:
                parts.append(f"{f} {x[f]['a']} → {x[f]['b']}")
        if x.get("supports_added"):
            parts.append(f"{B} adds {', '.join(x['supports_added'])}")
        if x.get("supports_removed"):
            parts.append(f"{B} drops {', '.join(x['supports_removed'])}")
        if x.get("support_levels"):
            parts.append("support levels " + ", ".join(f"{k} {v['a']}→{v['b']}" for k, v in x["support_levels"].items()))
        out.append(f"~ {x['skill']}: " + "; ".join(parts))
    if sk["same"]:
        out.append(f"= same: {', '.join(sk['same'])}")
    out.append(f"\nSTATS (PoB export of each build, for its own main skill; {A} → {B}):")
    rows = [x for x in d["stats"] if x.get("delta")]
    for x in rows[:max_stats]:
        out.append(f"  {x['label']}: {_n(x['a'])} → {_n(x['b'])}" + (f" ({x['pct']:+.1f}%)" if x.get("pct") is not None else ""))
    if len(rows) > max_stats:
        out.append(f"  …{len(rows) - max_stats} more stats differ")
    return "\n".join(out)
