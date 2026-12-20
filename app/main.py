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
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test(a.self_test)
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


def self_test(out: str) -> int:
    """No window, no network: builds the real backend on a throw-away data folder, calls the UI API,
    scores nothing but checks the scorer imports, and writes a report. Exit code 0 = healthy."""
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
                                and (os.name != "nt" or "Credential Manager" in report["claude_key_store"]))
    except Exception as e:  # report, don't crash: CI prints the file
        import traceback
        report["error"] = f"{e}\n{traceback.format_exc()}"
    Path(out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
