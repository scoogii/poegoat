"""Thin adapter over the scorer agent's ../scorer/scorer.py.

INTERFACE THIS APP EXPECTS (if scorer.py ever exposes it directly, it's used as-is):

    build_profile(pob: str) -> Any
        pob = PoB code, PoB XML, or a path. Returns an opaque profile object.
    score_listing(profile, listing_json: dict, slot: str | None = None) -> dict
        listing_json = ONE element of api/trade2/fetch `result` ({id, listing, item}).
        slot = PoB slot name ("Ring 1", "Amulet", "Weapon 1", ...) or None to let it choose.
        Returns at least {"score": float 0-10, "reasons": [str, ...]}; optional keys:
        "verdict", "summary", "fails", "fixes", "slot", "price_ex", "explain".

Resolution order (mode):
  "native"   scorer.build_profile + scorer.score_listing exist  -> call them.
  "internal" scorer.py as of 2026-12-20 (Profile, derive_weights, Benchmark, parse_trade_json,
             best_evaluation, explain)                           -> wrapped here.
  "stub"     scorer missing / broken                             -> score=None, results sorted by price.
"""
from __future__ import annotations

import statistics
import hashlib
import importlib
import os
import sys
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ScoreResult:
    score: Optional[float]                 # 0-10, None = not scored
    reasons: List[str] = field(default_factory=list)
    verdict: str = ""
    summary: str = ""
    fails: List[str] = field(default_factory=list)
    fixes: List[str] = field(default_factory=list)
    slot: Optional[str] = None
    price_ex: Optional[float] = None
    explain: str = ""
    replaces: Optional[str] = None         # "Ring 2: Cataclysm Grasp (Lazuli Ring)": what it was scored against

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _candidate_dirs() -> List[Path]:
    here = Path(__file__).resolve()
    dirs = []
    if os.environ.get("TRADEFINDER_SCORER_DIR"):
        dirs.append(Path(os.environ["TRADEFINDER_SCORER_DIR"]))
    dirs += [here.parents[3] / "scorer",        # tradefinder/scorer (source checkout)
             here.parents[2] / "scorer"]        # app/scorer (copied next to the app)
    if getattr(sys, "_MEIPASS", None):
        dirs.append(Path(sys._MEIPASS))          # PyInstaller bundle (scorer.py added as module)
    return dirs


