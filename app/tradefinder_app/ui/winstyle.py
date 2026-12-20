"""Windows-only window tweaks that make PoeGoat look like ONE application.

pywebview 6.2 has no option to hide a window from the taskbar, to give it an owner window, or to
set an AppUserModelID (checked in webview/window.py and platforms/winforms.py: create_window has
`focus` and `on_top` only). So this module does it with plain Win32 calls through ctypes:

  * tooltip:  WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, WS_EX_APPWINDOW removed  -> never in the taskbar,
              Alt+Tab or Task View, never takes focus. (Click-through is added separately.)
  * sign-in:  owned by the main window (GWLP_HWNDPARENT) -> no own taskbar button; it groups
              under PoeGoat's button and stays above the main window when shown.
  * process:  SetCurrentProcessExplicitAppUserModelID("PoeGoat.App") before any window exists,
              matching the Start-menu shortcut (installer/poegoat.iss), so Windows groups everything
              under one taskbar button.

Every function takes an optional `user32` / `shell32` object so the logic is unit-testable with
mocks (tests/test_winstyle.py). Nothing here raises: a failure only costs the cosmetic effect.
"""
from __future__ import annotations

import os
from typing import Any, Optional

APP_USER_MODEL_ID = "PoeGoat.App"      # keep in sync with AppUserModelID in installer/poegoat.iss

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
LWA_ALPHA = 0x2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_STYLE_ONLY = SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE


def tool_window_exstyle(ex: int, click_through: bool = False) -> int:
    """New extended style for a window that must never appear in the taskbar / Alt+Tab."""
    ex = (int(ex) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) & ~WS_EX_APPWINDOW
    if click_through:
        ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT
    return ex & 0xFFFFFFFF


def owned_exstyle(ex: int) -> int:
    """An owned window must not force its own taskbar button."""
    return (int(ex) & ~WS_EX_APPWINDOW) & 0xFFFFFFFF


def _user32(user32: Any = None) -> Any:
    if user32 is not None:
        return user32
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    ptr = ctypes.c_ssize_t
    # The *Ptr variants exist on 64-bit Windows only; 32-bit user32 exports the plain ones.
    get = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
    set_ = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
    get.argtypes, get.restype = [wintypes.HWND, ctypes.c_int], ptr
    set_.argtypes, set_.restype = [wintypes.HWND, ctypes.c_int, ptr], ptr
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, wintypes.UINT]
    u.SetWindowPos.restype = wintypes.BOOL
    u.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]

    class _U:   # uniform names whatever the bitness
        GetWindowLongPtrW = get
        SetWindowLongPtrW = set_
        SetWindowPos = u.SetWindowPos
        SetLayeredWindowAttributes = u.SetLayeredWindowAttributes
    return _U


def hwnd_of(window: Any) -> Optional[int]:
    """HWND of a pywebview window on WinForms (window.native is the Form)."""
    try:
        h = window.native.Handle
        return int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h.ToInt32())
    except Exception:
        return None


def make_tool_window(hwnd: Optional[int], click_through: bool = False, user32: Any = None) -> bool:
    """Hide a window from the taskbar, Alt+Tab and Task View (and optionally make it click-through)."""
    u = _user32(user32)
    if u is None or not hwnd:
        return False
    try:
        ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, tool_window_exstyle(ex, click_through))
        if click_through:
            u.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_STYLE_ONLY)   # apply the new frame/style now
        return True
    except Exception:
        return False


def set_owner(hwnd: Optional[int], owner_hwnd: Optional[int], user32: Any = None) -> bool:
    """Make `owner_hwnd` the owner of `hwnd`: one taskbar button, owned window stays on top of it."""
    u = _user32(user32)
    if u is None or not hwnd or not owner_hwnd:
        return False
    try:
        ex = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, owned_exstyle(ex))
        u.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, owner_hwnd)
        u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_STYLE_ONLY)
        return True
    except Exception:
        return False


def set_app_user_model_id(app_id: str = APP_USER_MODEL_ID, shell32: Any = None) -> bool:
    """Call before creating any window so they all group under one taskbar button."""
    if shell32 is None:
        if os.name != "nt":
            return False
        import ctypes
        shell32 = ctypes.windll.shell32
    try:
        return shell32.SetCurrentProcessExplicitAppUserModelID(app_id) == 0   # S_OK
    except Exception:
        return False
