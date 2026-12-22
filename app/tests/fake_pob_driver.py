"""Stands in for LuaJIT + pob_driver.lua in tests: same line protocol, scripted numbers.
FAKE_POB_MODE: normal | crash_once (dies on the first calc, using FAKE_POB_STATE as a marker file) |
startup_fail | noisy (prints PoB-style console lines between replies)."""
import json
import os
import sys
import time

MODE = os.environ.get("FAKE_POB_MODE", "normal")
STATE = os.environ.get("FAKE_POB_STATE", "")


def reply(obj):
    sys.stdout.write("@@POEGOAT " + json.dumps(obj) + "\n")
    sys.stdout.flush()


if MODE == "startup_fail":
    reply({"ok": False, "ready": False, "error": "Path of Building failed to start: missing tree"})
    sys.exit(3)
sys.stderr.write("Loading main script...\n")
reply({"ok": True, "ready": True, "version": "0.27.0-fake"})
for line in sys.stdin:
    req = json.loads(line)
    if req.get("cmd") == "quit":
        reply({"id": req.get("id"), "ok": True, "bye": True})
        break
    if MODE == "noisy":
        sys.stdout.write("Processing tree...\n")
    if req.get("cmd") == "ping":
        reply({"id": req.get("id"), "ok": True, "pong": True})
        continue
    if req.get("cmd") == "tree_info":
        reply({"id": req.get("id"), "ok": True, "counts": {"used": 110, "ascendancy": 6, "extra_points": 0},
               "class": "Mercenary", "ascendancy": "Gemling Legionnaire", "alloc": []})
        continue
    if req.get("cmd") == "calc":
        if MODE == "crash_once" and STATE and not os.path.exists(STATE):
            open(STATE, "w").close()
            os._exit(9)
        if req.get("skill") == "hang":
            time.sleep(30)
        if req.get("skill") == "broken":
            reply({"id": req.get("id"), "ok": False, "error": "no enabled skill named broken in this build"})
            continue
        bonus = 0.0
        for it in req.get("items") or []:
            if it.get("text") and "Grenade Skills Fire an additional Projectile" in it["text"]:
                bonus += 0.5
        dps = 1000.0 * (1 + bonus)
        ws = req.get("weapon_set") or 1
        tree = req.get("tree") or {}
        n_add, n_rem = len(tree.get("add") or []), len(tree.get("remove") or [])
        dps *= (1 - 0.05 * n_rem)                         # each refunded node: -5% DPS
        res = {"id": req.get("id"), "ok": True, "warnings": [],
               "main_skill": {"name": req.get("skill") or "Oil Grenade", "group": 3, "weapon_set": ws},
               "output": {"CombinedDPS": dps, "TotalDPS": dps, "TotalEHP": 6702.0 + 150 * n_add, "Life": 2656,
                          "Armour": 3857 + 400 * n_add, "FireResist": 75, "Str": 99, "ReqStr": 103,
                          "PhysicalMaximumHitTaken": 3149}}
        if tree:
            res["tree"] = {"used": 110 + n_add - n_rem, "ascendancy": 6, "extra_points": 0}
        reply(res)
