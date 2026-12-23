"""Path of Building's own calculation engine, run headless: exact DPS / EHP / max hit / res / attributes
for the player's build with candidate items swapped in.

PoB-PoE2 (MIT) ships a HeadlessWrapper.lua that runs the whole program without a window under LuaJIT.
PoeGoat bundles a pruned copy of PoB (src/ Lua files + runtime/lua modules, no images) and a LuaJIT
build, and talks to one long-lived LuaJIT process (pob_driver.lua) with one JSON line per request:

    engine = PobEngine()                    # finds the bundled copy (or POEGOAT_POB_DIR / POEGOAT_LUAJIT)
    engine.calc(xml)                        # PoB's numbers for the build as exported
    engine.calc_with_item(xml, "Weapon 1 Swap", item_text, weapon_set=2, skill="Oil Grenade")
    engine.calc_with_items(xml, [("Ring 1", a), ("Belt", b)])
    engine.skill_dps(xml, "Incendiary Shot")
    engine.compare(xml, [("Weapon 1 Swap", text)], skills=["Oil Grenade"], weapon_set=2)
    engine.calc_with_tree(xml, add=[26196], remove=[4031])        # a respec (v0.4.6)
    engine.compare_tree(xml, add, remove, skills=[("Incendiary Shot", 1), ("Oil Grenade", 2)])

Requests time out (the process is killed and restarted on the next call); a crash is retried once with
a fresh process. Results are cached (same build + same request -> no recalculation). Every failure is a
PobEngineError with a plain-language message; callers fall back to the approximate scorer.
"""
from __future__ import annotations

import collections
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

REPLY = "@@POEGOAT "
STARTUP_TIMEOUT = 90.0        # PoB loads ~40 MB of Lua data on start (2-5 s on a normal PC)
REQUEST_TIMEOUT = 60.0
CACHE_SIZE = 256

# Numbers pob_compare_item reports, in order: (PoB output key, label, higher is better)
COMPARE_METRICS: List[Tuple[str, str, bool]] = [
    ("CombinedDPS", "DPS (combined)", True), ("TotalDPS", "hit DPS", True), ("TotalDotDPS", "DoT DPS", True),
    ("IgniteDPS", "ignite DPS", True), ("AverageHit", "average hit", True), ("Speed", "uses per second", True),
    ("TotalEHP", "effective HP", True), ("PhysicalMaximumHitTaken", "max phys hit", True),
    ("FireMaximumHitTaken", "max fire hit", True), ("ColdMaximumHitTaken", "max cold hit", True),
    ("LightningMaximumHitTaken", "max lightning hit", True), ("ChaosMaximumHitTaken", "max chaos hit", True),
    ("Life", "life", True), ("EnergyShield", "energy shield", True), ("Mana", "mana", True),
    ("SpiritUnreserved", "unreserved Spirit", True), ("Armour", "armour", True), ("Evasion", "evasion", True),
    ("FireResist", "fire res", True), ("ColdResist", "cold res", True), ("LightningResist", "lightning res", True),
    ("ChaosResist", "chaos res", True), ("FireResistOverCap", "fire overcap", True),
    ("ColdResistOverCap", "cold overcap", True), ("LightningResistOverCap", "lightning overcap", True),
    ("Str", "Str", True), ("Dex", "Dex", True), ("Int", "Int", True), ("ReqStr", "Str required", False),
    ("ReqDex", "Dex required", False), ("ReqInt", "Int required", False),
    ("EffectiveMovementSpeedMod", "movement speed", True),
]
# extra numbers for a respec (regen, spirit, physical damage reduction)
TREE_METRICS: List[Tuple[str, str, bool]] = [
    ("Spirit", "Spirit", True), ("LifeRegenRecovery", "life regen /s", True),
    ("PhysicalDamageReduction", "phys damage reduction %", True), ("EvadeChance", "evade chance %", True),
]
TREE_STATS = ("ExtraPoints", "PassivePointsToWeaponSetPoints")
DAMAGE_KEYS = ("CombinedDPS", "TotalDPS", "TotalDotDPS", "IgniteDPS", "AverageHit", "Speed")


