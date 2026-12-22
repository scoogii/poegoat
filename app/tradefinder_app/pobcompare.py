"""Exact before/after numbers from Path of Building for Ask Claude (pob_compare_item, simulate_plan) and,
opt-in, for weapon listings. Falls back to the approximate scorer, and says so, whenever the engine
isn't bundled, fails to start, times out or can't read an item."""
from __future__ import annotations

import html
import re
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import applog, pob
from .pob_engine import COMPARE_METRICS, PobEngine, PobEngineError, trade_item_to_pob_text

MAX_SKILLS = 3              # damage skills compared per weapon (2 PoB calcs each, ~0.1 s per calc)
ALWAYS_SHOW = ("TotalEHP", "PhysicalMaximumHitTaken", "Life")
_LABEL = {k: lab for k, lab, _ in COMPARE_METRICS}


def _fmt(v: Optional[float]) -> str:
    if v is None:
        return "?"
    if abs(v) >= 100:
        return f"{v:,.0f}"
    return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 10 else f"{v:,.1f}".rstrip("0").rstrip(".")


def fmt_row(r: Dict[str, Any]) -> str:
    """'1,392 → 2,142 (+53.8%)'"""
    s = f"{_fmt(r.get('before'))} → {_fmt(r.get('after'))}"
    if r.get("pct") is not None:
        s += f" ({r['pct']:+.1f}%)"
    elif r.get("change"):
        s += f" ({r['change']:+g})"
    return s


def _avg_pair(v: float) -> Tuple[int, int]:
    lo = max(1, int(round(v * 0.67)))
    return lo, max(lo + 1, int(round(2 * v - lo)))


# One mod line per weightable weapon stat (Path of Building's own wording, from PoB-PoE2 Data/ModItem.lua),
# for a test value v (a typical roll). Used to measure what +v of the stat is worth in DPS.
WEAPON_TEST_LINES = {
    "phys_local": lambda v: f"{v:.0f}% increased Physical Damage",
    "added_phys_local": lambda v: "Adds {} to {} Physical Damage".format(*_avg_pair(v)),
    "added_fire_local": lambda v: "Adds {} to {} Fire Damage".format(*_avg_pair(v)),
    "attack_speed_local": lambda v: f"{v:.0f}% increased Attack Speed",
    "crit_local": lambda v: f"{v:.0f}% increased Critical Hit Chance",
    "proj_levels": lambda v: f"+{v:.0f} to Level of all Projectile Skills",
    "ele_dmg_attacks": lambda v: f"{v:.0f}% increased Elemental Damage with Attacks",
    "fire_dmg": lambda v: f"{v:.0f}% increased Fire Damage",
    "ignite_mag": lambda v: f"{v:.0f}% increased Ignite Magnitude",
    "grenade_proj": lambda v: ("Grenade Skills Fire an additional Projectile" if round(v) <= 1
                               else f"Grenade Skills Fire {v:.0f} additional Projectiles"),
    "grenade_twice": lambda v: f"Grenades have {v:.0f}% chance to activate a second time",
    "grenade_cdr": lambda v: f"{v:.0f}% increased Cooldown Recovery Rate for Grenade Skills",
    "grenade_dmg": lambda v: f"{v:.0f}% increased Grenade Damage",
}
CALIBRATION_SKILLS = 2      # skills of the weapon set measured (main one first); ~0.15 s per calc
CALIBRATION_BUDGET_S = 30.0  # give up (fall back to the scorer) if PoB is this slow


def pob_item_text(raw: str) -> str:
    """An item's text as saved in a PoB build (<Item> body) -> plain PoB item text (no XML children)."""
    lines = [html.unescape(x).strip() for x in (raw or "").splitlines()]
    return "\n".join(x for x in lines if x and not x.startswith("<"))


