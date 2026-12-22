"""PoeGoat entry point.

  python main.py                 run the desktop app (Windows, pywebview + WebView2)
  python main.py --demo-server   browser preview with mock data on http://127.0.0.1:8765/
  python -m app --demo-server    same, from the tradefinder/ folder
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="poegoat", description="PoeGoat — PoE2 companion")
    ap.add_argument("--demo-server", action="store_true", help="serve the UI in a browser with mock data")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--debug", action="store_true", help="enable WebView2 dev tools")
    ap.add_argument("--self-test", metavar="OUT.json", help="headless check of the packaged app (CI): writes a JSON report")
    ap.add_argument("--self-test-build", metavar="BUILD.xml",
                    help="with --self-test: also run Path of Building on this PoB export and compare its DPS")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test(a.self_test, a.self_test_build)
    if a.demo_server:
        if getattr(sys, "frozen", False):
            print("--demo-server runs from a source checkout only (the installed app ships no demo data).")
            return 2
        from tradefinder_app.ui.demo_server import serve
        serve(a.port)
        return 0
    from tradefinder_app.ui.gui import run
    run(debug=a.debug)
    return 0


# A level 90 Mercenary with nothing equipped: enough for Path of Building to calculate (no personal data).
SELF_TEST_BUILD = """<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
<Build level="90" targetVersion="0_1" className="Mercenary" ascendClassName="None" mainSocketGroup="1"/>
<Tree activeSpec="1"><Spec treeVersion="1_0" classId="9" ascendClassId="0" nodes=""/></Tree>
<Items activeItemSet="1"><ItemSet id="1"/></Items>
<Skills activeSkillSet="1"><SkillSet id="1"/></Skills>
<Config activeConfigSet="1"><ConfigSet id="1"/></Config>
</PathOfBuilding2>"""
SELF_TEST_ITEM = "Rarity: RARE\nSelf Test\nEngraved Crossbow\nImplicits: 0\nAdds 10 to 20 Fire Damage"


def pob_self_test(build_path=None) -> dict:
    """Path of Building is bundled and calculates: a bare build, the same with a crossbow (DPS must rise),
    and optionally a real export (PoB's DPS must match the export's CombinedDPS within 0.5%)."""
    import re
    import time
    from tradefinder_app.pob_engine import PobEngine
    e = PobEngine()
    rep = {"status": e.status(), "ok": False}
    if not e.available:
        return rep
    try:
        t0 = time.monotonic()
        bare = e.calc(SELF_TEST_BUILD)["output"]
        armed = e.calc_with_item(SELF_TEST_BUILD, "Weapon 1", SELF_TEST_ITEM)["output"]
        rep.update({"version": e.version, "seconds": round(time.monotonic() - t0, 1), "life": bare.get("Life"),
                    "dps_bare": bare.get("CombinedDPS"), "dps_with_crossbow": armed.get("CombinedDPS")})
        ok = (bare.get("Life") or 0) > 0 and (armed.get("CombinedDPS") or 0) > (bare.get("CombinedDPS") or 0)
        if build_path:
            from pathlib import Path
            xml = Path(build_path).read_text(encoding="utf-8")
            m = re.search(r'<PlayerStat stat="CombinedDPS" value="([^"]+)"', xml)
            got = e.calc(xml)
            exported = float(m.group(1)) if m else None
            pob = got["output"].get("CombinedDPS")
            rep["build"] = {"file": Path(build_path).name, "main_skill": got["main_skill"].get("name"),
                            "pob_dps": pob, "exported_dps": exported}
            ok = ok and exported is not None and pob is not None and abs(pob - exported) <= 0.005 * max(exported, 1)
        rep["ok"] = bool(ok)
    except Exception as ex:          # reported, not raised
        rep["error"] = str(ex)
    finally:
        e.stop()
    return rep


def tree_self_test(mod) -> dict:
    """The passive tree data (tree_nodes.json with its graph) is bundled and usable: node and link counts, the
    Mercenary start, and a path from it to a known notable (Heavy Armour)."""
    rep = {"ok": False}
    try:
        from tradefinder_app.passives import Spec, Tree
        t = Tree.from_scorer(mod)
        start = t.class_starts.get("Mercenary")
        spec = Spec("Mercenary", "", 90, set())
        target = (t.find("Heavy Armour") or [None])[0]
        path = t.path_to(spec, target) if target else None
        rep.update(nodes=len(t.nodes), linked=len(t.adj), class_starts=len(t.class_starts),
                   ascendancy_starts=len(t.asc_starts), mercenary_start=start,
                   path_to_heavy_armour=len(path) if path else None)
        rep["ok"] = bool(len(t.nodes) > 4000 and len(t.adj) > 4000 and start and path)
    except Exception as e:             # reported, not raised
        rep["error"] = f"{e.__class__.__name__}: {e}"
    return rep


def self_test(out: str, build_path=None) -> int:
    """No window, no network: builds the real backend on a throw-away data folder, calls the UI API,
    scores nothing but checks the scorer imports, runs Path of Building headless, and writes a report.
    Exit code 0 = healthy."""
    import json
    import tempfile
    from pathlib import Path
    report = {"ok": False}
    try:
        from tradefinder_app import GITHUB_REPO, __version__
        from tradefinder_app.context import build_context
        from tradefinder_app.ui.api import Api
        from tradefinder_app import paths
        with tempfile.TemporaryDirectory() as d:
            ctx = build_context(transport=None, data_dir=Path(d))
            st = Api(ctx).call("get_state")
            web = paths.web_dir()
            report = {"version": __version__, "repo": GITHUB_REPO, "get_state_ok": st.get("ok"),
                      "has_build": (st.get("data") or {}).get("has_build"),
                      "scorer": ctx.scorer.status(), "web_ui": (web / "index.html").is_file(),
                      "refs_seeded": sorted(p.name for p in (Path(d) / "refs").glob("*")) if (Path(d) / "refs").exists() else []}
            report["pob_engine"] = pob_self_test(build_path)
            report["character_sheet"] = bool(getattr(ctx.scorer.mod, "character_sheet", None)) and \
                bool(getattr(ctx.scorer.mod, "tree_nodes", lambda: {})())
            report["passive_tree"] = tree_self_test(ctx.scorer.mod)
            report["claude_key_store"] = ctx.keys.backend          # Credential Manager expected on Windows
            report["claude_has_key"] = ctx.keys.status()["has_key"]
            gui_ok = True
            if os.name == "nt":       # the Windows-only GUI pieces must be inside the bundle too
                import importlib
                for mod in ("webview", "pynput.keyboard", "tradefinder_app.pricecheck.winhook", "tradefinder_app.ui.gui",
                            "keyring", "tradefinder_app.ui.winstyle"):
                    try:
                        importlib.import_module(mod)
                        report.setdefault("imports", {})[mod] = "ok"
                    except Exception as e:
                        report.setdefault("imports", {})[mod] = repr(e)
                        gui_ok = False
                try:      # loads .NET through pythonnet; informative only
                    importlib.import_module("webview.platforms.winforms")
                    report["winforms"] = "ok"
                except Exception as e:
                    report["winforms"] = repr(e)
            report["ok"] = bool(st.get("ok") and report["web_ui"] and report["scorer"].get("available")
                                and report["has_build"] is False and not report["refs_seeded"] and gui_ok
                                and report["character_sheet"] and report["passive_tree"].get("ok")
                                and (report["pob_engine"]["ok"] or not getattr(sys, "frozen", False))
                                and (os.name != "nt" or "Credential Manager" in report["claude_key_store"]))
    except Exception as e:  # report, don't crash: CI prints the file
        import traceback
        report["error"] = f"{e}\n{traceback.format_exc()}"
    Path(out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
