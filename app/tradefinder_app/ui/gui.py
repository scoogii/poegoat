"""pywebview shell (Windows / WebView2). Deliberately thin: all logic lives in service modules.

Windows:
  1. main      local HTML/JS UI (served by pywebview's built-in HTTP server from Python)
  2. sign-in   https://www.pathofexile.com/login — the user signs in and passes Cloudflare HIMSELF.
               Trade/character calls run as fetch() inside this page (see trade/transport.py).
  3. tooltip   frameless, always-on-top, non-activating, click-through price tooltip.
Not testable headlessly (no display); see tests/ for the logic behind it.
"""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from typing import Any, Dict, Optional

from .. import paths
from ..context import build_context
from ..trade.transport import WebviewFetchTransport
from .api import Api

LOGIN_URL = "https://www.pathofexile.com/login"
# Named mutex held while PoeGoat runs. The installer (installer/poegoat.iss) waits for it to
# disappear before upgrading, and a second copy of the app uses it to refuse to start (two copies
# would share one SQLite file and fight over the hotkey). Keep the name in sync with the .iss file.
APP_MUTEX = "PoeGoatAppMutex"
OFFSCREEN = (-32000, -32000)


class TooltipWindow:
    def __init__(self, webview_mod, settings):
        self.webview = webview_mod
        self.settings = settings
        self.win = webview_mod.create_window(
            "PoeGoat price", str(paths.web_dir() / "tooltip.html"), frameless=True, on_top=True, focus=False,
            width=380, height=110, x=OFFSCREEN[0], y=OFFSCREEN[1], resizable=False, easy_drag=False,
            background_color="#14151a")
        self._token = 0
        self._styled = False

    def _make_click_through(self) -> None:
        if self._styled or os.name != "nt":
            return
        try:   # ❓ unverified on a real PC: WS_EX_LAYERED|WS_EX_TRANSPARENT|WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE
            import ctypes
            hwnd = self.win.native.Handle.ToInt32()
            u = ctypes.windll.user32
            ex = u.GetWindowLongW(hwnd, -20)
            u.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x8000000)
            u.SetLayeredWindowAttributes(hwnd, 0, 255, 2)
            self._styled = True
        except Exception:
            pass

    def show(self, data: Dict[str, Any]) -> None:
        from ..pricecheck.winhook import cursor_pos
        self._make_click_through()
        x0, y0 = cursor_pos()
        try:
            size = self.win.evaluate_js(f"render({json.dumps(data)})")
            w, h = (size if isinstance(size, list) else json.loads(size))
            self.win.resize(int(w), int(h))
        except Exception:
            pass
        self.win.move(x0 + 18, y0 + 18)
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
        self.signin = None
        self.tooltip: Optional[TooltipWindow] = None
        self.hotkey = None

    # --- sign-in window -------------------------------------------------------
    def get_signin_window(self):
        return self.signin

    def open_signin(self) -> Dict[str, Any]:
        if self.signin is None:
            self.signin = self.webview.create_window("Path of Exile — sign in (PoeGoat)", LOGIN_URL,
                                                     width=1150, height=860)
            self.signin.events.closed += self._signin_closed
        else:
            self.signin.show()
        return {"open": True}

    def _signin_closed(self, *_):
        self.signin = None

    def signin_status(self) -> Dict[str, Any]:
        if self.signin is None:
            return {"open": False}
        try:   # 🟡 the logout-link selector is a guess at the site's markup
            r = self.signin.evaluate_js("JSON.stringify({url: location.href, host: location.hostname, "
                                        "logged_in: !!document.querySelector('a[href*=\"logout\"]')})")
            d = json.loads(r) if isinstance(r, str) else r
            d["open"] = True
            d["on_site"] = str(d.get("host", "")).endswith("pathofexile.com")
            return d
        except Exception as e:
            return {"open": True, "error": str(e)}

    # --- links / clipboard -------------------------------------------------------
    def open_url(self, url: str, where: str) -> str:
        if where == "signin":
            self.open_signin()
            self.signin.load_url(url)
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
    def quit_app(self) -> None:
        def bye():
            time.sleep(0.8)                      # let the API call return to the page first
            try:
                if self.hotkey:
                    self.hotkey.stop()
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
    import webview
    shell = WebviewShell(webview)
    ctx = build_context(WebviewFetchTransport(shell.get_signin_window))
    ctx.shell, shell.ctx = shell, ctx
    s = ctx.storage.get_settings()
    main = webview.create_window("PoeGoat", str(paths.web_dir() / "index.html"), js_api=Api(ctx),
                                 width=1440, height=900, min_size=(1100, 700), background_color="#0d0e11")
    shell.tooltip = TooltipWindow(webview, ctx.storage.get_settings)
    main.events.closed += lambda *_: os._exit(0)      # closing the main window quits everything

    def on_start():
        ctx.prices.start_background()
        shell.restart_hotkey()

    webview.start(on_start, http_server=True, debug=debug, private_mode=not s.get("remember_signin", True),
                  storage_path=str(paths.webview_profile_dir()))