class ScorerAdapter:
    def __init__(self, module: Any = None):
        self.mod = module
        self.mode = "stub"
        self.error = ""
        self._profiles: Dict[str, Any] = {}
        if module is None:
            self._load()
        else:
            self._detect()

    # ------------------------------------------------------------------ loading
    def _load(self) -> None:
        for d in _candidate_dirs():
            if (d / "scorer.py").exists() and str(d) not in sys.path:
                sys.path.insert(0, str(d))
        try:
            self.mod = importlib.import_module("scorer")
        except Exception as e:  # missing, or a syntax error while the other agent is mid-edit
            self.mod, self.error = None, f"scorer.py could not be imported: {e}"
            return
        self._detect()

    def _detect(self) -> None:
        m = self.mod
        if callable(getattr(m, "build_profile", None)) and callable(getattr(m, "score_listing", None)):
            self.mode = "native"
        elif all(callable(getattr(m, n, None)) for n in
                 ("Profile", "derive_weights", "parse_trade_json", "best_evaluation", "load_pob_xml")):
            self.mode = "internal"
        else:
            self.mode, self.error = "stub", "scorer.py has neither score_listing() nor the expected internals"

    @property
    def available(self) -> bool:
        return self.mode != "stub"

    def status(self) -> Dict[str, Any]:
        return {"mode": self.mode, "available": self.available, "error": self.error,
                "path": getattr(self.mod, "__file__", None)}

    # ------------------------------------------------------------------ currency
    def set_rate(self, currency: str, to_exalted: float) -> None:
        cfg = getattr(self.mod, "CONFIG", None)
        if isinstance(cfg, dict) and isinstance(cfg.get("currency_to_exalted"), dict):
            cfg["currency_to_exalted"][currency] = float(to_exalted)

    def price_in_ex(self, amount: Optional[float], currency: Optional[str], fallback: Dict[str, float]) -> Optional[float]:
        if amount is None or not currency:
            return None
        cur = currency.lower()
        aliases = getattr(self.mod, "CURRENCY_ALIASES", {}) or {}
        cur = aliases.get(cur, cur)
        rates = dict(fallback)
        cfg = getattr(self.mod, "CONFIG", None)
        if isinstance(cfg, dict):
            rates.update(cfg.get("currency_to_exalted") or {})
        rates.update(fallback)   # user's settings win
        r = rates.get(cur)
        return None if r is None else float(amount) * r

    def mod_parser(self):
        """Returns parse(lines) -> {scorer_stat: value} using the scorer's mod rules, or None."""
        fn = getattr(self.mod, "parse_mod_lines", None) if self.mod is not None else None
        if not callable(fn):
            return None
        return lambda lines: fn(list(lines))[0]

    # ------------------------------------------------------------------ profile
    def build_profile(self, pob: str) -> Any:
        key = hashlib.sha1(pob.encode()).hexdigest()
        if key in self._profiles:
            return self._profiles[key]
        if self.mode == "native":
            prof = self.mod.build_profile(pob)
        elif self.mode == "internal":
            m = self.mod
            xml = m.load_pob_xml(pob)
            p = m.Profile(xml, name="you")
            weights, notes = m.derive_weights(p)
            bench = None
            try:
                refs = m.load_ref_profiles([], use_store=True)
                bench = m.Benchmark(p, refs)
            except Exception:
                bench = None   # benchmark is a bonus; scoring works without it
            prof = {"p": p, "weights": weights, "notes": notes, "bench": bench}
        else:
            prof = None
        self._profiles[key] = prof
        return prof

    def describe_profile(self, profile: Any) -> Optional[str]:
        try:
            if self.mode == "internal" and profile:
                return profile["p"].archetype()
            if self.mode == "native" and hasattr(profile, "archetype"):
                return profile.archetype()
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------ scoring
    def score_listing(self, profile: Any, listing_json: Dict[str, Any], slot: Optional[str] = None) -> ScoreResult:
        if self.mode == "stub" or profile is None:
            why = self.error or "no build loaded"
            return ScoreResult(None, [f"Not scored ({why}). Results are sorted by price."])
        try:
            if self.mode == "native":
                return self._from_native(self.mod.score_listing(profile, listing_json, slot))
            return self._score_internal(profile, listing_json, slot)
        except Exception as e:
            return ScoreResult(None, [f"Scorer error: {e}"], explain=traceback.format_exc(limit=3))

    @staticmethod
    def _from_native(d: Dict[str, Any]) -> ScoreResult:
        fields = ScoreResult.__dataclass_fields__
        sr = ScoreResult(score=d.get("score"), **{k: v for k, v in d.items() if k in fields and k != "score"})
        if sr.score is not None:
            sr.score = max(0.0, min(10.0, float(sr.score)))
        return sr

    def _score_internal(self, prof: Dict[str, Any], listing_json: Dict[str, Any], slot: Optional[str]) -> ScoreResult:
        m = self.mod
        items = m.parse_trade_json(listing_json)
        if not items:
            return ScoreResult(None, ["Listing has no item data"])
        it = items[0]
        res = m.best_evaluation(prof["p"], it, slot, prof["weights"], prof["bench"])
        if res is None:
            return ScoreResult(None, [f"The scorer can't rate this item type yet ({it.base or '?'}); "
                                      "sorted by price instead."])
        reasons = [f"{c.text} → {c.score:+.2f}" for c in sorted(res.contribs, key=lambda c: -abs(c.pts))]
        if res.old is not None:
            reasons.insert(0, f"Compared with your {res.slot}: {res.old.label}")
        else:
            reasons.insert(0, f"Your {res.slot} slot is empty in the PoB build")
        reasons += [f"FAIL: {f}" for f in res.fails] + [f"Fix: {f}" for f in res.fixes]
        reasons += [f"Note: {n}" for n in res.notes]
        if it.unparsed:
            reasons.append("Not scored: " + "; ".join(it.unparsed[:4]) + (" …" if len(it.unparsed) > 4 else ""))
        if res.fails:
            verdict = "hard fail"
        else:
            verdict = ("clear upgrade" if res.score >= 7 else "upgrade" if res.score >= 5.75 else
                       "sidegrade" if res.score >= 4.25 else "downgrade")
        summary = ("FAIL: " + "; ".join(res.fails)) if res.fails else ", ".join(res.short[:5])
        try:
            explain = m.explain(res)
        except Exception:
            explain = ""
        out = ScoreResult(round(float(res.score), 1), reasons, verdict, summary, list(res.fails), list(res.fixes),
                          res.slot, res.price_ex, explain)
        out.replaces = f"{res.slot}: {res.old.label}" if res.old is not None else f"{res.slot} (empty)"
        return out


