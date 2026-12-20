"""Where the user's Anthropic API key lives. Never in SQLite or JSON settings, never logged.

1. Windows Credential Manager through the `keyring` package (service "PoeGoat").
2. If keyring is unavailable: a DPAPI-encrypted file in the app data folder
   (CryptProtectData, current-user scope: only this Windows account can decrypt it).
3. Elsewhere (Linux/macOS dev runs without a keyring backend): memory only, gone at exit.

The page only ever sees the masked form, e.g. "sk-ant-…a1b2".
"""
from __future__ import annotations

import base64
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Optional

SERVICE = "PoeGoat"
USERNAME = "anthropic-api-key"
DPAPI_FILE = "claude_key.dpapi"
_ENTROPY = b"PoeGoat Ask Claude v1"
KEY_RX = re.compile(r"^sk-ant-[A-Za-z0-9_\-]{16,300}$")


class KeyFormatError(ValueError):
    """Bad key format (message never contains the key)."""


def mask(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    return f"sk-ant-…{key[-4:]}" if len(key) >= 12 else "sk-ant-…"


def validate(key: str) -> str:
    k = (key or "").strip()
    if not k:
        raise KeyFormatError("Paste your Claude API key first.")
    if not k.startswith("sk-ant-"):
        raise KeyFormatError("That doesn't look like a Claude API key (they start with sk-ant-). "
                        "Create one at console.anthropic.com → API keys.")
    if not KEY_RX.match(k):
        raise KeyFormatError("That key has unexpected characters or length. Copy it again from console.anthropic.com.")
    return k


def redact(text: Any, key: Optional[str]) -> str:
    """Removes the key (and anything key-shaped) from a string before it can be shown or logged."""
    s = str(text)
    if key:
        s = s.replace(key, mask(key) or "sk-ant-…")
    return re.sub(r"sk-ant-[A-Za-z0-9_\-]{8,}", "sk-ant-…", s)


# ------------------------------------------------------------------------------------- DPAPI
class Dpapi:
    """CryptProtectData / CryptUnprotectData via ctypes (Windows only)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        self.ct, self.BLOB = ctypes, BLOB
        self.crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        for fn in (self.crypt32.CryptProtectData, self.crypt32.CryptUnprotectData):
            fn.argtypes = [ctypes.POINTER(BLOB), ctypes.c_wchar_p, ctypes.POINTER(BLOB), ctypes.c_void_p,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(BLOB)]
            fn.restype = wintypes.BOOL
        self.kernel32.LocalFree.argtypes = [ctypes.c_void_p]

    def _blob(self, data: bytes):
        buf = self.ct.create_string_buffer(data, len(data))
        return self.BLOB(len(data), self.ct.cast(buf, self.ct.POINTER(self.ct.c_char))), buf

    def _call(self, fn, data: bytes) -> bytes:
        inp, _b1 = self._blob(data)
        ent, _b2 = self._blob(_ENTROPY)
        out = self.BLOB()
        if not fn(self.ct.byref(inp), None, self.ct.byref(ent), None, None, 0x1, self.ct.byref(out)):  # UI_FORBIDDEN
            raise OSError("DPAPI call failed")
        try:
            return self.ct.string_at(out.pbData, out.cbData)
        finally:
            self.kernel32.LocalFree(out.pbData)

    def protect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptProtectData, data)

    def unprotect(self, data: bytes) -> bytes:
        return self._call(self.crypt32.CryptUnprotectData, data)


def _default_keyring():
    try:
        import keyring
        from keyring.backends import fail
        kr = keyring.get_keyring()
        if isinstance(kr, fail.Keyring):
            return None
        return keyring
    except Exception:
        return None


_UNSET = object()


class KeyStore:
    def __init__(self, data_dir: Path, keyring_mod: Any = _UNSET, dpapi: Any = _UNSET):
        self.path = Path(data_dir) / DPAPI_FILE
        self._keyring = _default_keyring() if keyring_mod is _UNSET else keyring_mod
        if dpapi is _UNSET:
            dpapi = None
            if os.name == "nt":
                try:
                    dpapi = Dpapi()
                except Exception:
                    dpapi = None
        self._dpapi = dpapi
        self._memory: Optional[str] = None
        self._cache: Optional[str] = None
        self._loaded = False
        self._lock = threading.Lock()

    @property
    def backend(self) -> str:
        if self._keyring is not None:
            return "Windows Credential Manager" if os.name == "nt" else "system keyring"
        if self._dpapi is not None:
            return "DPAPI-encrypted file"
        return "memory only (forgotten when PoeGoat closes)"

    def get(self) -> Optional[str]:
        with self._lock:
            if self._loaded:
                return self._cache
            key = None
            if self._keyring is not None:
                try:
                    key = self._keyring.get_password(SERVICE, USERNAME)
                except Exception:
                    key = None
            if key is None and self._dpapi is not None and self.path.is_file():
                try:
                    key = self._dpapi.unprotect(base64.b64decode(self.path.read_bytes())).decode("utf-8")
                except Exception:
                    key = None
            if key is None:
                key = self._memory
            self._cache, self._loaded = key, True
            return key

    def set(self, key: str) -> str:
        k = validate(key)
        with self._lock:
            stored = False
            if self._keyring is not None:
                try:
                    self._keyring.set_password(SERVICE, USERNAME, k)
                    stored = True
                    self._remove_file()                      # never keep two copies
                except Exception:
                    stored = False
            if not stored and self._dpapi is not None:
                tmp = self.path.with_suffix(".tmp")
                tmp.write_bytes(base64.b64encode(self._dpapi.protect(k.encode("utf-8"))))
                os.replace(tmp, self.path)
                stored = True
            if not stored:
                self._memory = k
            self._cache, self._loaded = k, True
        return self.backend

    def delete(self) -> None:
        with self._lock:
            if self._keyring is not None:
                try:
                    self._keyring.delete_password(SERVICE, USERNAME)
                except Exception:
                    pass
            self._remove_file()
            self._memory = None
            self._cache, self._loaded = None, True

    def _remove_file(self) -> None:
        try:
            self.path.unlink()
        except OSError:
            pass

    def status(self) -> dict:
        k = self.get()
        return {"has_key": bool(k), "masked": mask(k), "backend": self.backend}


class MemoryKeyStore(KeyStore):
    """For the demo server and tests."""

    def __init__(self, key: Optional[str] = None):
        super().__init__(Path("."), keyring_mod=None, dpapi=None)
        self._memory = key
