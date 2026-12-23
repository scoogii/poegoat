"""Add / remove PoeGoat in the Claude desktop app's config (claude_desktop_config.json, "mcpServers").

Only the "poegoat" entry is touched; everything else in the file is kept as is, and the previous file is kept
as claude_desktop_config.json.poegoat-backup. The Claude app reads the file when it starts, so it needs a
restart (quit from the tray, then open) after a change.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SERVER_NAME = "poegoat"
CONFIG_NAME = "claude_desktop_config.json"


def config_candidates() -> List[Path]:
    """Where the Claude app keeps its config: the regular installer, and the Microsoft Store (MSIX) package."""
    out: List[Path] = []
    appdata = os.environ.get("APPDATA")
    local = os.environ.get("LOCALAPPDATA")
    if appdata:
        out.append(Path(appdata) / "Claude" / CONFIG_NAME)
    if local:
        pk = Path(local) / "Packages"
        if pk.is_dir():
            out += sorted(p / "LocalCache" / "Roaming" / "Claude" / CONFIG_NAME for p in pk.glob("Claude_*"))
    if sys.platform == "darwin":
        out.append(Path.home() / "Library" / "Application Support" / "Claude" / CONFIG_NAME)
    return out


def installed_dirs() -> List[Path]:
    """Config folders whose Claude app looks installed (the folder exists)."""
    return [p for p in config_candidates() if p.parent.is_dir()]


def server_command() -> Optional[Dict[str, Any]]:
    """The command the Claude app should run: poegoat-mcp.exe next to PoeGoat.exe (installed build)."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("poegoat-mcp.exe" if os.name == "nt" else "poegoat-mcp")
        return {"command": str(exe), "args": []} if exe.is_file() else None
    main = Path(__file__).resolve().parents[2] / "mcp_main.py"           # source checkout
    return {"command": sys.executable, "args": [str(main)]}


def _read(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    txt = path.read_text(encoding="utf-8-sig").strip()
    if not txt:
        return {}
    data = json.loads(txt)                      # ValueError: we refuse to overwrite a file we can't parse
    if not isinstance(data, dict):
        raise ValueError("the Claude app's config isn't a JSON object")
    return data


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        shutil.copy2(path, path.with_name(CONFIG_NAME + ".poegoat-backup"))
    tmp = path.with_name(CONFIG_NAME + ".poegoat-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def status(paths: Optional[List[Path]] = None) -> Dict[str, Any]:
    paths = installed_dirs() if paths is None else paths
    cmd = server_command()
    entries = []
    for p in paths:
        e: Dict[str, Any] = {"path": str(p), "added": False, "current": False}
        try:
            srv = (_read(p).get("mcpServers") or {}).get(SERVER_NAME)
            e["added"] = bool(srv)
            e["current"] = bool(srv and cmd and srv.get("command") == cmd["command"])
        except (OSError, ValueError) as ex:
            e["error"] = f"couldn't read it: {ex}"
        entries.append(e)
    return {"claude_found": bool(paths), "configs": entries, "command": cmd,
            "added": any(e["added"] for e in entries), "current": bool(entries) and all(e["current"] for e in entries),
            "snippet": json.dumps({"mcpServers": {SERVER_NAME: cmd}}, indent=2) if cmd else None}


def add(paths: Optional[List[Path]] = None) -> Dict[str, Any]:
    paths = installed_dirs() if paths is None else paths
    cmd = server_command()
    if not cmd:
        raise RuntimeError("poegoat-mcp.exe is missing from the PoeGoat folder. Reinstall PoeGoat.")
    if not paths:
        raise RuntimeError("The Claude desktop app doesn't look installed (no Claude settings folder found). "
                           "Install it from claude.ai/download, open it once, then try again.")
    for p in paths:
        data = _read(p)
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            servers = data["mcpServers"] = {}
        servers[SERVER_NAME] = dict(cmd)
        _write(p, data)
    return status(paths)


def remove(paths: Optional[List[Path]] = None) -> Dict[str, Any]:
    paths = installed_dirs() if paths is None else paths
    for p in paths:
        data = _read(p)
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and SERVER_NAME in servers:
            del servers[SERVER_NAME]
            _write(p, data)
    return status(paths)