# ============================================================================
# Character page / sync helpers (internal mode only; native mode may add equivalents later)
# ============================================================================
import copy as _copy
import shutil as _shutil

OVERVIEW_STATS = [
    # key, label, unit, benchmark key (scorer BENCH_STATS) or None
    ("Life", "Life", "", "Life"), ("EnergyShield", "Energy Shield", "", "EnergyShield"),
    ("Mana", "Mana", "", "Mana"), ("TotalEHP", "Effective HP", "", "TotalEHP"),
    ("PhysicalMaximumHitTaken", "Max phys hit", "", "PhysicalMaximumHitTaken"),
    ("Armour", "Armour", "", "Armour"), ("CombinedDPS", "Combined DPS", "", "CombinedDPS"),
    ("FireResist", "Fire res", "%", "FireResist"), ("ColdResist", "Cold res", "%", "ColdResist"),
    ("LightningResist", "Lightning res", "%", "LightningResist"), ("ChaosResist", "Chaos res", "%", "ChaosResist"),
    ("Str", "Strength", "", "Str"), ("Dex", "Dexterity", "", "Dex"), ("Int", "Intelligence", "", "Int"),
    ("Spirit", "Spirit", "", "Spirit"),
]
COMPUTED_FROM_POB = {"Life", "EnergyShield", "Mana", "TotalEHP", "PhysicalMaximumHitTaken", "Armour", "CombinedDPS",
                     "FireResist", "ColdResist", "LightningResist", "ChaosResist", "Str", "Dex", "Int", "Spirit"}