class PobService:
    def __init__(self, trade: Any, engine: Optional[PobEngine] = None):
        self.trade = trade
        self.engine = engine if engine is not None else PobEngine()
        self._lock = threading.Lock()
        self._weights_cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    # ------------------------------------------------------------------ inputs
    def status(self) -> Dict[str, Any]:
        return self.engine.status()

    def build_xml(self) -> str:
        b = self.trade.storage.active_build()
        if not b:
            raise PobEngineError("no build loaded (paste a PoB code first)")
        return pob.decode(b["code"])

    def _profile(self):
        prof = self.trade.profile()
        return prof.get("p") if isinstance(prof, dict) else None

    def _scorer(self):
        return getattr(self.trade.scorer, "mod", None)

    def item_text(self, item: Any = None, listing_id: Optional[str] = None) -> Tuple[str, Dict[str, Any]]:
        """(PoB item text, info) from item text, trade listing JSON or a listing_id from this session."""
        info: Dict[str, Any] = {}
        if listing_id:
            got = self.trade._listing_cache.get(str(listing_id))
            if not got:
                raise ValueError(f"listing {listing_id} is not from a search in this session; search again")
            listing, row = got
            info = {"listing_id": listing_id, "name": row.get("name") or row.get("base"), "base": row.get("base"),
                    "price": f"{row.get('price_amount')} {row.get('price_currency')}", "price_ex": row.get("price_ex"),
                    "scored_slot": row.get("scored_slot"), "listing": listing}
            return trade_item_to_pob_text(listing), info
        if isinstance(item, dict):
            info["listing"] = item
            return trade_item_to_pob_text(item), info
        if isinstance(item, str) and item.strip():
            return item.strip(), info
        raise ValueError("give the item as item text (Ctrl+C from the game) or a listing_id from search_trade")

    # ------------------------------------------------------------------ skills
    def relevant_skills(self, slot: str, skill: Optional[str] = None) -> Tuple[List[Optional[str]], Optional[int]]:
        """Which skills to compare for a slot: the given one, else for a weapon the damage skills that use its
        weapon set (main skill first), else PoB's main skill. Returns (skills, weapon set to calculate with)."""
        m, p = self._scorer(), self._profile()
        ws = m.slot_weapon_set(slot) if m is not None and slot else None
        if skill:
            return [skill], ws
        if p is None or ws is None:
            return [None], ws
        in_set = set(p.set_skills(ws))
        damage = [s for s in p.main_skills() if s in in_set]
        main = next((g["gems"][0][0] for g in p.skill_groups if g.get("main")), None)
        if main in in_set:
            damage = [main] + [s for s in damage if s != main]
        return (damage[:MAX_SKILLS] or [None]), ws

    # ------------------------------------------------------------------ compare one item
    def compare_item(self, slot: str, item: Any = None, listing_id: Optional[str] = None,
                     skill: Optional[str] = None) -> Dict[str, Any]:
        text, info = self.item_text(item, listing_id)
        m, p = self._scorer(), self._profile()
        if m is not None and slot:
            slot = m.plan_slot(slot)
        current = p.slots.get(slot) if p is not None else None
        out: Dict[str, Any] = {"slot": slot, "replaces": current.label if current else "(empty slot)"}
        if info.get("name"):
            out["candidate"] = info["name"] + (f" ({info['base']})" if info.get("base") and info["base"] != info["name"] else "")
            out["price"] = info.get("price")
        skills, ws = self.relevant_skills(slot, skill)
        if ws:
            out["weapon_set"] = ws
            if p is not None:
                out["weapon_set_skills"] = p.set_skills(ws)
        try:
            if not self.engine.available:
                raise PobEngineError(self.engine.missing() or "engine unavailable")
            with self._lock:
                res = self.engine.compare(self.build_xml(), [(slot, text)], skills, ws)
            out.update(self._format_compare(res, ws))
            out["engine"] = f"Path of Building {self.engine.version or ''} (headless, exact)".replace("  ", " ")
            return out
        except (PobEngineError, ValueError) as e:
            applog.log.info("PoB compare fell back to the scorer: %s", e)
            out["engine"] = "approximate scorer"
            out["pob_unavailable"] = (f"Path of Building's engine couldn't calculate this ({e}). These are the "
                                      f"approximate scorer's numbers: no DPS or EHP, don't quote any.")
            out.update(self._approximate(slot, text, info))
            return out

    def _format_compare(self, res: Dict[str, Any], ws: Optional[int]) -> Dict[str, Any]:
        damage = []
        for s in res.get("skills", []):
            row: Dict[str, Any] = {"skill": s.get("skill") or "main skill"}
            if s.get("part"):
                row["part"] = s["part"]
            row["calculated_with_weapon_set"] = s.get("weapon_set_after") or s.get("weapon_set")
            if ws and row["calculated_with_weapon_set"] != ws:
                row["note"] = (f"{row['skill']} can't be used with weapon set {ws} in your PoB (its set flags), so "
                               f"PoB calculated it with set {row['calculated_with_weapon_set']}: this item doesn't change it")
            for k, r in s.get("metrics", {}).items():
                if k == "CombinedDPS" or (r.get("before") or r.get("after")):
                    row[_LABEL.get(k, k)] = fmt_row(r)
            dps = s.get("metrics", {}).get("CombinedDPS", {})
            row["dps_change_pct"] = dps.get("pct")
            damage.append(row)
        changed, same = {}, []
        for k, r in res.get("defence", {}).items():
            if r.get("change") or k in ALWAYS_SHOW:
                changed[_LABEL.get(k, k)] = fmt_row(r)
            else:
                same.append(_LABEL.get(k, k))
        out = {"damage": damage, "defence_and_attributes": changed, "unchanged": same}
        if res.get("warnings"):
            out["warnings"] = res["warnings"]
        return out

    def _approximate(self, slot: str, text: str, info: Dict[str, Any]) -> Dict[str, Any]:
        m, prof = self._scorer(), self.trade.profile()
        if m is None or not isinstance(prof, dict):
            return {}
        try:
            it = m.parse_trade_json(info["listing"])[0] if info.get("listing") else m.parse_item_text(text)
            r = m.evaluate_in_slot(prof["p"], it, slot, prof["weights"], prof.get("bench"))
        except Exception as e:      # never fail the tool over the fallback
            return {"approximate_error": str(e)}
        return {"approximate": {"score": round(r.score, 1), "fails": r.fails,
                                "reasons": [c.text for c in sorted(r.contribs, key=lambda c: -abs(c.pts))][:8],
                                "notes": r.notes}}

    # ------------------------------------------------------------------ plans
    def plan_numbers(self, changes: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        """PoB before/after for every item change of a plan together (runes and stat tweaks aren't applied)."""
        m, p = self._scorer(), self._profile()
        if not self.engine.available:
            return {"available": False, "note": f"approximate numbers only: {self.engine.missing()}"}
        items, skipped, sets = [], [], set()
        for c in changes:
            if not isinstance(c, dict) or not c.get("slot"):
                if isinstance(c, dict):
                    skipped.append(c.get("label") or "stat tweak")
                continue
            if "rune_add" in c or "rune_remove" in c:
                skipped.append(c.get("label") or f"{c['slot']} rune")
                continue
            slot = m.plan_slot(c["slot"]) if m is not None else c["slot"]
            it = c.get("item")
            if it is None:
                items.append((slot, None))
            else:
                items.append((slot, it if isinstance(it, str) else trade_item_to_pob_text(it)))
            ws = m.slot_weapon_set(slot) if m is not None else None
            if ws:
                sets.add(ws)
        if not items:
            return {"available": True, "note": "no item changes to calculate"}
        out: Dict[str, Any] = {"available": True}
        try:
            with self._lock:
                xml = self.build_xml()
                main = self.engine.compare(xml, items, [None], None)
                out["main_skill"] = self._format_compare(main, None)
                base_set = p.computed_weapon_set if p is not None else 1
                for ws in sorted(sets - {base_set}):
                    sk, _ = self.relevant_skills(f"Weapon 1{' Swap' if ws == 2 else ' Set 3' if ws == 3 else ''}")
                    r = self.engine.compare(xml, items, sk, ws)
                    out[f"weapon_set_{ws}"] = self._format_compare(r, ws)
            out["engine"] = f"Path of Building {self.engine.version or ''} (headless, exact)".replace("  ", " ")
        except (PobEngineError, ValueError) as e:
            return {"available": False, "note": f"Path of Building couldn't calculate this plan ({e}); use the "
                                                f"approximate numbers and don't quote DPS/EHP."}
        if skipped:
            out["not_in_pob_numbers"] = skipped
        return out

    # ------------------------------------------------------------------ weights for "best for my build"
    def weapon_weights(self, slot: str, tests: Dict[str, float]) -> Optional[Dict[str, Any]]:
        """What Path of Building's "Find better item" does: put +v of each stat on the weapon you have in `slot`
        and measure the DPS change of the skills that use that weapon set. tests = {stat key: v (typical roll)}.

        Returns {"pct": {key: average DPS % change for +v}, "skills": [...], "base_dps": {...}, "seconds"} or
        None when PoB can't run (no engine, no build, empty slot, an item PoB can't read). Cached per build."""
        m, p = self._scorer(), self._profile()
        if m is None or p is None or not self.engine.available or m.slot_weapon_set(slot) is None:
            return None
        keys = sorted(k for k in tests if k in WEAPON_TEST_LINES)
        try:
            xml = self.build_xml()
        except PobEngineError:
            return None
        ck = (self.engine.build_key(xml), slot, tuple((k, tests[k]) for k in keys))
        if ck in self._weights_cache:
            return self._weights_cache[ck]
        # the weapon as it is in the PoB build (account sync may have replaced the profile's items)
        it = m.Profile(xml).slots.get(slot)
        base_text = pob_item_text(getattr(it, "raw", "") if it else "")
        if not base_text or not keys:
            return None
        skills, ws = self.relevant_skills(slot)
        skills = [s for s in skills if s][:CALIBRATION_SKILLS] or [None]
        t0 = time.monotonic()
        pct: Dict[str, List[float]] = {k: [] for k in keys}
        base_dps: Dict[str, float] = {}
        try:
            with self._lock:
                for sk in skills:
                    b = self.engine.calc_with_item(xml, slot, base_text, sk, ws)["output"].get("CombinedDPS")
                    if not b or b <= 0:
                        continue
                    base_dps[sk or "main skill"] = b
                    for k in keys:
                        if time.monotonic() - t0 > CALIBRATION_BUDGET_S:
                            raise PobEngineError("Path of Building is too slow for weights right now")
                        a = self.engine.calc_with_item(xml, slot, base_text + "\n" + WEAPON_TEST_LINES[k](tests[k]),
                                                       sk, ws)["output"].get("CombinedDPS")
                        if a is not None:
                            pct[k].append((a - b) / b * 100.0)
        except (PobEngineError, ValueError) as e:
            applog.log.info("PoB weights fell back to the scorer: %s", e)
            return None
        if not base_dps:
            return None
        out = {"pct": {k: round(sum(v) / len(v), 3) for k, v in pct.items() if v},
               "skills": list(base_dps), "base_dps": base_dps, "seconds": round(time.monotonic() - t0, 2),
               "weapon_set": ws, "item": it.label}
        self._weights_cache[ck] = out
        return out

    # ------------------------------------------------------------------ listings (opt-in)
    def listing_dps(self, listing_id: str, slot: Optional[str] = None) -> Dict[str, Any]:
        """PoB DPS change of one weapon listing from this session, for its slot's relevant skill."""
        got = self.trade._listing_cache.get(str(listing_id))
        if not got:
            return {"error": "listing not in this session"}
        listing, row = got
        slot = slot or row.get("scored_slot")
        m = self._scorer()
        if not slot or m is None or m.slot_weapon_set(slot) is None:
            return {"error": "only weapon listings get a PoB DPS check"}
        r = self.compare_item(slot, listing_id=listing_id)
        if r.get("engine", "").startswith("approximate"):
            return {"error": r.get("pob_unavailable")}
        d = (r.get("damage") or [{}])[0]
        return {"skill": d.get("skill"), "dps": d.get("DPS (combined)"), "dps_change_pct": d.get("dps_change_pct"),
                "slot": slot}

    def annotate_rows(self, rows: List[Dict[str, Any]], limit: int = 5) -> None:
        """Adds row["pob"] = listing_dps(...) to the first `limit` weapon rows (in place)."""
        m = self._scorer()
        n = 0
        for r in rows:
            if n >= limit:
                break
            slot = r.get("scored_slot")
            if not slot or m is None or m.slot_weapon_set(slot) is None or not r.get("listing_id"):
                continue
            r["pob"] = self.listing_dps(r["listing_id"], slot)
            n += 1
