"""The single JS-facing API. The page calls `backend.call(method, args)`:
  * in the app:   window.pywebview.api.call(method, args)
  * in demo mode: POST /api/call {method, args}
Every method returns {"ok": true, "data": ...} or {"ok": false, "error": "...", "kind": "..."}.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import time
import traceback
from typing import Any, Dict

import webbrowser

from .. import GITHUB_REPO, __version__, applog, pob
from ..character import CLASS_NAMES, CharacterSyncError, class_name_warning
from ..context import AppContext
from ..pricecheck.parser import parse_item
from ..trade.cancel import Cancelled
from ..trade.client import TradeApiError
from ..trade.query import QueryError, SearchRequest, parse_request_text
from ..trade.ratelimit import RateLimitHalted
from ..trade.stats import slots_for_ui, stats_for_ui
from ..trade.transport import TransportError
from ..passives import TreeError
from ..pob_engine import PobEngineError
from ..updater import UpdateError
from ..assistant.claude_code import INSTALL_CMD, MODELS as ACCOUNT_MODELS
from ..assistant.claude_api import DEFAULT_MODEL, MODEL_IDS, MODELS, ClaudeApiError
from ..assistant.keystore import KeyFormatError, mask

_KIND = {QueryError: "input", pob.PobError: "input", CharacterSyncError: "sync", TradeApiError: "api",
         RateLimitHalted: "rate_limit", TransportError: "transport", UpdateError: "update",
         ClaudeApiError: "claude", KeyFormatError: "input", TreeError: "input", PobEngineError: "pob",
         ValueError: "input", Cancelled: "cancelled"}


def _limits_for_diagnostics(b: Dict[str, Any]) -> Dict[str, Any]:
    """Rate-limit state per policy (no bodies, no cookies): what the trade site allowed and what was used."""
    out: Dict[str, Any] = {"summary": b.get("text"), "waiting": b.get("waiting")}
    for k, p in (b.get("policies") or {}).items():
        out[k] = {"policy": p.get("policy"), "level": p.get("level"), "from_server": p.get("known"),
                  "429_in_a_row": p.get("consecutive_429"),
                  "windows": [f"{w['rule']} {w['used']}/{w['allowed']} (max {w['max']}) per {w['period']:g}s"
                              for w in p.get("windows") or []]}
    return out


class Api:
    def __init__(self, ctx: AppContext):
        self._ctx = ctx

    # pywebview exposes this one public method
    def call(self, method: str, args: Dict[str, Any] = None) -> Dict[str, Any]:
        fn = getattr(self, "_m_" + str(method), None)
        if fn is None:
            return {"ok": False, "error": f"Unknown method {method}", "kind": "bug"}
        try:
            return {"ok": True, "data": fn(**(args or {}))}
        except tuple(_KIND) as e:
            kind = next(k for t, k in _KIND.items() if isinstance(e, t))
            kind = getattr(e, "kind", kind) if isinstance(e, (TradeApiError, ClaudeApiError)) else kind
            return {"ok": False, "error": applog.scrub(e), "kind": kind}
        except Exception as e:
            applog.log.exception("API call %s failed", method)
            return {"ok": False, "error": applog.scrub(f"Unexpected error: {e}"), "kind": "bug",
                    "trace": applog.scrub(traceback.format_exc(limit=4))}

    # ------------------------------------------------------------------ state
    def _m_get_state(self) -> Dict[str, Any]:
        c = self._ctx
        s = c.storage.get_settings()
        s.pop("account_items", None)
        b = c.storage.active_build()
        return {"version": __version__, "demo": c.demo, "settings": s, "slots": slots_for_ui(), "stats": stats_for_ui(),
                "build": (b or {}).get("summary"), "has_build": b is not None, "scorer": c.scorer.status(),
                "signin": c.shell.signin_status() if c.shell else {"open": False},
                "prices": c.prices.status(), "now": time.time(), "class_names": CLASS_NAMES,
                "rates": c.trade.rates.get(), "claude": self._claude_status(),
                "platform": sys.platform, "voice_typing": os.name == "nt" or c.demo}

    def _m_save_settings(self, values: Dict[str, Any]) -> Dict[str, Any]:
        c = self._ctx
        before = c.storage.get_settings()
        s = c.trade.update_settings(values)
        if any(before.get(k) != s.get(k) for k in ("hotkey", "pricecheck_enabled", "window_title_must_contain")) and c.shell:
            s["_hotkey"] = c.shell.restart_hotkey()
        if before.get("debug_logging") != s.get("debug_logging"):
            applog.set_debug(bool(s.get("debug_logging")))
        if before.get("pricecheck_league") != s.get("pricecheck_league"):
            c.prices.refresh_soon()
        s.pop("account_items", None)
        s["_rates"] = c.trade.rates.get()
        warn = class_name_warning(s.get("character_name"))
        if warn:
            s["_warning"] = warn
        return s

    # ------------------------------------------------------------------ character
    def _m_character(self) -> Dict[str, Any]:
        return self._ctx.trade.character_overview()

    def _m_sync_character(self, mode: str = "account", code: str = None, character: str = None) -> Dict[str, Any]:
        return self._ctx.trade.sync_character(mode, code, character)

    def _m_save_pob(self, code: str) -> Dict[str, Any]:
        return self._ctx.trade.save_pob(code)

    def _m_add_reference(self, code: str, name: str = None) -> Dict[str, Any]:
        return self._ctx.trade.add_reference(code, name)

    def _m_remove_reference(self, name: str) -> Dict[str, Any]:
        return self._ctx.trade.remove_reference(name)

    # ------------------------------------------------------------------ what-if plan
    def _m_plan(self) -> Dict[str, Any]:
        return self._ctx.trade.plan_state()

    def _m_plan_add_listing(self, listing_id: str, slot: str = None) -> Dict[str, Any]:
        return self._ctx.trade.plan_add_listing(listing_id, slot)

    def _m_plan_add(self, change: Dict[str, Any]) -> Dict[str, Any]:
        return self._ctx.trade.plan_add(change)

    def _m_plan_remove(self, index: int) -> Dict[str, Any]:
        return self._ctx.trade.plan_remove(index)

    def _m_plan_clear(self) -> Dict[str, Any]:
        return self._ctx.trade.plan_clear()

    # ------------------------------------------------------------------ clipboard PoB code
    def _m_clipboard_pob(self) -> Dict[str, Any]:
        sh = self._ctx.shell
        if not sh or not hasattr(sh, "read_clipboard"):
            return {"found": False}
        return self._ctx.trade.check_clipboard_pob(sh.read_clipboard())

    def _m_clipboard_pob_apply(self, hash: str) -> Dict[str, Any]:
        return self._ctx.trade.apply_clipboard_pob(self._ctx.shell.read_clipboard(), hash)

    def _m_clipboard_pob_dismiss(self, hash: str) -> bool:
        self._ctx.trade.dismiss_clipboard_pob(hash)
        return True

    # ------------------------------------------------------------------ trade finder
    def _m_parse_request(self, text: str, base: Dict[str, Any] = None) -> Dict[str, Any]:
        req, notes = parse_request_text(text, SearchRequest.from_dict(base) if base else None)
        return {"request": req.to_dict(), "notes": notes}

    def _m_preview_query(self, request: Dict[str, Any]) -> Dict[str, Any]:
        return self._ctx.trade.preview(request)

    def _m_start_search(self, request: Dict[str, Any]) -> Dict[str, Any]:
        r = self._ctx.trade.start_search(request)
        if "error" in r:
            raise QueryError(r["error"])
        return r

    def _m_job_status(self, job_id: str) -> Dict[str, Any]:
        return self._ctx.trade.job_status(job_id)

    def _m_cancel_search(self, job_id: str = None) -> Dict[str, Any]:
        """Cancel button / Esc: returns at once; queued requests are dropped, a fetch is aborted."""
        return self._ctx.trade.cancel_search(job_id)

    def _m_load_more(self, job_id: str) -> Dict[str, Any]:
        r = self._ctx.trade.load_more(job_id)
        if "error" in r:
            raise QueryError(r["error"])
        return r

    def _m_trade_budget(self) -> Dict[str, Any]:
        return self._ctx.trade.trade_budget()

    def _m_slot_picker(self) -> Dict[str, Any]:
        return self._ctx.trade.slot_picker()

    def _m_recent_searches(self) -> Any:
        return self._ctx.trade.recent_searches(10)

    def _m_item_names(self) -> Dict[str, Any]:
        """Item search typeahead: base types from the scorer, unique names from poe.ninja when loaded."""
        db = getattr(self._ctx.prices, "db", None)
        uniques = list(getattr(db, "u_by_name", {}).values()) if db is not None else []
        return self._ctx.trade.item_names(uniques)

    def _m_load_leagues(self) -> Any:
        return self._ctx.trade.load_leagues()

    # ------------------------------------------------------------------ links / sign-in
    def _m_open_link(self, url: str, where: str = None) -> str:
        where = where or self._ctx.storage.get_settings().get("open_links_in", "browser")
        if not url.startswith("https://www.pathofexile.com/trade2/"):
            raise QueryError("Only trade-site search links can be opened from here")
        return self._ctx.shell.open_url(url, where)

    def _m_copy_text(self, text: str) -> bool:
        return self._ctx.shell.copy_text(text)

    def _m_open_signin(self) -> Dict[str, Any]:
        return self._ctx.shell.open_signin()

    def _m_signin_status(self) -> Dict[str, Any]:
        return self._ctx.shell.signin_status()

    def _m_sign_out(self) -> Dict[str, Any]:
        return self._ctx.shell.sign_out()

    # ------------------------------------------------------------------ price check
    def _m_prices(self) -> Dict[str, Any]:
        c = self._ctx
        return {"status": c.prices.status(), "history": c.storage.price_checks(30), "rates": c.trade.rates.get()}

    def _m_rates(self) -> Dict[str, Any]:
        return self._ctx.trade.rates.get()

    def _m_prices_refresh(self) -> Dict[str, Any]:
        self._ctx.prices.refresh_soon()
        return self._ctx.prices.status()

    def _m_price_check_text(self, text: str) -> Dict[str, Any]:
        """Paste item text in the app instead of using the hotkey (also handy for testing)."""
        return self._ctx.prices.check_text(text).to_dict()

    def _m_restart_hotkey(self) -> Dict[str, Any]:
        return self._ctx.shell.restart_hotkey()

    # ------------------------------------------------------------------ updates
    def _m_update_check(self, force: bool = False) -> Dict[str, Any]:
        """Startup (force=False: cached for 6 h) and the Settings button (force=True)."""
        return self._ctx.updater.check(force=bool(force))

    def _m_update_install(self) -> Dict[str, Any]:
        """Download + SHA-256-verify the installer, start it, then quit so it can replace the app."""
        u = self._ctx.updater
        path = u.download()
        u.launch_installer(path)
        if self._ctx.shell and hasattr(self._ctx.shell, "quit_app"):
            self._ctx.shell.quit_app()
        return {"installing": True, "file": path.name}

    # ------------------------------------------------------------------ Ask Claude
    def _claude_status(self) -> Dict[str, Any]:
        c = self._ctx
        st = c.keys.status()            # {has_key, masked, backend}: the key itself never reaches the page
        m = c.storage.get_settings().get("claude_model") or DEFAULT_MODEL
        st.update({"provider": c.claude.provider(), "account_models": ACCOUNT_MODELS,
                   "account_model": c.storage.get_settings().get("claude_account_model") or "sonnet",
                   "model": m if m in MODEL_IDS else DEFAULT_MODEL, "models": MODELS,
                   "console_url": "https://console.anthropic.com/"})
        return st

    # ---------------------------------------------------------- PoeGoat in the Claude desktop app (v0.7.0)
    def _m_connector_status(self) -> Dict[str, Any]:
        return self._ctx.connector.status()

    def _m_connector_set(self, on: bool) -> Dict[str, Any]:
        try:
            return self._ctx.connector.enable() if on else self._ctx.connector.disable()
        except (RuntimeError, ValueError, OSError) as e:
            raise QueryError(str(e))

    # ---------------------------------------------------------- Claude plan through Claude Code (v0.6.0)
    def _m_claude_account_status(self, refresh: bool = True) -> Dict[str, Any]:
        """Slow (starts claude twice), so the page asks for it separately."""
        code = self._ctx.claude.code
        st = code.status(refresh=refresh) if code else {"installed": False, "ready": False}
        st.pop("config_dir", None)
        st["install_cmd"] = INSTALL_CMD
        return st

    def _m_claude_account_signin(self) -> Dict[str, Any]:
        self._ctx.claude.code.open_sign_in()
        return {"ok": True}

    def _m_claude_set_provider(self, provider: str) -> Dict[str, Any]:
        if provider not in ("account", "api"):
            raise QueryError(f"Unknown choice {provider!r}")
        self._ctx.storage.set_settings({"claude_provider": provider})
        return self._claude_status()

    def _m_claude_status(self) -> Dict[str, Any]:
        return self._claude_status()

    def _m_claude_test(self, key: str = None, model: str = None) -> Dict[str, Any]:
        """Test a typed key (not saved) or the saved one, against the chosen model. Costs no tokens."""
        from ..assistant.keystore import validate
        k = validate(key) if key else None
        m = model if model in MODEL_IDS else self._claude_status()["model"]
        r = self._ctx.claude.client.test_key(m, key=k)
        return {"ok": True, "model": r["display_name"], "masked": mask(k) if k else self._claude_status()["masked"]}

    def _m_claude_save_key(self, key: str, model: str = None) -> Dict[str, Any]:
        """Checks the key with Anthropic first; a key Anthropic rejects is not stored."""
        from ..assistant.keystore import validate
        k = validate(key)
        m = model if model in MODEL_IDS else self._claude_status()["model"]
        warning = None
        try:
            self._ctx.claude.client.test_key(m, key=k)
        except ClaudeApiError as e:
            if e.kind in ("auth", "permission", "bad_request"):
                raise
            warning = f"Saved, but couldn't test it now: {e}"
        backend = self._ctx.keys.set(k)
        st = self._claude_status()
        st.update({"saved_to": backend, "warning": warning})
        return st

    def _m_claude_remove_key(self) -> Dict[str, Any]:
        self._ctx.keys.delete()
        self._ctx.claude.clear()
        return self._claude_status()

    def _m_claude_set_model(self, model: str) -> Dict[str, Any]:
        if model in {m["id"] for m in ACCOUNT_MODELS}:
            self._ctx.storage.set_settings({"claude_account_model": model})
            return self._claude_status()
        if model not in MODEL_IDS:
            raise QueryError(f"Unknown model {model!r}")
        self._ctx.storage.set_settings({"claude_model": model})
        return self._claude_status()

    def _m_chat_send(self, text: str = "", images: Any = None) -> Dict[str, Any]:
        if self._ctx.claude.provider() == "api" and not self._ctx.keys.get():
            raise QueryError("Add your Claude API key in Settings → Ask Claude first.")
        return self._ctx.claude.send(text, images)

    def _m_chat_poll(self) -> Dict[str, Any]:
        return self._ctx.claude.poll()

    def _m_chat_stop(self) -> Dict[str, Any]:
        return self._ctx.claude.stop()

    def _m_chat_clear(self) -> Dict[str, Any]:
        return self._ctx.claude.clear()

    # saved chats (v0.4.6)
    def _m_chat_list(self) -> Dict[str, Any]:
        return self._ctx.claude.list_chats()

    def _m_chat_open(self, chat_id: int) -> Dict[str, Any]:
        return self._ctx.claude.open_chat(chat_id)

    def _m_chat_rename(self, chat_id: int, title: str) -> Dict[str, Any]:
        return self._ctx.claude.rename_chat(chat_id, title)

    def _m_chat_delete(self, chat_id: int) -> Dict[str, Any]:
        return self._ctx.claude.delete_chat(chat_id)

    def _m_chat_delete_all(self) -> Dict[str, Any]:
        return self._ctx.claude.delete_all_chats()

    def _m_voice_typing(self) -> Dict[str, Any]:
        """🎤: Windows voice typing (Win+H) into the focused chat box; only on Windows and only while PoeGoat
        is the foreground window."""
        from .voice import start_voice_typing
        if self._ctx.demo:
            return {"ok": True, "demo": True, "message": "Demo mode: would start Windows voice typing (Win+H)"}
        return start_voice_typing()

    # ------------------------------------------------------------------ diagnostics
    def _m_diagnostics(self) -> str:
        """Text the user can paste into a bug report. No account names, cookies, keys or listings."""
        c = self._ctx
        s = c.storage.get_settings()
        safe = {k: v for k, v in s.items() if k not in ("account_name", "character_name", "account_items",
                                                        "last_request")}
        try:
            import webview  # noqa: F401
            pwv = getattr(webview, "__version__", None) or getattr(getattr(webview, "_version", None), "__version__", "?")
        except Exception:
            pwv = "not installed"
        b = c.storage.active_build()
        info = {"poegoat": __version__, "frozen": bool(getattr(sys, "frozen", False)), "python": sys.version.split()[0],
                "os": platform.platform(), "pywebview": pwv, "demo": c.demo, "scorer": c.scorer.status(),
                "has_build": b is not None, "build": (b or {}).get("summary"),
                "signin": c.shell.signin_status() if c.shell else None, "prices": c.prices.status(),
                "trade_limits": _limits_for_diagnostics(c.trade.trade_budget()),
                "settings": safe, "logs": str(applog.logs_dir() or "")}
        last = (applog.logs_dir() / "last_fetch.json") if applog.logs_dir() else None
        info["last_fetch_saved"] = bool(last and last.is_file())
        if getattr(c, "pob", None) is not None:          # no paths: they contain the Windows user name
            st = c.pob.status()
            info["pob_engine"] = {k: st.get(k) for k in ("available", "missing", "running", "version", "last_error",
                                                         "starts", "calcs")}
        text = "PoeGoat diagnostics\n" + json.dumps(info, indent=1, default=str) + "\n\n--- last log lines ---\n" + applog.tail(150)
        return applog.scrub(text)

    def _m_open_logs(self) -> str:
        d = applog.logs_dir()
        if d and os.name == "nt":
            os.startfile(str(d))      # noqa: S606 (opens Explorer on our own folder)
            return "Opened the logs folder"
        return str(d or "")

    def _m_open_releases(self) -> str:
        webbrowser.open(f"https://github.com/{GITHUB_REPO}/releases/latest")
        return "Opened the download page in your browser"

    # ------------------------------------------------------------------ v0.4.4: character sheet, Path of Building
    def _m_character_sheet(self, section: str = "all") -> Dict[str, Any]:
        """The full character sheet (items in every slot incl. weapon set 2, skills, passives, stats, config)."""
        prof = self._ctx.trade.profile()
        sheet = self._ctx.scorer.character_sheet(prof, section) if prof is not None else None
        return {"has_build": prof is not None, "sheet": sheet}

    def _m_pob_listing_dps(self, listing_id: str, slot: Any = None) -> Dict[str, Any]:
        """Opt-in exact DPS change of one weapon listing from the last search (Path of Building headless)."""
        return self._ctx.pob.listing_dps(listing_id, slot)

    # ------------------------------------------------------------------ v0.4.6: passive tree, compare, respec
    def _m_passive_tree(self) -> Dict[str, Any]:
        """Character → Passive tree: areas, keystones, ascendancy, jewel sockets, points."""
        return self._ctx.tree.summary()

    def _m_compare_sources(self) -> Dict[str, Any]:
        """Builds the Compare view can diff against: reference builds and snapshots (with dates)."""
        return {"sources": self._ctx.tree.references(), "snapshots": self._ctx.trade.storage.snapshots(50)}

    def _m_build_diff(self, other: str, base: str = "me") -> Dict[str, Any]:
        """Tree / gear / skills / ascendancy / stats differences between `base` (default: you now) and `other`."""
        if not str(other or "").strip():
            raise QueryError("Pick a build to compare with, or paste a PoB code.")
        return self._ctx.tree.diff(other, base or "me")

    def _m_suggest_respec(self, goal: str = "balanced", reference: str = None) -> Dict[str, Any]:
        return self._ctx.tree.suggest(goal, reference or None)

    def _m_simulate_respec(self, add: Any = None, remove: Any = None, remove_orphans: bool = False) -> Dict[str, Any]:
        return self._ctx.tree.simulate(add or [], remove or [], None, bool(remove_orphans))

    def _m_pob_status(self) -> Dict[str, Any]:
        st = self._ctx.pob.status()
        return {k: st.get(k) for k in ("available", "missing", "running", "version", "last_error")}
