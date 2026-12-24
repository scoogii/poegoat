"""pywebview shell (Windows / WebView2). Deliberately thin: all logic lives in service modules.

Windows:
  1. main      local HTML/JS UI (served by pywebview's built-in HTTP server from Python)
  2. sign-in   https://www.pathofexile.com — the user signs in and passes Cloudflare HIMSELF.
               Trade/character calls run as fetch() inside this page (see trade/transport.py).
               One window per session, owned by the main window, hidden instead of closed;
               its state machine lives in ui/signin.py (unit-tested).
  3. tooltip   frameless, always-on-top, non-activating, click-through price tooltip. A tool
               window: never in the taskbar, Alt+Tab or Task View (ui/winstyle.py).
Not testable headlessly (no display); see tests/ for the logic behind it.
"""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from typing import Any, Dict, Optional

from .. import applog, __version__, paths
from ..context import build_context
from ..trade.transport import WebviewFetchTransport
from . import webcache, winstyle
from .api import Api
from .signin import START_URL, SigninController
# Named mutex held while PoeGoat runs. The installer (installer/poegoat.iss) waits for it to
# disappear before upgrading, and a second copy of the app uses it to refuse to start (two copies
# would share one SQLite file and fight over the hotkey). Keep the name in sync with the .iss file.
APP_MUTEX = "PoeGoatAppMutex"
OFFSCREEN = (-32000, -32000)


class TooltipWindow:
    """Created hidden; styled as a tool window while still hidden (so Windows never gives it a
    taskbar button, an Alt+Tab entry or a Task View thumbnail), shown only for a price.

    Between prices it is parked off-screen rather than WinForms-hidden: pywebview's show() calls
    Form.Activate(), and re-showing a hidden window for every F1 press could take focus away from
    the game. A parked tool window is invisible to the taskbar, Alt+Tab and Task View alike."""

    def __init__(self, webview_mod, settings):
        self.webview = webview_mod
        self.settings = settings
        self.win = webview_mod.create_window(
            "PoeGoat price", webcache.versioned(str(paths.web_dir() / "tooltip.html"), __version__),
            frameless=True, on_top=True, focus=False,
            width=380, height=110, x=OFFSCREEN[0], y=OFFSCREEN[1], resizable=False, easy_drag=False,
            hidden=True, background_color="#14151a")
        self.win.events.shown += self._style
        self._token = 0
        self._styled = False
        self._shown_once = False

    def _style(self) -> None:
        if self._styled or os.name != "nt":
            return
        self._styled = winstyle.make_tool_window(winstyle.hwnd_of(self.win), click_through=True)

    def _show_first_time(self) -> None:
        """The one pywebview show(): put the game back in front if Windows activated us anyway."""
        if self._shown_once:
            return
        self._shown_once = True
        prev = None
        if os.name == "nt":
            import ctypes
            prev = ctypes.windll.user32.GetForegroundWindow()
        self.win.show()
        if prev:
            import ctypes
            if ctypes.windll.user32.GetForegroundWindow() != prev:
                ctypes.windll.user32.SetForegroundWindow(prev)

    def show(self, data: Dict[str, Any]) -> None:
        from ..pricecheck.winhook import cursor_pos
        self._style()
        x0, y0 = cursor_pos()
        try:
            size = self.win.evaluate_js(f"render({json.dumps(data)})")
            w, h = (size if isinstance(size, list) else json.loads(size))
            self.win.resize(int(w), int(h))
        except Exception:
            pass
        self.win.move(x0 + 18, y0 + 18)
        self._show_first_time()
        self._token += 1
        tok = self._token
        s = self.settings()
        timeout, px = s.get("tooltip_timeout_ms", 6000) / 1000.0, s.get("tooltip_move_px", 40)

        def watch():
            start = time.monotonic()
            while tok == self._token:
                x, y = cursor_pos()
                if ((x - x0) ** 2 + (y - y0) ** 2) ** 0.5 > px or time.monotonic() - start > timeout:
                    if tok == self._token:
                        self.win.move(*OFFSCREEN)
                    return
                time.sleep(0.1)
        threading.Thread(target=watch, daemon=True).start()


