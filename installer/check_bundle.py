"""Checks the PyInstaller onedir output before it is packed into the installer.
Fails if personal/demo data slipped in or if something the app needs is missing.
usage: python installer/check_bundle.py app/dist/PoeGoat"""
import sys
from pathlib import Path

root = Path(sys.argv[1])
files = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
low = [f.lower() for f in files]
FORBIDDEN = ["build9", "similar_", "tradefinder_app/demo", "/refs/", "listings.json", "account.json",
             "ninja_character_mock", "similar_codes", "update_check.json", "tradefinder.sqlite3"]
bad = sorted(f for f, l in zip(files, low) if any(x in "/" + l for x in FORBIDDEN))
exe = "PoeGoat.exe" if sys.platform == "win32" else "PoeGoat"
need = [exe, "poegoat-mcp.exe" if sys.platform == "win32" else "poegoat-mcp", "bases.json", "tradefinder_app/ui/web/index.html", "tradefinder_app/ui/web/app.js", "tradefinder_app/ui/web/filters.js",
        "tradefinder_app/ui/web/tooltip.html", "tradefinder_app/ui/poegoat.ico"]
# character sheet data and Path of Building (scripts/fetch_pob.py -> app/vendor/pob -> _internal/pob)
need += ["tree_nodes.json", "pob_bases.json", "tradefinder_app/pob_driver.lua", "pob/src/HeadlessWrapper.lua",
         "pob/src/TreeData/1_0/tree.lua", "pob/runtime/lua/dkjson.lua", "pob/LICENSE.md",
         "pob/bin/" + ("luajit.exe" if sys.platform == "win32" else "luajit")]
missing = [n for n in need if not any(f.endswith(n) for f in files)]
size = sum((root / f).stat().st_size for f in files) / 1e6
print(f"{len(files)} files, {size:.1f} MB in {root}")
for title, items in (("FORBIDDEN (personal or demo data must not ship)", bad), ("MISSING", missing)):
    if items:
        print(title + ":", *items, sep="\n  ")
sys.exit(1 if bad or missing else 0)
