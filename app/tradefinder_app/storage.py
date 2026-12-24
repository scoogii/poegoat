"""SQLite storage in the app data folder (DESIGN.md §9.4).

Tables (the Progress module will read `snapshots`):
  settings(key, value_json)
  builds(id, name, code, summary_json, created_at, active)
  searches(id, created_at, league, query_hash, request_json, query_json, search_id, total, link)
  listings(search_pk, position, listing_id, raw_json, price_amount, price_currency)
  snapshots(id, created_at, source, character, level, class, ascendancy, archetype, stats_json, items_json, needs_json,
            note, code)   code (v0.4.6): the PoB code of the build at that time, for tree/build diffs
  price_checks(id, created_at, item, rarity, kind, title, lines_json, ex, stack, league)
  plans(id, name, changes_json, updated_at, active)   what-if plan tray (Trade Finder)
  chats(id, title, created_at, updated_at, model, api_json, ui_json)   saved Ask Claude chats (v0.4.6; never the
            API key: chat.py redacts it, and thinking blocks are stripped before saving)

Never stores passwords or cookies. Listing JSON is stored with any *token*/whisper fields removed.
"""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS builds (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, code TEXT NOT NULL, summary_json TEXT,
  created_at REAL NOT NULL, active INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS searches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, league TEXT NOT NULL,
  query_hash TEXT NOT NULL, request_json TEXT, query_json TEXT NOT NULL, search_id TEXT,
  total INTEGER, link TEXT);
CREATE INDEX IF NOT EXISTS ix_searches_hash ON searches(query_hash, created_at);
CREATE TABLE IF NOT EXISTS listings (
  search_pk INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE, position INTEGER NOT NULL,
  listing_id TEXT NOT NULL, raw_json TEXT NOT NULL, price_amount REAL, price_currency TEXT,
  PRIMARY KEY (search_pk, listing_id));
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, source TEXT NOT NULL,
  character TEXT, level INTEGER, class TEXT, ascendancy TEXT, archetype TEXT,
  stats_json TEXT, items_json TEXT, needs_json TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS price_checks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, item TEXT, rarity TEXT, kind TEXT,
  title TEXT, lines_json TEXT, ex REAL, stack INTEGER, league TEXT);
CREATE TABLE IF NOT EXISTS chats (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  model TEXT, api_json TEXT NOT NULL, ui_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, changes_json TEXT NOT NULL, updated_at REAL NOT NULL,
  active INTEGER NOT NULL DEFAULT 1);
