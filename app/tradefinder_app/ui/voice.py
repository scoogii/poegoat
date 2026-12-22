"""🎤 in Ask Claude: start Windows voice typing (Win+H) for the chat box.

Claude's own dictation isn't available to other apps, so PoeGoat uses the dictation built into Windows: the
page focuses the chat box, then this presses Win+H (keybd_event through ctypes). It only ever does that when the
user clicks the button, only on Windows, and only while PoeGoat's own window is in front, so the keys can never
land in the game or another app. The first use may ask the user to turn voice typing on in Windows settings.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, Optional

VK_LWIN = 0x5B
VK_H = 0x48
KEYEVENTF_KEYUP = 0x0002
TOOLTIP = "Windows voice typing (Win+H). First use may ask you to enable it in Windows settings."


def _user32() -> Any:
    import ctypes
    return ctypes.windll.user32          # type: ignore[attr-defined]


def foreground_is_ours(user32: Any, pid: Optional[int] = None) -> bool:
    """True when the foreground window belongs to this process (the PoeGoat window)."""
    import ctypes
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    owner = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
    return int(owner.value) == int(pid if pid is not None else os.getpid())


def start_voice_typing(user32: Any = None, is_windows: Optional[bool] = None,
                       is_ours: Optional[Callable[[Any], bool]] = None) -> Dict[str, Any]:
    """Press Win+H once. Returns {"ok", "message"}; never raises."""
    if not (os.name == "nt" if is_windows is None else is_windows):
        return {"ok": False, "message": "Voice typing uses Windows' own dictation (Win+H): Windows only."}
    try:
        u = user32 if user32 is not None else _user32()
        if not (is_ours or foreground_is_ours)(u):
            return {"ok": False, "message": "Click into PoeGoat first: voice typing only starts while PoeGoat is "
                                            "the active window."}
        u.keybd_event(VK_LWIN, 0, 0, 0)
        u.keybd_event(VK_H, 0, 0, 0)
        u.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
        u.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
        return {"ok": True, "message": "Listening: speak, then press the mic or Esc in the Windows panel to stop."}
    except Exception as e:                # ctypes missing, access denied...
        return {"ok": False, "message": f"Couldn't start Windows voice typing ({e.__class__.__name__}). "
                                        "Press Win+H yourself."}
