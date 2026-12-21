"""Make sure an updated PoeGoat always shows its NEW interface.

Why this exists: pywebview (6.x) serves our UI from a FIXED port whenever private_mode is off,
and we keep a persistent WebView2 profile (so the pathofexile.com sign-in survives restarts).
Same origin + persistent HTTP cache = after an update WebView2 could keep serving the previous
version's index.html / app.js / app.css from its cache.

Two fixes, both here:
  1. cache-busting URLs: every UI URL carries ?v=<__version__> (`versioned`); index.html and
     tooltip.html pass the same ?v= on to their own assets (small inline loader).
  2. on a version change, delete ONLY WebView2's cache folders in the profile
     (`clear_stale_ui_cache`). Cookies and Local Storage are never touched, so sign-in survives.
"""
from __future__ import annotations

import shutil
import urllib.parse
from pathlib import Path
from typing import Callable, Dict, List

from .. import applog

# Relative to the WebView2 user-data folder (pywebview's storage_path). Caches only.
CACHE_DIRS = (
    ("EBWebView", "Default", "Cache"),
    ("EBWebView", "Default", "Code Cache"),
    ("EBWebView", "Default", "GPUCache"),
    ("EBWebView", "Default", "Service Worker", "CacheStorage"),
)
# Never deleted, whatever happens (asserted by the tests).
PROTECTED = ("Cookies", "Network", "Local Storage", "Session Storage", "IndexedDB")


def versioned(path: str, version: str) -> str:
    """'C:/.../web/index.html' -> 'C:/.../web/index.html?v=0.4.1' (pywebview keeps the query)."""
    return f"{path}?v={urllib.parse.quote(str(version), safe='.-+')}"


def stale_cache_dirs(profile: Path) -> List[Path]:
    """The cache folders that exist under the profile, and only those (never a protected one)."""
    root = Path(profile).resolve()
    out: List[Path] = []
    for parts in CACHE_DIRS:
        p = root.joinpath(*parts)
        if p.is_symlink() or not p.is_dir():
            continue
        rp = p.resolve()
        if root not in rp.parents or any(x in PROTECTED for x in rp.relative_to(root).parts):
            continue
        out.append(p)
    return out


def clear_stale_ui_cache(profile: Path, get_settings: Callable[[], Dict], set_settings: Callable[[Dict], Dict],
                         version: str) -> List[str]:
    """If the UI version changed since the last start, delete WebView2's caches. Returns what was removed.

    Must run before webview.start() (WebView2 holds the files open while it runs)."""
    last = (get_settings() or {}).get("last_ui_version")
    if last == version:
        return []
    removed: List[str] = []
    for p in stale_cache_dirs(profile):
        try:
            shutil.rmtree(p)
            removed.append(str(Path(p).relative_to(Path(profile).resolve())))
        except OSError as e:          # a locked file: the ?v= URLs still load the new UI
            applog.log.warning("could not clear WebView2 cache %s: %s", p.name, e)
    applog.log.info("UI version %s -> %s: cleared WebView2 caches %s", last, version, removed or "(none present)")
    set_settings({"last_ui_version": version})
    return removed
