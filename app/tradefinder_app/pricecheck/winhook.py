"""Windows-only glue for the price check hotkey. Imported lazily; never imported in tests.

Rules (same as the AHK script):
  * The hotkey only acts while a Path of Exile window is the foreground window; in every
    other program the key behaves normally (we don't suppress it there).
  * One physical key press -> exactly ONE Ctrl+C. Key repeat and injected (synthetic) key
    events are ignored, so nothing we or other software send can trigger a copy.
  * The previous clipboard contents are restored afterwards.
  * No OCR, no memory reading, no other input.

Libraries: pynput (low-level keyboard hook with per-event suppression + Ctrl+C sender)
and ctypes for focus check / clipboard.
"""
from __future__ import annotations

import ctypes
import os
import queue
import re
import threading
import time
from ctypes import wintypes
from typing import Callable, List, Optional, Tuple

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

POE_EXE_RX = re.compile(r"^PathOfExile\w*\.exe$", re.I)
WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, WM_SYSKEYUP = 0x100, 0x104, 0x101, 0x105
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
# GDI / non-HGLOBAL clipboard formats we can't copy byte-for-byte (skipped on restore)
_GDI_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL


# ----------------------------------------------------------------------------- focus
def foreground_process_name() -> Tuple[str, str]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    title_buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title_buf, 512)
    h = kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", title_buf.value
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value), title_buf.value
        return "", title_buf.value
    finally:
        kernel32.CloseHandle(h)


def is_poe_focused(title_must_contain: str = "") -> bool:
    try:
        exe, title = foreground_process_name()
        if not POE_EXE_RX.match(exe or ""):
            return False
        return not title_must_contain or title_must_contain in title
    except Exception:
        return False


def cursor_pos() -> Tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


# ----------------------------------------------------------------------------- clipboard
def _open_clipboard(retries: int = 10) -> bool:
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def clipboard_snapshot() -> List[Tuple[int, bytes]]:
    """Copy every HGLOBAL-based clipboard format (text, HTML, files, ...). GDI formats are skipped."""
    out: List[Tuple[int, bytes]] = []
    if not _open_clipboard():
        return out
    try:
        fmt = 0
        while True:
            fmt = user32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in _GDI_FORMATS:
                continue
            h = user32.GetClipboardData(fmt)
            if not h:
                continue
            size = kernel32.GlobalSize(h)
            p = kernel32.GlobalLock(h)
            if not p:
                continue
            try:
                out.append((fmt, ctypes.string_at(p, size)))
            finally:
                kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()
    return out


def clipboard_restore(snap: List[Tuple[int, bytes]]) -> None:
    if not _open_clipboard():
        return
    try:
        user32.EmptyClipboard()
        for fmt, data in snap:
            h = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, data, len(data))
            kernel32.GlobalUnlock(h)
            user32.SetClipboardData(fmt, h)      # the system owns h now
    finally:
        user32.CloseClipboard()


def clipboard_clear() -> None:
    if _open_clipboard():
        user32.EmptyClipboard()
        user32.CloseClipboard()


def clipboard_text() -> str:
    if not _open_clipboard():
        return ""
    try:
        h = user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    data = (text + "\0").encode("utf-16-le")
    clipboard_restore([(CF_UNICODETEXT, data)])


def copy_item_text(send_ctrl_c: Callable[[], None], timeout: float = 0.6) -> str:
    """Save clipboard, send ONE Ctrl+C, wait for text, restore clipboard."""
    saved = clipboard_snapshot()
    clipboard_clear()
    seq = user32.GetClipboardSequenceNumber()
    send_ctrl_c()
    text, deadline = "", time.monotonic() + timeout
    while time.monotonic() < deadline:
        if user32.GetClipboardSequenceNumber() != seq:
            text = clipboard_text()
            if text:
                break
        time.sleep(0.02)
    clipboard_restore(saved)
    return text


# ----------------------------------------------------------------------------- hotkey
_VK = {f"f{i}": 0x6F + i for i in range(1, 25)}
_VK.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
_VK.update({"insert": 0x2D, "home": 0x24, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "delete": 0x2E,
            "pause": 0x13, "scrolllock": 0x91, "`": 0xC0, "backtick": 0xC0})
_MOD_VK = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}


def parse_hotkey(spec: str) -> Tuple[int, Tuple[str, ...]]:
    """'F1', 'ctrl+d', 'alt+q', 'shift+f2' -> (vk, modifiers). Raises ValueError."""
    parts = [p.strip().lower() for p in (spec or "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    *mods, key = parts
    mods = tuple("ctrl" if m == "control" else m for m in mods)
    for m in mods:
        if m not in _MOD_VK:
            raise ValueError(f"unknown modifier {m!r}")
    if key not in _VK:
        raise ValueError(f"unsupported key {key!r} (use F1–F24, a letter/digit, or Insert/Home/…)")
    return _VK[key], mods


def _mods_down(mods: Tuple[str, ...]) -> bool:
    def down(vk):
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)
    want = set(mods)
    for m, vk in _MOD_VK.items():
        is_down = down(vk) or (m == "win" and down(0x5C))
        if (m in want) != is_down:
            return False
    return True


class HotkeyController:
    """Low-level hook (pynput) that fires on_trigger() once per physical press while PoE is focused."""

    def __init__(self, spec: str, on_trigger: Callable[[], None], title_must_contain: str = "",
                 on_state: Optional[Callable[[dict], None]] = None):
        self.vk, self.mods = parse_hotkey(spec)
        self.spec = spec
        self.on_trigger = on_trigger
        self.title_must_contain = title_must_contain
        self.on_state = on_state or (lambda s: None)
        self._down = False
        self._listener = None
        self._q: "queue.Queue[None]" = queue.Queue()
        self._worker = threading.Thread(target=self._run_worker, daemon=True, name="pricecheck-worker")

    def _filter(self, msg, data):
        if data.vkCode != self.vk:
            return True
        if data.flags & 0x12:                     # LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED: not a real key press
            return True
        if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
            if not (_mods_down(self.mods) and is_poe_focused(self.title_must_contain)):
                return True                         # other programs: key works as normal
            if not self._down:                       # ignore auto-repeat while held
                self._down = True
                self._q.put(None)
            self._listener.suppress_event()          # the game doesn't also see the hotkey
        elif msg in (WM_KEYUP, WM_SYSKEYUP):
            was = self._down
            self._down = False
            if was:
                self._listener.suppress_event()
        return True

    def _run_worker(self):
        while True:
            self._q.get()
            try:
                self.on_trigger()
            except Exception:
                pass

    def start(self) -> None:
        from pynput import keyboard
        self._listener = keyboard.Listener(win32_event_filter=self._filter)
        self._listener.start()
        self._worker.start()
        self.on_state({"active": True, "key": self.spec, "message": f"Listening for {self.spec} in Path of Exile"})

    def stop(self) -> None:
        if self._listener:
            self._listener.stop()
        self.on_state({"active": False, "key": self.spec, "message": "Stopped"})


def send_ctrl_c() -> None:
    from pynput.keyboard import Controller, Key
    kb = Controller()
    with kb.pressed(Key.ctrl):
        kb.press("c")
        kb.release("c")
