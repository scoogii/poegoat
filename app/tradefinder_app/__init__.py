"""PoeGoat — Path of Exile 2 companion (local desktop app).

Modules (docs/DESIGN.md §9):
  trade/     query building, links, rate limiting, trade2 client (+ webview transport)
  scoring/   thin adapter over ../scorer/scorer.py
  pricecheck/ poe.ninja price check + Windows hotkey glue
  pob.py     PoB code decode / summary
  storage.py SQLite in the app data folder
  service.py orchestration: search -> fetch -> score -> rank (GUI-free, unit tested)
  updater.py auto-update from GitHub Releases
  ui/        pywebview shell + local HTML/JS (kept thin)
"""
# The ONE place the version lives. The installer (installer/poegoat.iss), the release workflow
# and the updater all read it from here. Change it with: python scripts/bump_version.py patch
__version__ = "0.4.10"

# The ONE place the GitHub repository is named: the updater asks
# https://api.github.com/repos/<GITHUB_REPO>/releases/latest for new versions.
GITHUB_REPO = "scoogii/poegoat"
