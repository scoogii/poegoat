#!/usr/bin/env python3
"""Fetches the pinned Path of Building PoE2 and builds the pinned LuaJIT that PoeGoat bundles for exact
DPS/EHP (app/tradefinder_app/pob_engine.py). Output layout (default app/vendor/pob, git-ignored):

    pob/src/...            PoB's Lua program (Modules, Classes, Data, TreeData/1_0/tree.lua; no images)
    pob/runtime/lua/...    PoB's pure-Lua runtime modules (dkjson, xml, sha1, base64)
    pob/bin/luajit[.exe]   LuaJIT, statically linked (no lua51.dll)
    pob/LICENSE.md         PoB's MIT licence;  pob/LUAJIT-COPYRIGHT  LuaJIT's MIT licence
    pob/manifest.xml       PoB's version file;  pob/pob.json  what was fetched (tag, commits)

    python scripts/fetch_pob.py                   fetch PoB + build LuaJIT into app/vendor/pob
    python scripts/fetch_pob.py --dest DIR        somewhere else
    python scripts/fetch_pob.py --no-luajit       PoB only (use POEGOAT_LUAJIT or a luajit on PATH)

Needs git, and a C compiler for LuaJIT: MSVC on Windows (found with vswhere, as on GitHub's
windows-latest runners), make + cc elsewhere. Both downloads are pinned to full commit SHAs and
checked after checkout. Only the files PoB needs are downloaded (sparse, blob-less git fetch).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = ROOT / "app" / "vendor" / "pob"

POB_REPO = "https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2.git"
POB_TAG = "v0.27.0"
POB_COMMIT = "fe64d19f40608af7595d4a737441c7651aa33e2f"          # Release 0.27.0 (#2975), 2026-12-20
# The LuaJIT commit PoB itself ships (PathOfBuilding-SimpleGraphic vcpkg-ports/luajit/2026-07-20_1).
# PoB's Lua uses compound assignment (x += 1), which older LuaJIT releases (e.g. distro packages) reject.
LUAJIT_REPO = "https://github.com/LuaJIT/LuaJIT.git"
LUAJIT_COMMIT = "2460b3ff93a1c955de3d62cfc825de7d68dc272e"

SPARSE = [
    "/src/*.lua", "/src/Modules/", "/src/Classes/", "/src/Data/", "!/src/Data/**/*.zst", "!/src/Data/**/*.png",
    "!/src/Data/**/*.jpg", "/src/TreeData/1_0/tree.lua", "/runtime/lua/", "/LICENSE.md", "/manifest.xml",
]


def run(cmd, cwd=None, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=cwd, check=True, **kw)


def git_checkout(repo: str, commit: str, dest: Path, sparse=None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    run(["git", "init", "-q"], cwd=dest)
    run(["git", "remote", "add", "origin", repo], cwd=dest)
    if sparse:
        run(["git", "config", "core.sparseCheckout", "true"], cwd=dest)
        (dest / ".git" / "info").mkdir(parents=True, exist_ok=True)
        (dest / ".git" / "info" / "sparse-checkout").write_text("\n".join(sparse) + "\n", encoding="utf-8")
    run(["git", "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", commit], cwd=dest)
    run(["git", "checkout", "-q", "FETCH_HEAD"], cwd=dest)
    got = subprocess.run(["git", "rev-parse", "HEAD"], cwd=dest, check=True, capture_output=True,
                         text=True).stdout.strip()
    if got != commit:
        raise SystemExit(f"{repo}: expected commit {commit}, got {got}")


def copy_pob(src_repo: Path, dest: Path) -> int:
    n = 0
    for rel in ("src", "runtime/lua"):
        for f in (src_repo / rel).rglob("*"):
            if f.is_file() and f.suffix == ".lua":
                out = dest / f.relative_to(src_repo)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, out)
                n += 1
    for name in ("LICENSE.md", "manifest.xml"):
        shutil.copy2(src_repo / name, dest / name)
    if not (dest / "src" / "HeadlessWrapper.lua").is_file() or not (dest / "src" / "TreeData" / "1_0" / "tree.lua").is_file():
        raise SystemExit("PoB checkout is missing HeadlessWrapper.lua or the 1.0 tree")
    return n


def vcvars() -> Path:
    vswhere = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio" / \
        "Installer" / "vswhere.exe"
    if not vswhere.is_file():
        raise SystemExit("Visual Studio (vswhere.exe) not found: install the C++ build tools to build LuaJIT")
    inst = subprocess.run([str(vswhere), "-latest", "-products", "*", "-requires",
                           "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath"],
                          check=True, capture_output=True, text=True).stdout.strip().splitlines()
    if not inst:
        raise SystemExit("No Visual Studio with the x64 C++ tools found")
    bat = Path(inst[0]) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
    if not bat.is_file():
        raise SystemExit(f"{bat} not found")
    return bat


def build_luajit(work: Path, dest: Path) -> Path:
    lj = work / "luajit"
    git_checkout(LUAJIT_REPO, LUAJIT_COMMIT, lj)
    bindir = dest / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # static: one luajit.exe with the static CRT, no lua51.dll / vcruntime dependency
        # A .bat file avoids subprocess escaping the inner quotes (cmd can't parse \"...\").
        script = work / "build_luajit.bat"
        script.write_text(f'@echo off\r\ncall "{vcvars()}" || exit /b 1\r\n'
                          f'cd /d "{lj / "src"}" || exit /b 1\r\ncall msvcbuild.bat static\r\n', encoding="ascii")
        run(["cmd", "/d", "/c", str(script)])
        exe = lj / "src" / "luajit.exe"
    else:
        run(["make", "-j4", "BUILDMODE=static"], cwd=lj)
        exe = lj / "src" / "luajit"
    out = bindir / exe.name
    shutil.copy2(exe, out)
    shutil.copy2(lj / "COPYRIGHT", dest / "LUAJIT-COPYRIGHT")
    run([out, "-e", "local x = 1; x += 1; assert(x == 2); print('LuaJIT ok: ' .. jit.version)"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    ap.add_argument("--no-luajit", action="store_true", help="don't build LuaJIT")
    a = ap.parse_args(argv)
    dest = a.dest.resolve()
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="poegoat-pob-") as tmp:
        work = Path(tmp)
        git_checkout(POB_REPO, POB_COMMIT, work / "pob", SPARSE)
        n = copy_pob(work / "pob", dest)
        info = {"pob_repo": POB_REPO, "pob_tag": POB_TAG, "pob_commit": POB_COMMIT, "lua_files": n}
        if not a.no_luajit:
            exe = build_luajit(work, dest)
            info.update({"luajit_repo": LUAJIT_REPO, "luajit_commit": LUAJIT_COMMIT, "luajit": exe.name})
    (dest / "pob.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) / 1e6
    print(f"Path of Building {POB_TAG} ({n} Lua files) in {dest}: {size:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