class PobEngineError(RuntimeError):
    pass


def _exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def default_pob_dir() -> Optional[Path]:
    """Where the bundled Path of Building copy lives: POEGOAT_POB_DIR, the PyInstaller bundle's pob/,
    or app/vendor/pob in a source checkout (scripts/fetch_pob.py puts it there)."""
    env = os.environ.get("POEGOAT_POB_DIR")
    if env:
        return Path(env)
    cands = []
    if getattr(sys, "_MEIPASS", None):
        cands.append(Path(sys._MEIPASS) / "pob")
    here = Path(__file__).resolve()
    cands += [here.parents[1] / "vendor" / "pob", here.parents[2] / "vendor" / "pob"]
    for c in cands:
        if (c / "src" / "HeadlessWrapper.lua").is_file():
            return c
    return None


def default_luajit(pob_dir: Optional[Path]) -> Optional[str]:
    env = os.environ.get("POEGOAT_LUAJIT")
    if env:
        return env
    if pob_dir is not None:
        b = pob_dir / "bin" / _exe("luajit")
        if b.is_file():
            return str(b)
    return shutil.which("luajit")      # must be a 2026+ LuaJIT: PoB uses compound assignment (x += 1)


def driver_path() -> Path:
    return Path(__file__).resolve().with_name("pob_driver.lua")


def _rel(path: Path, start: Path) -> str:
    try:
        return os.path.relpath(str(path), str(start)).replace(os.sep, "/")
    except ValueError:              # another drive on Windows
        return str(path)


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def pct_change(before: Optional[float], after: Optional[float]) -> Optional[float]:
    if before is None or after is None:
        return None
    if abs(before) < 1e-9:
        return None if abs(after) < 1e-9 else float("inf") if after > 0 else float("-inf")
    return (after - before) / abs(before) * 100.0


class _Proc:
    """One LuaJIT process with reader threads for stdout (protocol lines) and stderr (last lines kept)."""
    def __init__(self, argv: List[str], cwd: str, popen: Callable[..., Any]):
        kw: Dict[str, Any] = {}
        if os.name == "nt":
            kw["creationflags"] = 0x08000000          # CREATE_NO_WINDOW: no console flashing from the GUI app
        # CI=true (GitHub Actions) makes HeadlessWrapper skip PoB's mod cache; never regenerate it either
        env = {k: v for k, v in os.environ.items() if k not in ("CI", "REGENERATE_MOD_CACHE", "LUA_PATH", "LUA_CPATH")}
        self.p = popen(argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, **kw)
        self.lines: "queue.Queue[Optional[str]]" = queue.Queue()
        self.err: "collections.deque[str]" = collections.deque(maxlen=30)
        threading.Thread(target=self._read_out, daemon=True, name="pob-stdout").start()
        if getattr(self.p, "stderr", None) is not None:
            threading.Thread(target=self._read_err, daemon=True, name="pob-stderr").start()

    def _read_out(self) -> None:
        try:
            for line in self.p.stdout:
                if line.startswith(REPLY):
                    self.lines.put(line[len(REPLY):])
        except (OSError, ValueError):
            pass
        self.lines.put(None)                     # EOF: the process ended

    def _read_err(self) -> None:
        try:
            for line in self.p.stderr:
                self.err.append(line.rstrip())
        except (OSError, ValueError):
            pass

    def send(self, obj: Dict[str, Any]) -> None:
        self.p.stdin.write(json.dumps(obj, ensure_ascii=True) + "\n")
        self.p.stdin.flush()

    def recv(self, timeout: float) -> Dict[str, Any]:
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            raise PobEngineError(f"Path of Building didn't answer within {timeout:.0f} s") from None
        if line is None:
            tail = " | ".join(x for x in list(self.err)[-4:] if x)
            raise PobEngineError("Path of Building stopped unexpectedly" + (f" ({tail})" if tail else ""))
        try:
            return json.loads(line)
        except ValueError as e:
            raise PobEngineError(f"unreadable reply from Path of Building: {e}") from None

    def alive(self) -> bool:
        return self.p.poll() is None

    def kill(self) -> None:
        try:
            if self.alive():
                try:
                    self.send({"cmd": "quit"})
                    self.p.wait(timeout=2)
                except Exception:
                    pass
            if self.alive():
                self.p.kill()
                self.p.wait(timeout=5)
        except Exception:
            pass
        for f in (getattr(self.p, "stdin", None), getattr(self.p, "stdout", None), getattr(self.p, "stderr", None)):
            try:
                if f:
                    f.close()
            except Exception:
                pass


