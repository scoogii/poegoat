"""Filesystem locations (app data folder, bundled resources)."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "PoeGoat"
LEGACY_APP_NAME = "TradeFinder"      # the app's name before v0.3.0; its data is copied over once


def _base_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def _folder_name(name: str) -> str:
    return name if os.name == "nt" else name.lower()


def migrate_legacy(old: Path, new: Path) -> bool:
    """Copies the old TradeFinder data folder (database, references, sign-in profile) to the new
    location, once. The old folder is left untouched. Returns True if something was copied."""
    if new.exists() or not old.is_dir():
        return False
    tmp = new.with_name(new.name + ".migrating")
    try:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        # the browser profile's caches are large and rebuilt anyway
        shutil.copytree(old, tmp, ignore=shutil.ignore_patterns("Cache", "Code Cache", "GPUCache", "*.lock", "lockfile"))
        (tmp / f"migrated-from-{LEGACY_APP_NAME}.txt").write_text(str(old), encoding="utf-8")
        tmp.rename(new)
        return True
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        return False


def data_dir() -> Path:
    """Per-user data folder: %LOCALAPPDATA%\\PoeGoat on Windows (~/.local/share/poegoat elsewhere).

    Override with the TRADEFINDER_DATA environment variable (used by tests). On the first run
    after the rename, an existing %LOCALAPPDATA%\\TradeFinder folder is copied over.
    """
    override = os.environ.get("TRADEFINDER_DATA")
    if override:
        p = Path(override)
    else:
        p = _base_dir() / _folder_name(APP_NAME)
        if not p.exists():
            migrate_legacy(_base_dir() / _folder_name(LEGACY_APP_NAME), p)
    p.mkdir(parents=True, exist_ok=True)
    return p


def webview_profile_dir() -> Path:
    """Where WebView2 keeps ITS OWN browser profile (cookies etc.).

    The app never reads files in here; it only tells WebView2 where to keep its
    profile so the user stays signed in between launches (like a normal browser).
    """
    p = data_dir() / "webview-profile"
    p.mkdir(parents=True, exist_ok=True)
    return p


def resource_dir() -> Path:
    """Folder holding bundled resources (works from source and from a PyInstaller exe)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "tradefinder_app"
    return Path(__file__).resolve().parent


def web_dir() -> Path:
    return resource_dir() / "ui" / "web"


def app_icon() -> "Path | None":
    """The PoeGoat .ico for every window (bundled next to the web UI; installer/ in a checkout)."""
    for p in (resource_dir() / "ui" / "poegoat.ico", resource_dir().parent.parent / "installer" / "poegoat.ico"):
        if p.is_file():
            return p
    return None