def _blockers(p) -> List[Dict[str, str]]:
    s = p.s
    out = []
    for k, label in (("FireResist", "Fire"), ("ColdResist", "Cold"), ("LightningResist", "Lightning")):
        if k in p.stats and s(k) < 75:
            out.append({"id": "ele_res_uncapped", "level": "bad", "text": f"{label} res {s(k):.0f}% — below the 75% cap"})
    if "ChaosResist" in p.stats and s("ChaosResist") < 0:
        out.append({"id": "chaos_res_low", "level": "bad", "text": f"Chaos res {s('ChaosResist'):.0f}% (negative)"})
    elif "ChaosResist" in p.stats and s("ChaosResist") < 30:
        out.append({"id": "chaos_res_low", "level": "warn", "text": f"Chaos res {s('ChaosResist'):.0f}% — aim for 30%+ in endgame"})
    short = [f"{a} {s(a):.0f}/{s('Req' + a):.0f}" for a in ("Str", "Dex", "Int") if s("Req" + a) > s(a)]
    if short:
        out.append({"id": "attr_short", "level": "bad", "text": "Attributes below requirements: " + ", ".join(short)})
    if "SpiritUnreserved" in p.stats and s("SpiritUnreserved") < 0:
        bonus = getattr(p, "spirit_bonus", None) or 0
        out.append({"id": "spirit_over", "level": "bad",
                    "text": f"Spirit over-reserved by {-s('SpiritUnreserved'):.0f}"
                            + (f" (incl. +{bonus:.0f} quest Spirit)" if bonus else ""),
                    "hint": "Spirit looks wrong? PoB exports often miss quest Spirit. Check "
                            "\"Quest Spirit (added to PoB)\" in Settings.",
                    "action": "settings:s-quest-spirit"})
    if s("ManaPerSecondCost") > 0 and s("ManaPerSecondCost") > s("ManaRegenRecovery") + s("ManaLeechRate", 0):
        out.append({"id": "mana_sustain", "level": "warn",
                    "text": f"Mana cost {s('ManaPerSecondCost'):.0f}/s vs regen {s('ManaRegenRecovery'):.0f}/s"})
    return out


def _configure_refs(self, refs_dir: Path, seed_from: Optional[Path] = None) -> None:
    """Point scorer's reference-build store at the app data folder (writable inside an exe)."""
    if self.mode != "internal" or not hasattr(self.mod, "REFS_DIR"):
        return
    refs_dir = Path(refs_dir)
    refs_dir.mkdir(parents=True, exist_ok=True)
    # Seeding is opt-in: scorer/refs holds the developer's own reference builds, which must not
    # become every player's defaults. Tests and the demo pass seed_from explicitly;
    # POEGOAT_SEED_REFS=1 restores the old behaviour for a source checkout.
    if seed_from is None and os.environ.get("POEGOAT_SEED_REFS") != "1":
        self.mod.REFS_DIR = str(refs_dir)
        return
    seed = Path(seed_from) if seed_from else Path(self.mod.REFS_DIR)
    if seed.is_dir() and seed.resolve() != refs_dir.resolve() and not any(refs_dir.glob("*.xml")):
        for f in seed.iterdir():
            if f.suffix in (".xml", ".json"):
                _shutil.copy2(f, refs_dir / f.name)
    self.mod.REFS_DIR = str(refs_dir)


def _overlay_items(self, profile: Any, items_by_slot: Dict[str, Dict[str, Any]]) -> Any:
    """New profile whose gear comes from account item JSON; computed stats stay from the PoB import."""
    if self.mode != "internal" or not profile:
        return profile
    p = _copy.copy(profile["p"])
    p.slots = dict(p.slots)
    for slot, js in items_by_slot.items():
        items = self.mod.parse_trade_json({"item": js})
        if items:
            it = items[0]
            if not it.category:
                it.category = self.mod.SLOT_TO_CATEGORY.get(slot)
            p.slots[slot] = it
    return {**profile, "p": p}


def _ref_median(bench: Any, key: Optional[str]) -> Optional[float]:
    """Median of the used reference builds for any PoB stat, not only the scorer's BENCH_STATS
    (those also drive scoring, so display-only stats are computed here instead of added there)."""
    if not bench or not key:
        return None
    med = bench.median(key)
    if med is None:
        vals = [r.s(key) for r in getattr(bench, "refs", []) if key in r.stats]
        med = statistics.median(vals) if vals else None
    return med


