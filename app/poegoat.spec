# PyInstaller spec for PoeGoat (onedir: faster start and fewer antivirus false positives than onefile).
#   cd app && python -m PyInstaller --noconfirm --clean poegoat.spec
# Output: app/dist/PoeGoat/PoeGoat.exe (+ _internal/). installer/poegoat.iss packs that folder.
#
# Deliberately NOT bundled: tradefinder_app/demo (demo data incl. a sample PoB export) and
# scorer/refs (the developer's reference builds). New users start with an empty app.
# installer/check_bundle.py enforces this in CI.
#
# Path of Building (exact DPS/EHP, tradefinder_app/pob_engine.py): app/vendor/pob from
# scripts/fetch_pob.py (pinned PoB-PoE2 commit + LuaJIT) goes in as _internal/pob. Without it the app
# still works with the approximate scorer; set POEGOAT_REQUIRE_POB=1 (the release build does) to fail.
import os
import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

HERE = Path(SPECPATH).resolve()            # app/
ROOT = HERE.parent
SCORER = ROOT / "scorer"
ICON = ROOT / "installer" / "poegoat.ico"
POB = HERE / "vendor" / "pob"
if not (POB / "src" / "HeadlessWrapper.lua").is_file():
    if os.environ.get("POEGOAT_REQUIRE_POB") == "1":
        raise SystemExit(f"Path of Building is missing in {POB}: run python scripts/fetch_pob.py first")
    print(f"NOTE: {POB} not found; building without Path of Building (approximate scorer only)")
    POB = None
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (HERE / "tradefinder_app" / "__init__.py").read_text()).group(1)

hidden = [m for m in collect_submodules("tradefinder_app") if not m.startswith("tradefinder_app.demo")]
hidden += ["scorer"]
if sys.platform == "win32":
    hidden += ["pynput.keyboard._win32", "pynput.mouse._win32"]
# Ask Claude key storage: keyring finds its backends through entry points, so name them explicitly.
try:
    from PyInstaller.utils.hooks import copy_metadata
    keyring_meta = copy_metadata("keyring")
    hidden += ["keyring.backends.Windows", "keyring.backends.fail", "keyring.backends.chainer"]
    if sys.platform == "win32":
        hidden += ["win32ctypes.core", "win32ctypes.pywin32.win32cred"]
except Exception:          # keyring not installed: the app falls back to DPAPI (assistant/keystore.py)
    keyring_meta = []

version_info = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable,
                                                     VarFileInfo, VarStruct, VSVersionInfo)
    nums = tuple(int(x) for x in VERSION.split("-")[0].split(".")) + (0,)
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=nums, prodvers=nums),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "PoeGoat"),
            StringStruct("FileDescription", "PoeGoat - Path of Exile 2 companion"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "PoeGoat"),
            StringStruct("LegalCopyright", "MIT License"),
            StringStruct("OriginalFilename", "PoeGoat.exe"),
            StringStruct("ProductName", "PoeGoat"),
            StringStruct("ProductVersion", VERSION)])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])])])

a = Analysis(
    [str(HERE / "main.py")],
    pathex=[str(HERE), str(SCORER)],
    datas=[
        (str(SCORER / "bases.json"), "."),
        (str(SCORER / "tree_nodes.json"), "."),               # character sheet: passive names/stats
        (str(SCORER / "pob_bases.json"), "."),                # character sheet: base requirements
        (str(HERE / "tradefinder_app" / "pob_driver.lua"), "tradefinder_app"),
        (str(HERE / "tradefinder_app" / "ui" / "web"), "tradefinder_app/ui/web"),
        (str(ICON), "tradefinder_app/ui"),            # window icon (paths.app_icon)
    ] + keyring_meta + ([(str(POB), "pob")] if POB else []),
    hiddenimports=hidden,
    excludes=["tradefinder_app.demo", "tkinter", "unittest", "pydoc_data"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PoeGoat",
    console=False,
    icon=str(ICON) if ICON.exists() else None,
    version=version_info,
    upx=False,
)
# poegoat-mcp.exe: the Claude desktop app connector (tradefinder_app/mcp/stdio_server.py). A console exe, because
# the Claude app talks to it over stdin/stdout; standard library only, sharing the Python runtime in _internal.
a_mcp = Analysis(
    [str(HERE / "mcp_main.py")],
    pathex=[str(HERE)],
    hiddenimports=["tradefinder_app.mcp.stdio_server"],
    excludes=["tradefinder_app.demo", "tkinter", "unittest", "pydoc_data", "webview", "clr", "pythonnet"],
    noarchive=False,
)
exe_mcp = EXE(
    PYZ(a_mcp.pure), a_mcp.scripts, [],
    exclude_binaries=True,
    name="poegoat-mcp",
    console=True,
    icon=str(ICON) if ICON.exists() else None,
    version=version_info,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, exe_mcp, a_mcp.binaries, a_mcp.datas, name="PoeGoat", upx=False)