"""

DEFAULT_SETTINGS: Dict[str, Any] = {
    "league": "Conquerors of Wraeclast",   # ❓ confirm via 'Load leagues' / address bar (DESIGN §2)
    "max_results": 20,                     # per search: 10 straight away, 10 more on "Load more" (max 50)
    # Currency rates come from poe.ninja automatically (rates.py). These two are used only while
    # rates_override is ticked.
    "rates_override": False,
    "divine_to_ex": 100.0,
    "chaos_to_ex": 0.1,
    "last_rates": None,                    # last live poe.ninja rates {divine, chaos, updated, league}
    "link_format": "q",                    # "q" (Format A) or "b64" (Format B)
    "open_links_in": "browser",            # "browser" or "signin" (the logged-in window)
    "cache_ttl_s": 300,                    # same search / page-back within 5 min makes no requests
    "remember_signin": True,
    "signin_check_at_startup": True,       # load the site hidden at startup to see if the saved login still works
    "last_request": None,
    # character sync
    "account_name": "",                    # optional, e.g. "name#1234" (for the experimental account sync)
    "character_name": "",                  # optional, shown in the Character header (PoB has no name)
    "quest_spirit": 100,                   # Spirit from campaign quests that PoB exports often miss (1.0: 30+30+40)
    "clipboard_watch": True,               # offer to update the build when a new PoB code is copied
    "last_synced": None,
    "last_sync_source": None,              # "pob" | "account"
    "account_items": None,                 # equipped item JSON from the last account sync (no tokens)
    # price check (port of PoE2PriceCheck.ahk)
    "pricecheck_enabled": True,
    "hotkey": "F1",
    "pricecheck_league": "auto",
    "refresh_minutes": 30,
    "tooltip_timeout_ms": 6000,
    "tooltip_move_px": 40,
    "window_title_must_contain": "",
    "debug_logging": False,                # also save the last raw search/fetch (names redacted) to logs/
    # Ask Claude (the API key itself is NEVER stored here; see assistant/keystore.py)
    "claude_model": "claude-sonnet-5-5",
    "claude_provider": None,               # v0.6.0: "account" (Claude plan via Claude Code) | "api" | None = pick
    "claude_account_model": "sonnet",
    "claude_app_connector": False,         # v0.7.0: the Claude desktop app may use PoeGoat's tools (mcp/connector.py)
    "connector_cleaned": False,            # v0.6.0: v0.5.0's entry in the Claude desktop app was looked for once
    "pob_listing_dps": False,              # v0.4.4: also run Path of Building on weapon listings (slower)
    "save_chats": True,                    # v0.4.6: keep Ask Claude chats in this database (off = memory only)
    "last_ui_version": None,               # clears WebView2's HTTP caches once after an update (ui/webcache.py)
    "settings_rev": 1,                     # bumped by Storage._migrate_settings
}

_SENSITIVE_KEYS = ("token", "whisper", "hideout")


def strip_sensitive(obj: Any) -> Any:
    """Remove listing tokens / whisper strings: we never use them, so we never keep them."""
    if isinstance(obj, dict):
        return {k: strip_sensitive(v) for k, v in obj.items() if not any(s in k.lower() for s in _SENSITIVE_KEYS)}
    if isinstance(obj, list):
        return [strip_sensitive(v) for v in obj]
    return obj


class Storage:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if self.path != ":memory:":
            self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self._migrate_schema()
        self.db.commit()
        self._migrate_settings()

    def _migrate_schema(self) -> None:
        """v0.4.6: snapshots keep the build's PoB code (diff any two snapshots)."""
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(snapshots)")}
        if "code" not in cols:
            self.db.execute("ALTER TABLE snapshots ADD COLUMN code TEXT")

    def _migrate_settings(self) -> None:
        """v0.4.1: old defaults (30 results = 3 fetches at once, 2 min cache) -> 20 (lazy) and 5 min."""
        s = self.get_settings()
        if (s.get("settings_rev") or 0) >= 2:
            return
        upd: Dict[str, Any] = {"settings_rev": 2}
        if s.get("max_results") == 30:
            upd["max_results"] = 20
        if s.get("cache_ttl_s") in (60, 120):
            upd["cache_ttl_s"] = 300
        self.set_settings(upd)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # ---------------------------------------------------------------- settings
    def get_settings(self) -> Dict[str, Any]:
        out = copy.deepcopy(DEFAULT_SETTINGS)
        with self._lock:
            for row in self.db.execute("SELECT key, value_json FROM settings"):
                out[row["key"]] = json.loads(row["value_json"])
        return out

    def set_settings(self, values: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for k, v in values.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                self.db.execute("INSERT INTO settings(key, value_json) VALUES(?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json", (k, json.dumps(v)))
            self.db.commit()
        return self.get_settings()

    # ---------------------------------------------------------------- builds
    def save_build(self, code: str, summary: Dict[str, Any], name: Optional[str] = None) -> int:
        with self._lock:
            self.db.execute("UPDATE builds SET active=0")
            cur = self.db.execute("INSERT INTO builds(name, code, summary_json, created_at, active) VALUES(?,?,?,?,1)",
                                  (name or summary.get("archetype") or "build", code, json.dumps(summary), time.time()))
            self.db.commit()
            return int(cur.lastrowid)

    def active_build(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.db.execute("SELECT * FROM builds WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
        if not row:
            return None
        return {"id": row["id"], "name": row["name"], "code": row["code"],
                "summary": json.loads(row["summary_json"] or "{}"), "created_at": row["created_at"]}

    # ---------------------------------------------------------------- searches
    def save_search(self, league: str, qhash: str, request: Dict[str, Any], query: Dict[str, Any],
                    search_id: str, total: int, link: str, listings: List[Dict[str, Any]]) -> int:
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO searches(created_at, league, query_hash, request_json, query_json, search_id, total, link)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (time.time(), league, qhash, json.dumps(request), json.dumps(query), search_id, total, link))
            pk = int(cur.lastrowid)
            for pos, r in enumerate(listings):
                if not isinstance(r, dict):
                    continue
                lst = r.get("listing") if isinstance(r.get("listing"), dict) else {}
                price = lst.get("price") if isinstance(lst.get("price"), dict) else {}
                self.db.execute("INSERT OR REPLACE INTO listings VALUES(?,?,?,?,?,?)",
                                (pk, pos, str(r.get("id", pos)), json.dumps(strip_sensitive(r)),
                                 price.get("amount"), price.get("currency")))
            self.db.commit()
            return pk

    def cached_search(self, qhash: str, ttl_s: float) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self.db.execute("SELECT * FROM searches WHERE query_hash=? AND created_at>=? ORDER BY id DESC LIMIT 1",
                                  (qhash, time.time() - ttl_s)).fetchone()
            if not row:
                return None
            ls = self.db.execute("SELECT raw_json FROM listings WHERE search_pk=? ORDER BY position",
                                 (row["id"],)).fetchall()
        return {"pk": row["id"], "search_id": row["search_id"], "total": row["total"], "link": row["link"],
                "created_at": row["created_at"], "listings": [json.loads(l["raw_json"]) for l in ls]}

    def recent_searches(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT id, created_at, league, query_hash, request_json, total, link FROM searches "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


    # ---------------------------------------------------------------- snapshots (Progress module history)
    def add_snapshot(self, source: str, snap: Dict[str, Any], character: Optional[str] = None,
                     needs: Optional[List[Dict[str, Any]]] = None, note: str = "", code: Optional[str] = None) -> int:
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO snapshots(created_at, source, character, level, class, ascendancy, archetype, stats_json,"
                " items_json, needs_json, note, code) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (time.time(), source, character, snap.get("level"), snap.get("class"), snap.get("ascendancy"),
                 snap.get("archetype"), json.dumps(snap.get("stats", {})), json.dumps(snap.get("items", {})),
                 json.dumps(needs or []), note, code))
            self.db.commit()
            return int(cur.lastrowid)

    def snapshots(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT id, created_at, source, character, level, ascendancy, archetype, note, "
                                   "code IS NOT NULL AS has_code FROM snapshots ORDER BY created_at DESC, id DESC LIMIT ?",
                                   (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["has_code"] = bool(d["has_code"])
            out.append(d)
        return out

    def snapshot(self, sid: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            r = self.db.execute("SELECT * FROM snapshots WHERE id=?", (int(sid),)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("stats_json", "items_json", "needs_json"):
            d[k[:-5]] = json.loads(d.pop(k) or "null")
        return d

    # ---------------------------------------------------------------- price check history
    def add_price_check(self, e: Dict[str, Any]) -> None:
        with self._lock:
            self.db.execute("INSERT INTO price_checks(created_at, item, rarity, kind, title, lines_json, ex, stack, league)"
                            " VALUES(?,?,?,?,?,?,?,?,?)",
                            (e.get("ts", time.time()), e.get("item"), e.get("rarity"), e.get("kind"), e.get("title"),
                             json.dumps(e.get("lines", [])), e.get("ex"), e.get("stack", 1), e.get("league")))
            self.db.execute("DELETE FROM price_checks WHERE id NOT IN (SELECT id FROM price_checks ORDER BY id DESC LIMIT 500)")
            self.db.commit()

    def price_checks(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT * FROM price_checks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["lines"] = json.loads(d.pop("lines_json") or "[]")
            out.append(d)
        return out

    # ---------------------------------------------------------------- what-if plan (one active plan)
    def get_plan(self) -> List[Dict[str, Any]]:
        with self._lock:
            row = self.db.execute("SELECT changes_json FROM plans WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["changes_json"]) if row else []

    def save_plan(self, changes: List[Dict[str, Any]], name: str = "plan") -> None:
        data = json.dumps(strip_sensitive(changes))
        with self._lock:
            row = self.db.execute("SELECT id FROM plans WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                self.db.execute("UPDATE plans SET changes_json=?, updated_at=? WHERE id=?", (data, time.time(), row["id"]))
            else:
                self.db.execute("INSERT INTO plans(name, changes_json, updated_at, active) VALUES(?,?,?,1)",
                                (name, data, time.time()))
            self.db.commit()

    # ---------------------------------------------------------------- saved Ask Claude chats (v0.4.6)
    def save_chat(self, chat_id: Optional[int], title: str, api_messages: List[Dict[str, Any]],
                  ui: List[Dict[str, Any]], model: Optional[str] = None) -> int:
        """Insert (chat_id None) or update a chat; returns its id."""
        now = time.time()
        a, u = json.dumps(api_messages, default=str), json.dumps(ui, default=str)
        with self._lock:
            if chat_id is not None and self.db.execute("SELECT 1 FROM chats WHERE id=?", (int(chat_id),)).fetchone():
                self.db.execute("UPDATE chats SET api_json=?, ui_json=?, updated_at=?, model=? WHERE id=?",
                                (a, u, now, model, int(chat_id)))
                cid = int(chat_id)
            else:
                cur = self.db.execute("INSERT INTO chats(title, created_at, updated_at, model, api_json, ui_json) "
                                      "VALUES(?,?,?,?,?,?)", (title or "Chat", now, now, model, a, u))
                cid = int(cur.lastrowid)
            self.db.commit()
        return cid

    def list_chats(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self.db.execute("SELECT id, title, created_at, updated_at, model FROM chats "
                                   "ORDER BY updated_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def get_chat(self, chat_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            r = self.db.execute("SELECT * FROM chats WHERE id=?", (int(chat_id),)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["api_messages"] = json.loads(d.pop("api_json") or "[]")
        d["ui"] = json.loads(d.pop("ui_json") or "[]")
        return d

    def rename_chat(self, chat_id: int, title: str) -> bool:
        title = " ".join(str(title or "").split())[:120]
        if not title:
            raise ValueError("Give the chat a name.")
        with self._lock:
            n = self.db.execute("UPDATE chats SET title=? WHERE id=?", (title, int(chat_id))).rowcount
            self.db.commit()
        return n > 0

    def delete_chat(self, chat_id: int) -> bool:
        with self._lock:
            n = self.db.execute("DELETE FROM chats WHERE id=?", (int(chat_id),)).rowcount
            self.db.commit()
        return n > 0

    def delete_all_chats(self) -> int:
        with self._lock:
            n = self.db.execute("DELETE FROM chats").rowcount
            self.db.commit()
            self.db.execute("VACUUM") if self.path != ":memory:" else None
        return n