def _overview(self, profile: Any) -> Dict[str, Any]:
    if self.mode != "internal" or not profile:
        return {"available": False, "error": self.error or "No build loaded"}
    m, p, bench = self.mod, profile["p"], profile.get("bench")
    stats = []
    for key, label, unit, bkey in OVERVIEW_STATS:
        if key == "Armour":
            val = getattr(p, "defence_total", p.s("Armour"))
        else:
            val = p.s(key) if key in p.stats else None
        med = _ref_median(bench, bkey)
        row = {"key": key, "label": label, "unit": unit, "value": val, "bench": med}
        if key in ("Str", "Dex", "Int"):
            row["req"] = p.s("Req" + key) or None
        if key == "Spirit":
            row["unreserved"] = p.s("SpiritUnreserved") if "SpiritUnreserved" in p.stats else None
            row["bonus"] = getattr(p, "spirit_bonus", None) or 0
        if key.endswith("Resist") and key != "ChaosResist":
            row["overcap"] = p.s(key + "OverCap") or 0
        stats.append(row)
    needs = []
    for slot in m.GEAR_SLOTS:
        try:
            lines, _q = m.slot_needs(p, slot, bench)
        except Exception as e:
            lines = [f"(could not compute: {e})"]
        it = p.slots.get(slot)
        needs.append({"slot": slot, "current": it.label if it else None,
                      "current_summary": it.summary(6) if it else "", "lines": lines})
    refs = []
    if bench:
        for r, sim in bench.all_refs:
            refs.append({"name": r.name, "archetype": r.archetype(), "similarity": round(sim, 2),
                         "used": r in bench.refs})
    return {"available": True, "archetype": p.archetype(), "class": p.cls, "ascendancy": p.ascendancy,
            "level": p.level, "main_skills": p.main_skills(), "stats": stats, "needs": needs,
            "blockers": _blockers(p), "refs": refs, "weights_notes": profile.get("notes", [])}


def _add_reference(self, code_or_xml: str, name: Optional[str] = None) -> str:
    if self.mode != "internal":
        raise RuntimeError("Reference builds need the scorer")
    xml = self.mod.load_pob_xml(code_or_xml)
    nm = self.mod.save_ref(xml, name)
    self._profiles.clear()          # benchmarks change -> rebuild profiles
    return nm


def _remove_reference(self, name: str) -> bool:
    if self.mode != "internal":
        return False
    base = Path(self.mod.REFS_DIR)
    removed = False
    for ext in (".xml", ".meta.json"):
        f = base / (Path(name).name + ext)
        if f.exists():
            f.unlink()
            removed = True
    self._profiles.clear()
    return removed


def _snapshot(self, profile: Any) -> Dict[str, Any]:
    if self.mode != "internal" or not profile:
        return {}
    p = profile["p"]
    return {"class": p.cls, "ascendancy": p.ascendancy, "level": p.level, "archetype": p.archetype(),
            "stats": dict(p.stats), "items": {s: {"label": it.label, "stats": it.stats} for s, it in p.slots.items()}}


def _with_spirit_bonus(self, profile: Any, bonus: float) -> Any:
    """Profile with quest Spirit added (Settings → "Quest Spirit (added to PoB)"). Applied before
    blockers and scoring, so the scorer's spirit hard-fail uses the adjusted value."""
    if self.mode != "internal" or not profile:
        return profile
    fn = getattr(self.mod, "apply_spirit_bonus", None)
    if callable(fn):
        return {**profile, "p": fn(profile["p"], float(bonus or 0))}
    cfg = getattr(self.mod, "CONFIG", None)            # older scorer.py: global setting only
    if isinstance(cfg, dict):
        cfg["spirit_not_in_pob"] = float(bonus or 0)
    return profile


