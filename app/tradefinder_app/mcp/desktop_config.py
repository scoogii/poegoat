"""Add / remove PoeGoat in the Claude desktop app's settings file (claude_desktop_config.json, "mcpServers").

Only the "poegoat" entry is touched, and the previous file is kept as claude_desktop_config.json.poegoat-backup.
A file that can't be read is never overwritten. The Claude app reads the file when it starts, so it needs a restart
(quit from the tray, then open) after a change.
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


def config_files() -> List[Path]:
    """Settings files of the installed Claude app(s): the regular installer and the Microsoft Store package. The
    file itself may not exist yet; its folder does."""
    out: List[Path] = []
    if os.environ.get("APPDATA"):
        out.append(Path(os.environ["APPDATA"]) / "Claude" / CONFIG_NAME)
    if os.environ.get("LOCALAPPDATA"):                # Microsoft Store (MSIX) install
        out += (d / CONFIG_NAME for d in sorted((Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(
            "Claude_*/LocalCache/Roaming/Claude")))
    return [p for p in out if p.parent.is_dir()]


def server_command() -> Optional[Dict[str, Any]]:
    """What the Claude app should run: poegoat-mcp.exe next to PoeGoat.exe, or the source file."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("poegoat-mcp.exe" if os.name == "nt" else "poegoat-mcp")
        return {"command": str(exe), "args": ["--desktop"]} if exe.is_file() else None
    return {"command": sys.executable, "args": [str(Path(__file__).resolve().parents[2] / "mcp_main.py"), "--desktop"]}


def _read(p: Path) -> Dict[str, Any]:
    txt = p.read_text(encoding="utf-8-sig").strip() if p.is_file() else ""
    data = json.loads(txt) if txt else {}
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError("the Claude app's settings file isn't in the expected format")
    return data


def _write(p: Path, data: Dict[str, Any]) -> None:
    if p.is_file():
        shutil.copy2(p, p.with_name(CONFIG_NAME + ".poegoat-backup"))
    tmp = p.with_name(CONFIG_NAME + ".poegoat-tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def status(files: Optional[List[Path]] = None) -> Dict[str, Any]:
    files = config_files() if files is None else files
    cmd, states, error = server_command(), [], None
    for p in files:
        try:
            states.append((_read(p).get("mcpServers") or {}).get(SERVER_NAME))
        except (OSError, ValueError) as e:
            states.append(None)
            error = f"Couldn't read the Claude app's settings file: {e}"
    return {"claude_found": bool(files), "program_found": bool(cmd), "added": any(states),
            "current": bool(states) and bool(cmd) and all(s == cmd for s in states), "error": error}


def add(files: Optional[List[Path]] = None) -> None:
    files = config_files() if files is None else files
    cmd = server_command()
    if not cmd:
        raise RuntimeError("poegoat-mcp.exe is missing from the PoeGoat folder. Reinstall PoeGoat.")
    if not files:
        raise RuntimeError("The Claude desktop app wasn't found. Install it from claude.ai/download, open it once, "
                           "then try again.")
    loaded = [(p, _read(p)) for p in files]            # all readable, or nothing is changed
    for p, data in loaded:
        data.setdefault("mcpServers", {})[SERVER_NAME] = dict(cmd)
        _write(p, data)


def remove(files: Optional[List[Path]] = None) -> int:
    """How many files the entry was removed from."""
    n = 0
    for p in config_files() if files is None else files:
        try:
            data = _read(p)
            entry = data.get("mcpServers", {}).get(SERVER_NAME)
            if not isinstance(entry, dict) or "mcp" not in json.dumps(entry).lower():
                continue
            del data["mcpServers"][SERVER_NAME]
            _write(p, data)
            p.with_name(CONFIG_NAME + ".poegoat-backup").unlink(missing_ok=True)
            n += 1
        except (OSError, ValueError):
            continue
    return n