class WebviewShell:
    def __init__(self, webview_mod):
        self.webview = webview_mod
        self.ctx = None
        self.main = None
        self.tooltip: Optional[TooltipWindow] = None
        self.hotkey = None
        self.signin = SigninController(self._create_signin_window, on_change=self._signin_changed)

    # --- sign-in window -------------------------------------------------------
    def _create_signin_window(self, hidden: bool):
        win = self.webview.create_window("Path of Exile — sign in (PoeGoat)", START_URL, width=1150, height=860,
                                         hidden=hidden)

        def own():       # one taskbar button: the sign-in window is owned by the main window
            if self.main is not None and self.main.events.shown.wait(20):
                winstyle.set_owner(winstyle.hwnd_of(win), winstyle.hwnd_of(self.main))
        win.events.shown += own
        return win

    def get_signin_window(self):
        return self.signin.get_window()

    def open_signin(self) -> Dict[str, Any]:
        return self.signin.open()

    def sign_out(self) -> Dict[str, Any]:
        return self.signin.sign_out()

    def signin_status(self) -> Dict[str, Any]:
        return self.signin.status()

    def _signin_changed(self, status: Dict[str, Any], event: Optional[str]) -> None:
        """Push the new state to the page at once (the status dot must not wait for a poll)."""
        if self.main is None:
            return
        try:
            self.main.evaluate_js(f"window.onSigninChange && window.onSigninChange({json.dumps(status)}, "
                                  f"{json.dumps(event)})")
        except Exception:
            pass

    # --- links / clipboard -------------------------------------------------------
    def open_url(self, url: str, where: str) -> str:
        if where == "signin":
            self.open_signin()
            self.signin.get_window().load_url(url)
            return "Opened in the sign-in window"
        webbrowser.open(url)
        return "Opened in your browser"

    def copy_text(self, text: str) -> bool:
        if os.name == "nt":
            from ..pricecheck.winhook import set_clipboard_text
            set_clipboard_text(text)
            return True
        return False

    # --- quit (used by the updater after it started the installer) ---------------------------
    def read_clipboard(self) -> Dict[str, Any]:
        """{seq, text}: seq changes whenever anything is copied (cheap to poll)."""
        if os.name != "nt":
            return {"seq": 0, "text": ""}
        from ..pricecheck import winhook
        return {"seq": int(winhook.user32.GetClipboardSequenceNumber()), "text": winhook.clipboard_text()}

    def quit_app(self) -> None:
        self.signin.shutdown()

        def bye():
            time.sleep(0.8)                      # let the API call return to the page first
            try:
                if self.hotkey:
                    self.hotkey.stop()
                self.ctx.connector.shutdown()
                self.ctx.claude.shutdown()       # the installer can't replace a running poegoat-mcp.exe
            finally:
                os._exit(0)
        threading.Thread(target=bye, daemon=True).start()

    # --- price check hotkey ---------------------------------------------------------
    def restart_hotkey(self) -> Dict[str, Any]:
        prices = self.ctx.prices
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey = None
        s = self.ctx.storage.get_settings()
        if not s.get("pricecheck_enabled", True):
            prices.hotkey_state = {"active": False, "key": s.get("hotkey"), "message": "Price check is turned off"}
            return prices.hotkey_state
        if os.name != "nt":
            prices.hotkey_state = {"active": False, "key": s.get("hotkey"), "message": "Hotkey needs Windows"}
            return prices.hotkey_state
        from ..pricecheck.winhook import HotkeyController, copy_item_text, send_ctrl_c

        def trigger():
            if not prices.db.loaded:                       # no prices -> don't even send Ctrl+C
                res = prices.not_loaded_result()
            else:
                res = prices.check_text(copy_item_text(send_ctrl_c))   # <- the ONE input per press
            if self.tooltip:
                self.tooltip.show(res.to_dict())

        def on_state(st):
            prices.hotkey_state = st
        try:
            self.hotkey = HotkeyController(s.get("hotkey") or "F1", trigger, s.get("window_title_must_contain") or "",
                                           on_state)
            self.hotkey.start()
        except Exception as e:
            prices.hotkey_state = {"active": False, "key": s.get("hotkey"), "message": f"Hotkey error: {e}"}
        return prices.hotkey_state