def _simulate_plan(self, profile: Any, changes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """scorer.simulate_plan on the full character (quest Spirit already applied to the profile)."""
    if self.mode != "internal" or not profile or not callable(getattr(self.mod, "simulate_plan", None)):
        raise RuntimeError("The plan simulator needs the scorer and a build (paste a PoB code first)")
    return self.mod.simulate_plan(profile["p"], changes, profile.get("weights"), profile.get("bench"))


# Trade Finder slot picker: chip key, label, scorer slot
PICKER_SLOTS = [("helmet", "Helmet", "Helmet"), ("body", "Body", "Body Armour"), ("gloves", "Gloves", "Gloves"),
                ("boots", "Boots", "Boots"), ("belt", "Belt", "Belt"), ("amulet", "Amulet", "Amulet"),
                ("ring1", "Ring 1", "Ring 1"), ("ring2", "Ring 2", "Ring 2"), ("weapon", "Weapon", "Weapon 1"),
                ("offhand", "Offhand", "Weapon 2"), ("weapon2", "Weapon set 2", "Weapon 1 Swap")]
_FIXED_TRADE_SLOT = {"Helmet": "helmet", "Body Armour": "body", "Gloves": "gloves", "Boots": "boots", "Belt": "belt",
                     "Amulet": "amulet", "Ring 1": "ring", "Ring 2": "ring"}
_CATEGORY_TRADE_SLOT = {"Crossbow": "crossbow", "Bow": "bow", "Quarterstaff": "warstaff", "Two Hand Mace": "twomace",
                        "One Hand Mace": "onemace", "Spear": "spear", "Sceptre": "sceptre", "Staff": "staff",
                        "Wand": "wand", "Talisman": "talisman", "Focus": "focus", "Buckler": "buckler",
                        "Quiver": "quiver", "Shield": "buckler"}
TWO_HANDED = {"Crossbow", "Quarterstaff", "Two Hand Mace", "Staff", "Talisman"}
# scorer stat key -> Trade Finder stat key (stats the Trade Finder can't search are dropped)
_STAT_TO_TRADE = {"light_res": "lightning_res", "ele_res": "total_ele_res", "stun_flat": "stun_threshold"}
MAX_NICE = 2          # nice-to-have chips per slot (chaos res first, then the biggest attribute gap)


def _slot_picker(self, profile: Any, trade_stat_keys) -> List[Dict[str, Any]]:
    """One entry per gear chip: current item, a badge, and the stats to prefill with a 'why' each."""
    if self.mode != "internal" or not profile:
        return []
    m, p, bench = self.mod, profile["p"], profile.get("bench")
    weapon = p.slots.get("Weapon 1")
    wcat = getattr(weapon, "category", None) or m.SLOT_TO_CATEGORY.get("Weapon 1")
    out = []
    for key, label, sslot in PICKER_SLOTS:
        it = p.slots.get(sslot)
        if sslot == "Weapon 1 Swap" and it is None:
            continue                                     # no weapon set 2 in this build
        chip: Dict[str, Any] = {"key": key, "label": label, "scorer_slot": sslot, "current": it.label if it else None,
                                "badge": None, "disabled": None, "prefill": [], "trade_slot": _FIXED_TRADE_SLOT.get(sslot)}
        if sslot == "Weapon 1":
            chip["trade_slot"] = _CATEGORY_TRADE_SLOT.get(wcat or "", "crossbow")
        elif sslot == "Weapon 1 Swap":
            # weapon set 2: same trade categories, scored against the swap weapon (request target_slot)
            chip["trade_slot"] = _CATEGORY_TRADE_SLOT.get(getattr(it, "category", None) or "", "crossbow")
            chip["target_slot"] = sslot
            kind = m.weapon_kind(it) if hasattr(m, "weapon_kind") else None
            if kind == "Cannon":
                chip["base_type"] = it.base         # e.g. Trarthan Cannon: the search should filter on it
            chip["skills"] = p.set_skills(2) if hasattr(p, "set_skills") else []
        elif sslot == "Weapon 2":
            ocat = getattr(it, "category", None) if it else None
            if ocat:
                chip["trade_slot"] = _CATEGORY_TRADE_SLOT.get(ocat, "focus")
            elif wcat == "Bow":
                chip["trade_slot"] = "quiver"
            elif wcat in TWO_HANDED:
                chip["disabled"] = f"Your {wcat.lower()} is two-handed: there's no offhand to fill."
            else:
                chip["trade_slot"] = "focus"
        if sslot in m.GEAR_SLOTS and hasattr(m, "slot_needs_detail"):
            try:
                lines, _q, pre = m.slot_needs_detail(p, sslot, bench)
            except Exception as e:                       # never break the page over one slot
                lines, pre = [f"(could not compute: {e})"], []
            seen, nice = set(), []
            for x in pre:
                k = _STAT_TO_TRADE.get(x["stat"], x["stat"])
                if k not in trade_stat_keys or k in seen:
                    continue
                seen.add(k)
                e = {"key": k, "min": x["min"], "optional": x["group"] != "and", "why": x["why"]}
                (nice if e["optional"] else chip["prefill"]).append(e)
            nice.sort(key=lambda e: (e["key"] != "chaos_res", e["key"] != "grenade_proj", -(e["min"] or 0)))
            chip["prefill"] += nice[:MAX_NICE]
            chip["lines"] = lines
        res_hold = [x for x in chip["prefill"] if x["key"].endswith("_res") and not x["optional"]
                    and "no spare res" in x["why"]]
        up = next((x for x in chip["prefill"] if x["key"] == "life" and x["why"].startswith("similar builds")), None)
        if chip["disabled"]:
            pass
        elif it is None:
            chip["badge"] = {"kind": "empty", "text": "empty", "title": "Nothing equipped here: anything helps."}
        elif up:
            chip["badge"] = {"kind": "up", "text": "↑", "title": up["why"][0].upper() + up["why"][1:]}
        elif res_hold:
            names = ", ".join(x["key"].replace("_res", "") for x in res_hold)
            chip["badge"] = {"kind": "res", "text": "res", "title": f"Holds your {names} res cap: a replacement must "
                                                                    "keep it (the search does)."}
        out.append(chip)
    return out


def _res_needs(self, profile: Any, slot: str) -> Dict[str, Dict[str, Any]]:
    """{trade stat key: {min, why}} of the resistances a replacement for `slot` must carry to keep every cap."""
    if self.mode != "internal" or not profile or not hasattr(self.mod, "slot_needs_detail"):
        return {}
    if slot not in self.mod.GEAR_SLOTS:
        return {}
    _l, _q, pre = self.mod.slot_needs_detail(profile["p"], slot, profile.get("bench"))
    out = {}
    for x in pre:
        k = _STAT_TO_TRADE.get(x["stat"], x["stat"])
        if x["group"] == "and" and k in ("fire_res", "cold_res", "lightning_res"):
            out[k] = {"min": x["min"], "why": x["why"]}
    return out


def _character_sheet(self, profile: Any, section: str = "all") -> Optional[Dict[str, Any]]:
    """scorer.character_sheet() of the loaded build (None without the scorer)."""
    if self.mode != "internal" or not profile or not callable(getattr(self.mod, "character_sheet", None)):
        return None
    return self.mod.character_sheet(profile["p"], section)


def _character_sheet_text(self, profile: Any, section: str = "all", compact: bool = False) -> Optional[str]:
    sh = _character_sheet(self, profile, "all" if compact else section)
    if sh is None:
        return None
    return self.mod.character_sheet_compact(sh) if compact else self.mod.character_sheet_text(sh, section)


ScorerAdapter.character_sheet = _character_sheet
ScorerAdapter.character_sheet_text = _character_sheet_text
ScorerAdapter.res_needs = _res_needs
ScorerAdapter.slot_picker = _slot_picker
ScorerAdapter.simulate_plan = _simulate_plan
ScorerAdapter.with_spirit_bonus = _with_spirit_bonus
ScorerAdapter.configure_refs = _configure_refs
ScorerAdapter.overlay_items = _overlay_items
ScorerAdapter.overview = _overview
ScorerAdapter.add_reference = _add_reference
ScorerAdapter.remove_reference = _remove_reference
ScorerAdapter.snapshot = _snapshot
