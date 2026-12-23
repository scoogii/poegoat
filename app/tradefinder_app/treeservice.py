"""Passive tree features (v0.4.6) on the player's build: the tree summary, diffs against other builds, the
respec simulator (Path of Building's engine), path finding and "what should I copy from this build?".

Every number about DPS/EHP comes from PoB (pob_engine.compare_tree); connectivity and points from
passives.Tree. Used by Ask Claude's tools (assistant/tools.py) and the UI (ui/api.py).
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import applog, pob
from .builddiff import build_diff
from .passives import Spec, Tree, TreeError, node_ids, parse_spec, refund_cost
from .pob_engine import PobEngineError

GOALS = ("ehp", "dps", "balanced")
# Utility of a change: weight on EHP % change and on the average DPS % change of the build's damage skills
GOAL_WEIGHTS = {"ehp": (1.0, 0.35), "dps": (0.25, 1.0), "balanced": (1.0, 1.0)}
MAX_REMOVABLE = 25            # removal candidates measured in PoB per build (2 calcs each, ~0.12 s per calc)
MAX_CANDIDATES = 12           # clusters to add, measured per suggestion run
MAX_SUGGESTIONS = 4
NEARBY_POINTS = 5             # without a reference build: notables at most this many points away
MAX_SKILLS = 3
DAMAGE_WORDS = re.compile(r"damage|ignite|grenade|cooldown|area|penetrat|projectile|attack speed|critical|"
                          r"flammability|ailment|bleed|poison|heat|accuracy", re.I)
DEFENCE_WORDS = re.compile(r"armour|life|evasion|resist|regenerat|block|energy shield|max(imum)? hit|recoup|"
                           r"stun|flask|guard|deflect", re.I)


def _pct(row: Optional[Dict[str, Any]]) -> float:
    if not row:
        return 0.0
    if row.get("pct") is not None:
        return float(row["pct"])
    b, a = row.get("before"), row.get("after")
    if b in (None, 0) or a is None:
        return 0.0
    return (a - b) / abs(b) * 100.0


def _fmt(v: Optional[float]) -> str:
    if v is None:
        return "?"
    return f"{v:,.0f}" if abs(v) >= 100 else f"{v:,.1f}".rstrip("0").rstrip(".")


def fmt_change(row: Dict[str, Any]) -> str:
    s = f"{_fmt(row.get('before'))} → {_fmt(row.get('after'))}"
    p = row.get("pct")
    if p is not None:
        s += f" ({p:+.1f}%)"
    elif row.get("change"):
        s += f" ({row['change']:+g})"
    return s


ATTRS = ("str", "dex", "int")
ATTR_STEP = 5                 # one attribute passive: +5


class TreeService:
    def __init__(self, trade: Any, pob_service: Any):
        self.trade = trade
        self.pob = pob_service
        self._tree: Optional[Tree] = None
        self._lock = threading.RLock()
        self._values: Dict[Tuple[Any, ...], Dict[str, Any]] = {}     # (build hash, kind, nodes) -> measured value
        self._suggest_cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    # ------------------------------------------------------------------ inputs
    @property
    def mod(self):
        return getattr(self.trade.scorer, "mod", None)

    @property
    def tree(self) -> Tree:
        if self._tree is None:
            self._tree = Tree.from_scorer(self.mod)
        return self._tree

    def my_xml(self) -> str:
        b = self.trade.storage.active_build()
        if not b:
            raise TreeError("no build loaded: paste your PoB code first (Sync character → Paste new PoB code)")
        return pob.decode(b["code"])

    def references(self) -> List[Dict[str, Any]]:
        """Reference builds the player added (Character → Reference builds) and saved snapshots with a build."""
        out = []
        d = Path(getattr(self.mod, "REFS_DIR", "") or "")
        if d.is_dir():
            for f in sorted(d.glob("*.xml")):
                out.append({"id": f"ref:{f.stem}", "kind": "reference", "label": f.stem})
        for s in self.trade.storage.snapshots(50):
            if s.get("has_code"):
                out.append({"id": f"snapshot:{s['id']}", "kind": "snapshot", "created_at": s["created_at"],
                            "label": f"Snapshot {s['id']}: L{s.get('level') or '?'} {s.get('archetype') or ''}".strip(),
                            "level": s.get("level"), "source": s.get("source")})
        return out

    def load_build(self, ref: Any) -> Tuple[str, str]:
        """(xml, label) for "me", "ref:<name>", "snapshot:<id>", or a pasted PoB code / XML."""
        r = str(ref or "").strip()
        if not r or r.lower() in ("me", "mine", "current", "now"):
            return self.my_xml(), "You (now)"
        if r.startswith("ref:"):
            name = Path(r[4:].strip()).name
            f = Path(getattr(self.mod, "REFS_DIR", "") or "") / (name + ".xml")
            if not f.is_file():
                names = [x["label"] for x in self.references() if x["kind"] == "reference"]
                raise TreeError(f"no reference build named {name!r}" + (f"; you have: {', '.join(names)}" if names else
                                                                        "; add some under Character → Reference builds"))
            return f.read_text(encoding="utf-8"), f"Reference {name}"
        if r.startswith("paste:"):
            code = (getattr(self, "pastes", None) or {}).get(r)
            if not code:
                raise TreeError(f"no pasted build {r} in this chat; ask the user to paste the PoB code again")
            try:
                return pob.decode(code), "Pasted build"
            except pob.PobError as e:
                raise TreeError(f"couldn't read that pasted build: {e}") from None
        if r.startswith("snapshot:"):
            sid = r.split(":", 1)[1].strip()
            if not sid.isdigit():
                raise TreeError("snapshot ids are numbers, e.g. snapshot:3")
            snap = self.trade.storage.snapshot(int(sid))
            if not snap:
                raise TreeError(f"no snapshot {sid}")
            if not snap.get("code"):
                raise TreeError(f"snapshot {sid} was saved before v0.4.6 and has no build to compare")
            when = time.strftime("%d %b", time.localtime(snap["created_at"])).lstrip("0")
            return pob.decode(snap["code"]), f"Snapshot {when} (L{snap.get('level') or '?'})"
        try:
            xml = pob.decode(r)
        except pob.PobError as e:
            raise TreeError(f"couldn't read that build: {e}") from None
        return xml, "Pasted build"

    def _spec(self, xml: str) -> Spec:
        return parse_spec(xml)

    def _key(self, xml: str) -> str:
        return hashlib.sha1(xml.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------ summary (get_tree, Passive tree tab)
    def summary(self, xml: Optional[str] = None) -> Dict[str, Any]:
        xml = xml or self.my_xml()
        t, spec = self.tree, self._spec(xml)
        sheet = {}
        if self.mod is not None and callable(getattr(self.mod, "character_sheet", None)):
            try:
                sheet = self.mod.character_sheet(xml, "passives").get("passives") or {}
            except Exception as e:                 # never fail the summary over the sheet
                applog.log.info("passives sheet failed: %s", e)
        asc = [t.info(n, spec) for n in sorted(spec.alloc) if t.asc(n) and t.kind(n) != "C"]
        keys = [t.info(n, spec) for n in sorted(spec.alloc) if t.kind(n) == "K"]
        sockets = []
        for n in sorted(spec.alloc):
            if t.kind(n) == "S":
                j = next((x for x in sheet.get("jewels", []) if x.get("socket_id") == n), None)
                sockets.append({"id": n, "name": t.name(n), "weapon_set": spec.set_of(n),
                                "jewel": (j.get("name") or j.get("base")) if j else None,
                                "jewel_mods": (j.get("mods") or {}).get("explicit", []) if j else []})
        ws = {}
        for k, ids in sorted(spec.weapon_sets.items()):
            d = t.describe(ids, spec)
            ws[k] = {"points": len(ids), "notables": d["notables"], "small": d["small"],
                     "stat_lines": ((sheet.get("weapon_set_nodes") or {}).get(k) or {}).get("stat_lines", [])}
        extra = 0
        pts = t.points(spec, extra=extra)
        return {"class": spec.cls, "ascendancy": spec.ascendancy, "level": spec.level, "points": pts,
                "areas": t.areas(spec), "keystones": keys, "ascendancy_nodes": asc, "jewel_sockets": sockets,
                "weapon_sets": ws, "small_totals": sheet.get("small_by_name") or [],
                "attribute_choices": sheet.get("attribute_choices") or {}, "allocated": len(spec.alloc)}

    def summary_text(self, s: Dict[str, Any]) -> str:
        p = s["points"]
        out = [f"PASSIVE TREE: {s['ascendancy'] or s['class']} L{s['level']}: {p['used']}/{p['available']} points used "
               f"({p['unspent']} unspent), ascendancy {p['ascendancy']}/{p['ascendancy_max']}"
               + (", weapon set points " + ", ".join(f"set {k}: {v}/{p['weapon_set_max']}"
                                                     for k, v in p["weapon_set"].items()) if p["weapon_set"] else "")]
        if s["ascendancy_nodes"]:
            out.append("Ascendancy: " + "; ".join(f"{a['name']}" + (f" ({' / '.join(a['stats'])})" if a["stats"] else "")
                                                  for a in s["ascendancy_nodes"]))
        if s["keystones"]:
            out.append("Keystones: " + "; ".join(f"{k['name']} ({' / '.join(k['stats'])})" for k in s["keystones"]))
        out.append("Areas (notable clusters with the path into them):")
        for a in s["areas"]:
            nots = "; ".join(f"{n['name']}" + (f" [weapon set {n['weapon_set']}]" if n.get("weapon_set") else "")
                             + (f": {' / '.join(n['stats'])}" if n["stats"] else "") for n in a["notables"])
            small = ", ".join(f"{x['name']} ×{x['count']}" if x["count"] > 1 else x["name"] for x in a["small"])
            out.append(f"- {a['name']} ({a['points']} pts): " + (nots or "") + (f" | small: {small}" if small else ""))
        for k, d in s["weapon_sets"].items():
            out.append(f"Weapon set {k} only ({d['points']} points): " + ", ".join(n["name"] for n in d["notables"])
                       + (f" | totals: {'; '.join(d['stat_lines'])}" if d["stat_lines"] else ""))
        if s["jewel_sockets"]:
            out.append("Jewel sockets: " + "; ".join(f"{j['name']} {j['id']}: {j['jewel'] or 'empty'}"
                                                     + (f" ({' / '.join(j['jewel_mods'][:4])})" if j["jewel_mods"] else "")
                                                     for j in s["jewel_sockets"]))
        if s.get("attribute_choices"):
            out.append("Attribute nodes: " + ", ".join(f"{k} ×{v}" for k, v in s["attribute_choices"].items()))
        return "\n".join(out)

    # ------------------------------------------------------------------ diff
    def diff(self, other: Any, base: Any = "me") -> Dict[str, Any]:
        xa, la = self.load_build(base)
        xb, lb = self.load_build(other)
        if self.mod is None:
            raise TreeError("the scorer isn't available")
        return build_diff(xa, xb, self.mod, self.tree, labels=(la, lb))

    # ------------------------------------------------------------------ skills to measure
    def damage_skills(self, xml: str) -> List[Tuple[str, int]]:
        """(skill, weapon set) pairs to measure: the build's damage skills, each with the weapon set that has the
        fewest damage skills among those it can be used in (Oil Grenade on the cannon set, Incendiary Shot on
        the crossbow set)."""
        if self.mod is None:
            return [(None, None)]
        p = self.mod.Profile(xml)
        dmg = p.main_skills()[:MAX_SKILLS]
        sets = p.weapon_sets()
        per = {ws: [s for s in dmg if s in p.set_skills(ws)] for ws in sets}
        out = []
        for s in dmg:
            usable = [ws for ws in sets if s in per[ws]]
            if not usable:
                continue
            ws = min(usable, key=lambda w: (len(per[w]), w != p.computed_weapon_set, w))
            out.append((s, ws))
        return out or [(None, None)]

    # ------------------------------------------------------------------ PoB measurement
    def _engine(self):
        e = self.pob.engine
        if not e.available:
            raise PobEngineError(e.missing() or "Path of Building isn't available")
        return e

    def measure(self, xml: str, add: Sequence[int], remove: Sequence[int],
                skills: Sequence[Tuple[Optional[str], Optional[int]]], attr: Optional[Dict[int, int]] = None
                ) -> Dict[str, Any]:
        """PoB before/after of a respec: compare_tree plus the summary numbers used for ranking."""
        e = self._engine()
        with self.pob._lock:
            r = e.compare_tree(xml, add, remove, skills, attr)
        dps = {s["skill"]: _pct(s["metrics"].get("CombinedDPS")) for s in r["skills"]}
        d = r["defence"]
        reqs = []
        for a in ("Str", "Dex", "Int"):
            have, need = d.get(a, {}).get("after"), d.get("Req" + a, {}).get("after")
            had = d.get(a, {}).get("before")
            if have is not None and need is not None and have < need and (had is None or had >= need or have < had):
                reqs.append(f"{a} {have:.0f} < {need:.0f} required")
        return {"raw": r, "ehp_pct": _pct(d.get("TotalEHP")), "dps_pct": dps,
                "dps_avg": sum(dps.values()) / len(dps) if dps else 0.0, "requirement_problems": reqs}

    @staticmethod
    def utility(m: Dict[str, Any], goal: str) -> float:
        we, wd = GOAL_WEIGHTS.get(goal, GOAL_WEIGHTS["balanced"])
        return we * m["ehp_pct"] + wd * m["dps_avg"]

    def format_pob(self, m: Dict[str, Any]) -> Dict[str, Any]:
        r = m["raw"]
        dmg = []
        for s in r["skills"]:
            row = {"skill": s["skill"] or "main skill", "weapon_set": s.get("weapon_set")}
            met = s["metrics"]
            if met.get("CombinedDPS"):
                row["DPS"] = fmt_change(met["CombinedDPS"])
                row["dps_change_pct"] = met["CombinedDPS"].get("pct")
            for k, lab in (("IgniteDPS", "ignite DPS"), ("TotalDPS", "hit DPS")):
                if met.get(k) and met[k].get("change"):
                    row[lab] = fmt_change(met[k])
            dmg.append(row)
        always = ("TotalEHP", "Armour", "Life", "PhysicalMaximumHitTaken")
        defence = {v["label"]: fmt_change(v) for k, v in r["defence"].items()
                   if k in always or (v.get("change") and not k.startswith("Req"))}
        out = {"damage": dmg, "defence_and_attributes": defence,
               "engine": f"Path of Building {self.pob.engine.version or ''} (headless, exact)".replace("  ", " ")}
        if m["requirement_problems"]:
            out["requirement_problems"] = m["requirement_problems"]
        if r.get("warnings"):
            out["warnings"] = r["warnings"]
        return out

    # ------------------------------------------------------------------ simulate_respec
    def simulate(self, add: Sequence[Any] = (), remove: Sequence[Any] = (), attr: Optional[Dict[str, Any]] = None,
                 remove_orphans: bool = False, xml: Optional[str] = None) -> Dict[str, Any]:
        """Allocate `add` (names or ids; paths to them are added automatically) and refund `remove`, check the
        tree is legal, and get PoB's before/after."""
        xml = xml or self.my_xml()
        t, spec = self.tree, self._spec(xml)
        notes: List[str] = []
        rem, n1 = node_ids(t, spec, remove, allocated=True)
        notes += n1
        targets = []
        for r in add or []:
            nid, n2 = t.resolve(_without(spec, rem), r, want_allocated=False)
            targets.append(nid)
            notes += n2
        added, n3 = t.with_paths(spec, targets, remove=rem)
        notes += n3
        path_nodes = [n for n in added if n not in targets]
        v = t.validate(spec, added, rem)
        if v["orphans"] and remove_orphans:
            rem = rem + [o["id"] for o in v["orphans"]]
            notes.append(f"also refunds {len(v['orphans'])} passive(s) that would be disconnected: "
                         + ", ".join(o["name"] for o in v["orphans"]))
            v = t.validate(spec, added, rem)
        attr_idx = {}
        for k, val in (attr or {}).items():
            idx = {"str": 1, "strength": 1, "dex": 2, "dexterity": 2, "int": 3, "intelligence": 3}.get(str(val).lower(), val)
            try:
                nid, idx = int(k), int(idx)
            except (TypeError, ValueError):
                continue
            if idx in (1, 2, 3) and t.kind(nid) == "T" and (nid in added or (nid in spec.alloc and nid not in rem)):
                attr_idx[nid] = idx
            else:
                notes.append(f"{k} isn't an attribute passive in this tree, so its pick was ignored")
        switched = [n for n in attr_idx if n not in added]
        out: Dict[str, Any] = {
            "ok": v["ok"], "add": [t.info(n, spec) for n in targets],
            "path_added": [t.info(n, spec) for n in path_nodes], "remove": [t.info(n, spec) for n in rem],
            "points": {"before": v["points_before"], "after": v["points_after"],
                       "added": t.path_cost(added), "refunded": v["refunded_points"]},
            "refund_cost": v["refund_cost"], "errors": v["errors"]}
        if switched:
            out["switched"] = [{"id": n, "from": spec.attr.get(n), "to": ATTRS[attr_idx[n] - 1]} for n in switched]
        if v["orphans"]:
            out["orphans"] = v["orphans"]
            out["orphans_hint"] = "call again with remove_orphans=true to refund them too, or keep the node they hang on"
        if notes:
            out["notes"] = notes
        if not v["ok"]:
            out["pob"] = {"skipped": "fix the errors first: PoeGoat only calculates legal trees"}
            return out
        try:
            m = self.measure(xml, added, rem, self.damage_skills(xml), attr_idx)
            out["pob"] = self.format_pob(m)
            out["summary"] = self._summary_line(m, t.path_cost(added), v["refunded_points"])
        except (PobEngineError, ValueError) as e:
            out["pob"] = {"available": False, "note": f"Path of Building couldn't calculate this ({e}); "
                                                      "don't quote DPS or EHP numbers"}
        return out

    # ------------------------------------------------------------------ fix_attributes
    def fix_attributes(self, needs: Optional[Dict[str, Any]] = None, xml: Optional[str] = None) -> Dict[str, Any]:
        """Meet the Str/Dex/Int requirements with the passive tree alone: first switch attribute passives that
        give a stat with points to spare, then add the cheapest nearby ones. Checked in Path of Building.
        `needs` raises a requirement, e.g. {"dex": 90} for a gem that isn't in the build yet."""
        xml = xml or self.my_xml()
        t, spec = self.tree, self._spec(xml)
        ps = {k: float(v) for k, v in re.findall(r'<PlayerStat stat="((?:Req)?(?:Str|Dex|Int))" value="([-\d.]+)"', xml)}
        have = {a: ps.get(a.title(), 0.0) for a in ATTRS}
        skills = self.damage_skills(xml)
        low_set = None
        try:                                   # gear on one weapon set can add attributes: the lower set decides
            e = self._engine()
            with self.pob._lock:
                sets = {w: e.calc(xml, weapon_set=w)["output"] for w in (1, 2)}
            have = {a: min(float(o.get(a.title(), have[a])) for o in sets.values()) for a in ATTRS}
            low_set = min(sets, key=lambda w: sum(float(sets[w].get(a.title(), 0)) for a in ATTRS))
            ps.update({k: max(float(o.get(k, 0)) for o in sets.values()) for k in ("ReqStr", "ReqDex", "ReqInt")})
        except (PobEngineError, ValueError, KeyError):
            pass
        skills = sorted(skills, key=lambda x: x[1] != low_set)       # defences are read with the first skill's set
        if low_set and skills[0][1] != low_set:
            skills = [(skills[0][0], low_set)] + skills
        need = {a: ps.get("Req" + a.title(), 0.0) for a in ATTRS}
        for k, v in (needs or {}).items():
            a = str(k).lower()[:3]
            if a in need and isinstance(v, (int, float)):
                need[a] = max(need[a], float(v))
        in_set = set().union(*spec.weapon_sets.values()) if spec.weapon_sets else set()
        picks = {a: sorted(n for n, x in spec.attr.items() if x == a and n in spec.alloc) for a in ATTRS}
        pts = t.points(spec)
        out: Dict[str, Any] = {
            "attributes": {a: {"have": round(have[a]), "required": round(need[a]), "short": max(0, round(need[a] - have[a])),
                               "spare": max(0, round(have[a] - need[a])), "attribute_passives": len(picks[a])}
                           for a in ATTRS},
            "unspent_points": pts["unspent"]}
        now = dict(have)
        short = lambda: [a for a in ATTRS if now[a] < need[a]]
        if not short():
            out["ok"] = True
            out["text"] = "Every attribute requirement is already met."
            return out
        switch: Dict[int, str] = {}
        for a in sorted(short(), key=lambda x: need[x] - now[x]):              # the smallest gap first
            while now[a] < need[a]:
                donors = [d for d in ATTRS if d != a and now[d] - ATTR_STEP >= need[d]
                          and any(n not in switch and n not in in_set for n in picks[d])]
                if not donors:
                    break
                d = max(donors, key=lambda x: now[x] - need[x])
                switch[next(n for n in picks[d] if n not in switch and n not in in_set)] = a
                now[d] -= ATTR_STEP
                now[a] += ATTR_STEP
        added: List[int] = []
        new: Dict[int, str] = {}
        cand = [n for n in t.nodes if t.kind(n) == "T" and n not in spec.alloc and not t.asc(n)]
        while short() and len(added) < 20:
            alloc = set(spec.alloc) | set(added)
            best = None
            for n in cand:
                if n in alloc:
                    continue
                p = t.path_to(spec, n, alloc=alloc)
                if p:
                    gain = sum(1 for x in p if t.kind(x) == "T")
                    score = (t.path_cost(p) / gain, t.path_cost(p), n)
                    if best is None or score < best[0]:
                        best = (score, p)
            if best is None:
                break
            for x in best[1]:
                added.append(x)
                if t.kind(x) == "T":
                    a = max(ATTRS, key=lambda k: need[k] - now[k])
                    new[x] = a
                    now[a] += ATTR_STEP
        cost = t.path_cost(added)
        out["plan"] = {
            "switch": [{"id": n, "from": spec.attr[n], "to": a} for n, a in switch.items()],
            "add": [dict(t.info(n), **({"attribute": new[n]} if n in new else {})) for n in added],
            "points_needed": cost, "points_to_refund": max(0, cost - max(0, pts["unspent"]))}
        steps = []
        for (x, y), n in Counter((spec.attr[n], a) for n, a in switch.items()).items():
            steps.append(f"switch {n} attribute passive{'s' if n > 1 else ''} from {x.title()} to {y.title()}")
        if added:
            others = [t.name(n) for n in added if n not in new]
            got = ", ".join(f"{n} {a.title()}" for a, n in Counter(new.values()).items())
            steps.append(f"add attribute passives next to your tree ({got}) for {cost} point{'s' if cost != 1 else ''}"
                         + (f", passing {', '.join(others)}" if others else ""))
        out["text"] = "; ".join(steps) or "The passive tree alone can't close the gap."
        if out["plan"]["points_to_refund"]:
            out["refund_note"] = (f"{out['plan']['points_to_refund']} point(s) must be refunded elsewhere first; "
                                  "suggest_respec lists the least valuable passives")
        idx = {n: ATTRS.index(a) + 1 for n, a in {**switch, **new}.items()}
        out["ok"] = not short()
        try:
            m = self.measure(xml, added, [], skills, idx)
            d = m["raw"]["defence"]
            after = {a: (d.get(a.title()) or {}).get("after", now[a]) for a in ATTRS}
            out["after"] = {a: f"{after[a]:.0f} / {need[a]:.0f} needed" for a in ATTRS}
            out["ok"] = all(after[a] >= need[a] for a in ATTRS)
            out["pob"] = self.format_pob(m)
        except (PobEngineError, ValueError) as e:
            out["pob"] = {"available": False, "note": f"Path of Building couldn't check this ({e}); +5 per passive assumed"}
        return out

    def _summary_line(self, m: Dict[str, Any], added: int, refunded: int) -> str:
        d = m["raw"]["defence"]
        parts = []
        if d.get("TotalEHP"):
            parts.append(f"EHP {fmt_change(d['TotalEHP'])}")
        if d.get("Armour") and d["Armour"].get("change"):
            parts.append(f"armour {fmt_change(d['Armour'])}")
        for s in m["raw"]["skills"]:
            c = s["metrics"].get("CombinedDPS")
            if c:
                parts.append(f"{s['skill']} DPS {fmt_change(c)}")
        return f"+{added} / -{refunded} points: " + ", ".join(parts)

    # ------------------------------------------------------------------ find_path
    def find_path(self, notable: Any, xml: Optional[str] = None) -> Dict[str, Any]:
        xml = xml or self.my_xml()
        t, spec = self.tree, self._spec(xml)
        nid, notes = t.resolve(spec, notable)
        if nid in spec.alloc:
            return {"node": t.info(nid, spec), "allocated": True, "points": 0, "path": []}
        p = t.path_to(spec, nid)
        if p is None:
            return {"node": t.info(nid, spec), "error": f"{t.name(nid)} can't be reached from your tree"}
        pts = t.points(spec)
        out = {"node": t.info(nid, spec), "points": t.path_cost(p), "path": [t.info(n, spec) for n in p],
               "unspent_points": pts["unspent"],
               "text": f"{t.name(nid)}: path {t.path_cost(p)} point{'s' if t.path_cost(p) != 1 else ''} ("
                       + " → ".join(t.name(n) for n in p) + ")"}
        if notes:
            out["notes"] = notes
        if t.path_cost(p) > max(0, pts["unspent"]):
            out["needs_refund"] = t.path_cost(p) - max(0, pts["unspent"])
        return out

    # ------------------------------------------------------------------ suggest_respec
    def _best_reference(self) -> Optional[str]:
        try:
            ov = self.trade.character_overview()
            refs = sorted((r for r in ov.get("refs", []) if r.get("used")), key=lambda r: -r.get("similarity", 0))
            return f"ref:{refs[0]['name']}" if refs else None
        except Exception:
            return None

    def _value(self, key: str, xml: str, add: Sequence[int], remove: Sequence[int], skills) -> Dict[str, Any]:
        ck = (key, tuple(sorted(add)), tuple(sorted(remove)), tuple(skills))
        if ck not in self._values:
            self._values[ck] = self.measure(xml, add, remove, skills)
            if len(self._values) > 2000:
                self._values.pop(next(iter(self._values)))
        return self._values[ck]

    def _removal_order(self, t: Tree, spec: Spec, branches: List[List[int]], ref: Optional[Spec], goal: str):
        def prio(b):
            txt = " ".join(" ".join(t.stats(n)) + " " + t.name(n) for n in b)
            in_ref = sum(1 for n in b if ref is not None and n in ref.alloc)
            dmg, dfn = bool(DAMAGE_WORDS.search(txt)), bool(DEFENCE_WORDS.search(txt))
            attr = any(t.kind(n) == "T" for n in b)
            if goal == "ehp":
                kind = 0 if dmg and not dfn else 1 if not dfn else 2
            elif goal == "dps":
                kind = 0 if dfn and not dmg else 1 if not dmg else 2
            else:
                kind = 0
            return (in_ref > 0, kind, attr, -len(b))
        return sorted(branches, key=prio)

    def suggest(self, goal: str = "balanced", reference: Any = None, max_suggestions: int = MAX_SUGGESTIONS,
                progress=lambda m: None) -> Dict[str, Any]:
        goal = (goal or "balanced").lower()
        if goal not in GOALS:
            raise TreeError(f"goal must be one of {', '.join(GOALS)}")
        t0 = time.monotonic()
        xml = self.my_xml()
        t, spec = self.tree, self._spec(xml)
        key = self._key(xml)
        ref_id = reference or self._best_reference()
        ref_xml, ref_label, ref_spec = None, None, None
        if ref_id:
            ref_xml, ref_label = self.load_build(ref_id)
            ref_spec = self._spec(ref_xml)
        ck = (key, self._key(ref_xml) if ref_xml else None, goal, max_suggestions)
        if ck in self._suggest_cache:
            return self._suggest_cache[ck]
        skills = tuple(self.damage_skills(xml))
        pts = t.points(spec)
        unspent = max(0, pts["unspent"])
        # 1. what to add: the reference's clusters you don't have (or nearby notables)
        cands = []
        if ref_spec is not None:
            only = {n for n in ref_spec.alloc - spec.alloc if not t.asc(n) and t.kind(n) != "C"}
            for c in t.clusters(only, ref_spec):
                targets = [x["id"] for x in c["notables"] if x["kind"] in ("notable", "keystone")]
                if targets:
                    cands.append({"name": c["name"], "targets": targets, "source": ref_label})
        else:
            for nid, n in t.nodes.items():
                if n[1] in ("N", "K") and nid not in spec.alloc and not n[2]:
                    p = t.path_to(spec, nid)
                    if p and t.path_cost(p) <= NEARBY_POINTS:
                        cands.append({"name": n[0], "targets": [nid], "source": "nearby", "cost": t.path_cost(p)})
            cands.sort(key=lambda c: c["cost"])
        measured = []
        progress("Measuring what each cluster adds in Path of Building…")
        for c in cands[:MAX_CANDIDATES * 2]:
            add, notes = t.with_paths(spec, c["targets"])
            if not add or notes:
                continue
            m = self._value(key, xml, add, [], skills)
            c.update(add=add, cost=t.path_cost(add), gain=self.utility(m, goal), m=m)
            measured.append(c)
            if len(measured) >= MAX_CANDIDATES:
                break
        measured = [c for c in measured if c["gain"] > 0.05]
        measured.sort(key=lambda c: -c["gain"] / max(1, c["cost"]))
        # 2. what to remove: dead-end branches, cheapest loss per point (measured by refunding them in PoB)
        progress("Measuring your least valuable passives in Path of Building…")
        keep = set()
        branches = self._removal_order(t, spec, t.removable_branches(spec), ref_spec, goal)[:MAX_REMOVABLE]
        units = []
        for b in branches:
            m = self._value(key, xml, [], b, skills)
            units.append({"nodes": b, "cost": t.path_cost(b), "loss": -self.utility(m, goal), "m": m})
        units.sort(key=lambda u: (u["loss"] / max(1, u["cost"]), -u["cost"]))
        # 3. combine: each top cluster (and the top two together) paid for by the cheapest removals
        progress("Checking the best combinations in Path of Building…")
        combos: List[List[Dict[str, Any]]] = [[c] for c in measured[:max_suggestions + 1]]
        if len(measured) >= 2:
            combos.append(measured[:2])
            by_gain = sorted(measured, key=lambda c: -c["gain"])[:2]      # the two biggest gains together
            if {id(c) for c in by_gain} != {id(c) for c in measured[:2]}:
                combos.append(by_gain)
        suggestions = []
        seen = set()
        for combo in combos:
            add = []
            for c in combo:
                add += [n for n in c["add"] if n not in add]
            if len(combo) > 1:              # recompute paths together (they may share nodes)
                add, notes = t.with_paths(spec, [x for c in combo for x in c["targets"]])
                if notes:
                    continue
            need = t.path_cost(add) - unspent
            s = self._pay(t, spec, xml, key, skills, add, need, units, goal)
            if s is None:
                continue
            sig = (tuple(sorted(s["add"])), tuple(sorted(s["remove"])))
            if sig in seen:
                continue
            seen.add(sig)
            s["names"] = [c["name"] for c in combo]
            suggestions.append(s)
        suggestions.sort(key=lambda s: -s["utility"])
        out = {"goal": goal, "reference": ref_label, "skills_measured": [f"{s} (weapon set {w})" for s, w in skills],
               "points": pts, "suggestions": [self._present(t, spec, s, goal) for s in suggestions[:max_suggestions]],
               "candidates_measured": len(measured), "removals_measured": len(units),
               "least_valuable": [{"nodes": [t.name(n) for n in u["nodes"]], "points": u["cost"],
                                   "loss": self._loss_text(u["m"])} for u in units[:6]],
               "seconds": round(time.monotonic() - t0, 1),
               "how": ("Each cluster was added in Path of Building to measure its gain; each removable branch of your "
                       "tree was refunded in PoB to measure its loss; the final combinations were recalculated "
                       "together. Utility = " + {"ehp": "EHP % + 0.35 × average DPS %",
                                                 "dps": "average DPS % + 0.25 × EHP %",
                                                 "balanced": "EHP % + average DPS %"}[goal])}
        out["caveat"] = ("Values follow the build's PoB configuration: a passive that needs a condition PoB has off "
                         "(Rage, 'killed recently', enemy fire resistance for penetration) measures as no loss. "
                         "Check those before refunding them.")
        if not ref_label:
            out["note"] = "No reference build: compared notables within 5 points of your tree."
        if not suggestions:
            out["note"] = (out.get("note", "") + " No respec improved the goal without breaking the tree or your "
                           "attribute requirements.").strip()
        self._suggest_cache[ck] = out
        if len(self._suggest_cache) > 20:
            self._suggest_cache.pop(next(iter(self._suggest_cache)))
        return out

    def _pay(self, t: Tree, spec: Spec, xml: str, key: str, skills, add: List[int], need: int,
             units: List[Dict[str, Any]], goal: str) -> Optional[Dict[str, Any]]:
        """Pick removals worth `need` points (cheapest loss first) that keep the tree legal, then measure the
        whole respec in PoB. Retries without attribute nodes if requirements break."""
        for avoid_attr in (False, True):
            rem: List[int] = []
            got = 0
            for u in units:
                if got >= need:
                    break
                if set(u["nodes"]) & set(rem) or set(u["nodes"]) & set(add):
                    continue
                if avoid_attr and any(t.kind(n) == "T" for n in u["nodes"]):
                    continue
                trial = rem + u["nodes"]
                if t.validate(spec, add, trial)["orphans"] or any(
                        n not in t.reachable(spec, (set(spec.alloc) - set(trial)) | set(add)) for n in add):
                    continue
                rem, got = trial, got + u["cost"]
            if got < need:
                return None
            v = t.validate(spec, add, rem)
            if not v["ok"]:
                return None
            m = self._value(key, xml, add, rem, skills)
            if m["requirement_problems"] and not avoid_attr:
                continue
            return {"add": add, "remove": rem, "m": m, "utility": self.utility(m, goal), "validation": v}
        return None

    def _loss_text(self, m: Dict[str, Any]) -> str:
        parts = [f"EHP {m['ehp_pct']:+.1f}%"] + [f"{k} {v:+.1f}%" for k, v in m["dps_pct"].items()]
        return ", ".join(parts)

    def _present(self, t: Tree, spec: Spec, s: Dict[str, Any], goal: str) -> Dict[str, Any]:
        add, rem = s["add"], s["remove"]
        big_add = [t.info(n, spec) for n in add if t.is_big(n)]
        big_rem = [t.info(n, spec) for n in rem if t.is_big(n)]
        v = s["validation"]
        title = "Add " + " + ".join(n["name"] for n in big_add)
        drop = (" + ".join(n["name"] for n in big_rem) if len(big_rem) <= 2 else
                f"{len(big_rem)} notables") if big_rem else (f"{len(rem)} small passive{'s' if len(rem) != 1 else ''}"
                                                            if rem else "")
        if drop:
            title += f", drop {drop}"
        return {"title": title, "add": [t.info(n, spec) for n in add], "remove": [t.info(n, spec) for n in rem],
                "add_ids": list(add), "remove_ids": list(rem),
                "add_names": [t.name(n) for n in add], "remove_names": [t.name(n) for n in rem],
                "points_added": t.path_cost(add), "points_refunded": v["refunded_points"],
                "refund_cost": v["refund_cost"], "points_after": v["points_after"],
                "utility": round(s["utility"], 2), "pob": self.format_pob(s["m"]),
                "summary": self._summary_line(s["m"], t.path_cost(add), v["refunded_points"])}


def _without(spec: Spec, rem: Sequence[int]) -> Spec:
    rs = set(rem)
    return Spec(spec.cls, spec.ascendancy, spec.level, set(spec.alloc) - rs,
                {k: v - rs for k, v in spec.weapon_sets.items()}, spec.attr, spec.sockets, spec.tree_version)