class PobEngine:
    def __init__(self, pob_dir: Optional[Path] = None, luajit: Optional[str] = None, *,
                 popen: Callable[..., Any] = subprocess.Popen, startup_timeout: float = STARTUP_TIMEOUT,
                 timeout: float = REQUEST_TIMEOUT, cache_size: int = CACHE_SIZE):
        self.pob_dir = Path(pob_dir) if pob_dir else default_pob_dir()
        self.luajit = luajit or default_luajit(self.pob_dir)
        self.popen = popen
        self.startup_timeout = startup_timeout
        self.timeout = timeout
        self.cache_size = cache_size
        self._cache: "collections.OrderedDict[str, Dict[str, Any]]" = collections.OrderedDict()
        self._proc: Optional[_Proc] = None
        self._lock = threading.RLock()
        self.version: Optional[str] = None
        self.last_error: Optional[str] = None
        self.starts = 0
        self.calcs = 0

    # ------------------------------------------------------------------ status
    def missing(self) -> Optional[str]:
        """Why the engine can't run (None = it can try)."""
        if self.pob_dir is None or not (self.pob_dir / "src" / "HeadlessWrapper.lua").is_file():
            return "Path of Building isn't bundled with this copy of PoeGoat"
        if not self.luajit or not (Path(self.luajit).is_file() or shutil.which(self.luajit)):
            return "LuaJIT (needed to run Path of Building) isn't bundled with this copy of PoeGoat"
        if not driver_path().is_file():
            return "pob_driver.lua is missing"
        return None

    @property
    def available(self) -> bool:
        return self.missing() is None

    def status(self) -> Dict[str, Any]:
        return {"available": self.available, "missing": self.missing(), "running": bool(self._proc and self._proc.alive()),
                "version": self.version, "pob_dir": str(self.pob_dir) if self.pob_dir else None, "luajit": self.luajit,
                "last_error": self.last_error, "starts": self.starts, "calcs": self.calcs}

    # ------------------------------------------------------------------ process
    def _start(self) -> _Proc:
        why = self.missing()
        if why:
            raise PobEngineError(why)
        src = self.pob_dir / "src"
        # Relative paths: LuaJIT opens files with the ANSI code page on Windows, so a non-ASCII user folder
        # in an absolute path would break; relative to src/ they're plain ASCII.
        argv = [str(self.luajit), _rel(driver_path(), src), _rel(self.pob_dir / "runtime" / "lua", src)]
        try:
            proc = _Proc(argv, str(src), self.popen)
        except OSError as e:
            raise PobEngineError(f"couldn't start LuaJIT: {e}") from e
        self.starts += 1
        try:
            hello = proc.recv(self.startup_timeout)
        except PobEngineError:
            proc.kill()
            raise
        if not hello.get("ready"):
            proc.kill()
            raise PobEngineError(hello.get("error") or "Path of Building failed to start")
        self.version = hello.get("version")
        return proc

    def stop(self) -> None:
        with self._lock:
            if self._proc:
                self._proc.kill()
            self._proc = None

    def _request(self, payload: Dict[str, Any], timeout: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            for attempt in (1, 2):
                if self._proc is None or not self._proc.alive():
                    self._proc = self._start()
                try:
                    self._proc.send(payload)
                    res = self._proc.recv(timeout or self.timeout)
                    break
                except (PobEngineError, OSError, ValueError) as e:
                    dead = self._proc
                    self._proc = None
                    if dead:
                        dead.kill()
                    timed_out = "didn't answer" in str(e)
                    if attempt == 2 or timed_out:        # a timeout isn't retried: it would time out again
                        self.last_error = str(e)
                        raise PobEngineError(str(e)) from None
            if not res.get("ok"):
                self.last_error = res.get("error")
                raise PobEngineError(res.get("error") or "Path of Building couldn't calculate this")
            return res

    # ------------------------------------------------------------------ calculations
    @staticmethod
    def build_key(build_xml: str) -> str:
        return hashlib.sha1(build_xml.encode("utf-8")).hexdigest()

    def _calc(self, build_xml: str, items: Sequence[Tuple[str, Optional[str]]] = (), skill: Optional[str] = None,
              weapon_set: Optional[int] = None, extra_stats: Iterable[str] = (),
              tree: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        key = self.build_key(build_xml)
        items = [(str(s), t) for s, t in items]
        tree = _norm_tree(tree)
        ck = hashlib.sha1(json.dumps([key, items, skill, weapon_set, sorted(extra_stats), tree], sort_keys=True)
                          .encode("utf-8")).hexdigest()
        if ck in self._cache:
            self._cache.move_to_end(ck)
            return self._cache[ck]
        t0 = time.monotonic()
        payload = {"cmd": "calc", "key": key, "xml": build_xml, "skill": skill, "weapon_set": weapon_set,
                   "items": [{"slot": s, "text": t} for s, t in items], "extra_stats": list(extra_stats)}
        if tree:
            payload["tree"] = tree
        res = self._request(payload)
        self.calcs += 1
        out = {"output": res.get("output") or {}, "main_skill": res.get("main_skill") or {},
               "warnings": [w for w in res.get("warnings") or [] if w], "seconds": round(time.monotonic() - t0, 2)}
        if res.get("tree"):
            out["tree"] = res["tree"]
        self._cache[ck] = out
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)
        return out

    def calc(self, build_xml: str, skill: Optional[str] = None, weapon_set: Optional[int] = None) -> Dict[str, Any]:
        return self._calc(build_xml, (), skill, weapon_set)

    def calc_with_item(self, build_xml: str, slot: str, item_text: Optional[str], skill: Optional[str] = None,
                       weapon_set: Optional[int] = None) -> Dict[str, Any]:
        """item_text None empties the slot."""
        return self._calc(build_xml, [(slot, item_text)], skill, weapon_set)

    def calc_with_items(self, build_xml: str, items: Sequence[Tuple[str, Optional[str]]],
                        skill: Optional[str] = None, weapon_set: Optional[int] = None) -> Dict[str, Any]:
        return self._calc(build_xml, items, skill, weapon_set)

    def skill_dps(self, build_xml: str, skill_name: str, weapon_set: Optional[int] = None) -> Dict[str, Any]:
        r = self._calc(build_xml, (), skill_name, weapon_set)
        o = r["output"]
        return {"skill": r["main_skill"].get("name") or skill_name, "weapon_set": r["main_skill"].get("weapon_set"),
                "part": r["main_skill"].get("part"), **{k: o.get(k) for k in DAMAGE_KEYS if k in o}}

    def skills(self, build_xml: str) -> List[Dict[str, Any]]:
        return self._request({"cmd": "skills", "key": self.build_key(build_xml), "xml": build_xml}).get("skills") or []

    def compare(self, build_xml: str, items: Sequence[Tuple[str, Optional[str]]], skills: Sequence[Optional[str]] = (None,),
                weapon_set: Optional[int] = None) -> Dict[str, Any]:
        """Before/after for each skill (None = PoB's main skill): damage per skill, defences once."""
        per_skill = []
        defence: Dict[str, Any] = {}
        warnings: List[str] = []
        for i, sk in enumerate(skills or (None,)):
            b = self._calc(build_xml, (), sk, weapon_set)
            a = self._calc(build_xml, items, sk, weapon_set)
            warnings += [w for w in a["warnings"] if w not in warnings]
            rows = metric_rows(b["output"], a["output"], DAMAGE_KEYS)
            per_skill.append({"skill": b["main_skill"].get("name") or sk, "part": b["main_skill"].get("part"),
                              "weapon_set": b["main_skill"].get("weapon_set"),
                              "weapon_set_after": a["main_skill"].get("weapon_set"), "metrics": rows})
            if i == 0:
                defence = metric_rows(b["output"], a["output"], [k for k, _, _ in COMPARE_METRICS
                                                                  if k not in DAMAGE_KEYS])
        return {"skills": per_skill, "defence": defence, "warnings": warnings, "pob_version": self.version}


    # ------------------------------------------------------------------ passive tree (v0.4.6)
    def tree_info(self, build_xml: str) -> Dict[str, Any]:
        """PoB's own point counts for the build (used, ascendancy, per weapon set, extra points, level)."""
        r = self._request({"cmd": "tree_info", "key": self.build_key(build_xml), "xml": build_xml})
        return {k: r.get(k) for k in ("counts", "class", "ascendancy", "alloc")}

    def calc_with_tree(self, build_xml: str, add: Sequence[int] = (), remove: Sequence[int] = (),
                       skill: Optional[str] = None, weapon_set: Optional[int] = None,
                       attr: Optional[Dict[int, int]] = None) -> Dict[str, Any]:
        """The build with passive nodes allocated (`add`) and refunded (`remove`), recalculated by PoB.
        The caller checks that the result is a connected tree (passives.py); PoB itself doesn't."""
        return self._calc(build_xml, (), skill, weapon_set, TREE_STATS,
                          {"add": list(add), "remove": list(remove), "attr": attr or {}})

    def compare_tree(self, build_xml: str, add: Sequence[int] = (), remove: Sequence[int] = (),
                     skills: Sequence[Tuple[Optional[str], Optional[int]]] = ((None, None),),
                     attr: Optional[Dict[int, int]] = None) -> Dict[str, Any]:
        """Before/after like compare(), for a respec: damage per (skill, weapon set), defences once."""
        tree = {"add": list(add), "remove": list(remove), "attr": attr or {}}
        per_skill: List[Dict[str, Any]] = []
        defence: Dict[str, Any] = {}
        warnings: List[str] = []
        after_tree: Dict[str, Any] = {}
        for i, (sk, ws) in enumerate(skills or ((None, None),)):
            b = self._calc(build_xml, (), sk, ws, TREE_STATS)
            a = self._calc(build_xml, (), sk, ws, TREE_STATS, tree)
            warnings += [w for w in a["warnings"] if w not in warnings]
            per_skill.append({"skill": b["main_skill"].get("name") or sk, "part": b["main_skill"].get("part"),
                              "weapon_set": b["main_skill"].get("weapon_set"),
                              "metrics": metric_rows(b["output"], a["output"], DAMAGE_KEYS)})
            if i == 0:
                defence = metric_rows(b["output"], a["output"], [k for k, _, _ in COMPARE_METRICS + TREE_METRICS
                                                                  if k not in DAMAGE_KEYS])
                after_tree = a.get("tree") or {}
        return {"skills": per_skill, "defence": defence, "warnings": warnings, "tree_after": after_tree,
                "pob_version": self.version}


def _norm_tree(tree: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Canonical respec request (sorted ids; attr keys as strings) so the cache key is stable."""
    if not tree:
        return None
    add = sorted({int(x) for x in tree.get("add") or []})
    rem = sorted({int(x) for x in tree.get("remove") or []})
    attr = {str(int(k)): int(v) for k, v in sorted((tree.get("attr") or {}).items()) if int(k) not in rem}
    if not add and not rem and not attr:
        return None
    return {"add": add, "remove": rem, "attr": attr}


def metric_rows(before: Dict[str, Any], after: Dict[str, Any], keys: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    labels = {k: (lab, up) for k, lab, up in COMPARE_METRICS + TREE_METRICS}
    out: Dict[str, Dict[str, Any]] = {}
    for k in keys:
        b, a = _num(before.get(k)), _num(after.get(k))
        if b is None and a is None:
            continue
        row: Dict[str, Any] = {"label": labels.get(k, (k, True))[0], "before": _round(b), "after": _round(a)}
        if b is not None and a is not None:
            row["change"] = _round(a - b)
            pc = pct_change(b, a)
            if pc is not None and pc not in (float("inf"), float("-inf")):
                row["pct"] = round(pc, 1)
        out[k] = row
    return out


def _round(v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    return round(v, 2) if abs(v) < 100 else round(v, 1)


# ---------------------------------------------------------------------------- item text
_TRADE_RARITY = {"normal": "NORMAL", "magic": "MAGIC", "rare": "RARE", "unique": "UNIQUE"}


def _txt(x: Any) -> str:
    if isinstance(x, dict):
        for k in ("text", "description", "name", "value"):
            if isinstance(x.get(k), str):
                return x[k]
        return ""
    return "" if x is None else str(x)


def trade_item_to_pob_text(item: Dict[str, Any]) -> str:
    """A trade2 fetch item (or {item, listing}) as Path of Building item text (PoB's own format, the one it
    saves in builds): rarity, name, base, quality, sockets, level requirement, implicit/rune/enchant lines
    tagged, then explicit lines."""
    if "item" in item and isinstance(item["item"], dict):
        item = item["item"]
    import re
    clean = lambda s: re.sub(r"\[([^\]|]+)\|([^\]]+)\]", r"\2", re.sub(r"\[([^\]|]+)\]", r"\1", _txt(s))).strip()
    rarity = _TRADE_RARITY.get(str(item.get("rarity", "")).lower(), "RARE")
    name, base = clean(item.get("name")), clean(item.get("baseType") or item.get("typeLine"))
    lines = [f"Rarity: {rarity}"]
    if name and rarity in ("RARE", "UNIQUE"):
        lines.append(name)
    lines.append(base or clean(item.get("typeLine")))
    if item.get("ilvl"):
        lines.append(f"Item Level: {item['ilvl']}")
    for p in item.get("properties") or []:
        if clean(p.get("name")).lower() == "quality" and p.get("values"):
            m = re.search(r"(\d+)", str(p["values"][0][0]))
            if m:
                lines.append(f"Quality: {m.group(1)}")
    socks = item.get("sockets") or []
    if socks:
        lines.append("Sockets: " + " ".join("S" for _ in socks))
    for r in item.get("requirements") or []:
        if clean(r.get("name")).lower() == "level" and r.get("values"):
            m = re.search(r"(\d+)", str(r["values"][0][0]))
            if m:
                lines.append(f"LevelReq: {m.group(1)}")
    imp: List[str] = []
    for key, tag in (("enchantMods", "{enchant}"), ("runeMods", "{rune}"), ("implicitMods", "")):
        imp += [tag + clean(m) for m in item.get(key) or [] if clean(m)]
    lines.append(f"Implicits: {len(imp)}")
    lines += imp
    for key, tag in (("fracturedMods", "{fractured}"), ("explicitMods", ""), ("desecratedMods", "{desecrated}"),
                     ("craftedMods", "{crafted}"), ("mutatedMods", "{mutated}")):
        lines += [tag + clean(m) for m in item.get(key) or [] if clean(m)]
    if item.get("corrupted"):
        lines.append("Corrupted")
    return "\n".join(lines)