def acquire_single_instance(wait_s: float = 6.0):
    """Windows: hold APP_MUTEX for the app's lifetime. Returns the handle, or None if another
    PoeGoat keeps running (waits a few seconds first: right after an update the old copy may
    still be closing)."""
    if os.name != "nt":
        return True
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = ctypes.c_void_p
    deadline = time.monotonic() + wait_s
    while True:
        h = k.CreateMutexW(None, False, APP_MUTEX)
        if h and ctypes.get_last_error() != 183:          # 183 = ERROR_ALREADY_EXISTS
            return h
        if h:
            k.CloseHandle(ctypes.c_void_p(h))
        if time.monotonic() > deadline:
            return None
        time.sleep(0.3)


_INSTANCE = None   # keeps the mutex handle alive for the process lifetime


def run(debug: bool = False) -> None:
    global _INSTANCE
    _INSTANCE = acquire_single_instance()
    if not _INSTANCE:
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, "PoeGoat is already running. Look for its window or its "
                                             "taskbar button.", "PoeGoat", 0x40)
        return
    winstyle.set_app_user_model_id()      # before any window exists: one taskbar group
    import webview
    shell = WebviewShell(webview)
    ctx = build_context(WebviewFetchTransport(shell.get_signin_window))
    ctx.shell, shell.ctx = shell, ctx
    s = ctx.storage.get_settings()
    # After an update: drop WebView2's cached copies of the old UI (never cookies), and load every
    # UI file with ?v=<version> so a cached old app.js can't be used again (ui/webcache.py).
    webcache.clear_stale_ui_cache(paths.webview_profile_dir(), ctx.storage.get_settings, ctx.storage.set_settings,
                                  __version__)
    main = webview.create_window("PoeGoat", webcache.versioned(str(paths.web_dir() / "index.html"), __version__),
                                 js_api=Api(ctx),
                                 width=1440, height=900, min_size=(1100, 700), background_color="#0d0e11")
    shell.main = main
    shell.tooltip = TooltipWindow(webview, ctx.storage.get_settings)

    def quit_all(*_):
        try:
            ctx.connector.shutdown()
            ctx.claude.shutdown()           # stop a running Claude Code question and the tool bridge
        except Exception:
            pass
        shell.signin.shutdown()             # lets the sign-in window really close
        os._exit(0)
    main.events.closing += lambda: setattr(shell.signin, "quitting", True)
    main.events.closed += quit_all          # closing the main window quits everything

    def on_start():
        ctx.prices.start_background()
        if not s.get("connector_cleaned"):   # v0.5.0's entry in the Claude app no longer works: take it out once
            from ..mcp import desktop_config
            desktop_config.remove()
            ctx.storage.set_settings({"connector_cleaned": True})
        try:
            ctx.connector.start_if_enabled()  # the Claude desktop app may use PoeGoat's tools (Settings)
        except Exception as e:
            applog.log.warning("Claude app connector didn't start: %s", e)
        shell.restart_hotkey()
        if s.get("remember_signin", True) and s.get("signin_check_at_startup", True):
            shell.signin.start_hidden()     # a login saved in the WebView2 profile shows up by itself
        shell.signin.run_poller()

    icon = paths.app_icon()
    # remember_signin (default on): cookies persist in %LOCALAPPDATA%\PoeGoat\webview-profile.
    webview.start(on_start, http_server=True, debug=debug, private_mode=not s.get("remember_signin", True),
                  storage_path=str(paths.webview_profile_dir()), icon=str(icon) if icon else None)
