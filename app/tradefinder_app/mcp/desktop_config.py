"""Clean-up after v0.5.0, which could add PoeGoat to the Claude desktop app's settings file.

`remove()` deletes only the "poegoat" entry under "mcpServers" and keeps everything else. A file that can't be
read is left alone. Run once after updating to v0.6.0 (ui/gui.py).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional

SERVER_NAME = "poegoat"
CONFIG_NAME = "claude_desktop_config.json"


def config_files() -> List[Path]:
    out: List[Path] = []
    if os.environ.get("APPDATA"):
        out.append(Path(os.environ["APPDATA"]) / "Claude" / CONFIG_NAME)
    if os.environ.get("LOCALAPPDATA"):                # Microsoft Store (MSIX) install
        out += (Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(
            f"Claude_*/LocalCache/Roaming/Claude/{CONFIG_NAME}")
    return [p for p in out if p.is_file()]


def remove(files: Optional[List[Path]] = None) -> int:
    """How many files the entry was removed from."""
    n = 0
    for p in config_files() if files is None else files:
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            servers = data.get("mcpServers")
            entry = servers.get(SERVER_NAME)
            if not isinstance(entry, dict) or "mcp" not in json.dumps(entry).lower():
                continue
            del servers[SERVER_NAME]
            tmp = p.with_name(CONFIG_NAME + ".poegoat-tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, p)
            p.with_name(CONFIG_NAME + ".poegoat-backup").unlink(missing_ok=True)
            n += 1
        except (OSError, ValueError, AttributeError):
            continue
    return n
