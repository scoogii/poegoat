"""Rotating log file: %LOCALAPPDATA%\\PoeGoat\\logs\\poegoat.log (1 MB x 3).

Unexpected errors are logged with full tracebacks. A filter scrubs anything cookie- or key-shaped
from every record, and response bodies are never logged. With Settings → "Debug logging" on, the
last raw search/fetch responses also go to logs/last_fetch.json, with account and character names
redacted (dump_last_fetch)."""
from __future__ import annotations

import json
import logging
import logging.handlers
import re
from pathlib import Path
from typing import Any, Dict, Optional

LOG_NAME = "poegoat"
log = logging.getLogger(LOG_NAME)

_SECRET_RX = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{6,}"), "sk-ant-…"),
    (re.compile(r"(?i)\b(POESESSID|POETOKEN|cf_clearance|__cf_bm|_cfuvid)\s*[=:]\s*[^;\s,'\"]+"), r"\1=…"),
    (re.compile(r"(?i)(x-api-key|authorization|cookie)(['\"]?\s*[:=]\s*['\"]?)[^'\"\n,}]+"), r"\1\2…"),
]


def scrub(text: Any) -> str:
    s = str(text)
    for rx, rep in _SECRET_RX:
        s = rx.sub(rep, s)
    return s


class _ScrubFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        record.msg, record.args = scrub(msg), ()
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = scrub(record.exc_text)
        return True


_state: Dict[str, Any] = {"dir": None, "handler": None}


def setup(data_dir: Path, debug: bool = False) -> Path:
    """Idempotent. Returns the logs folder."""
    d = Path(data_dir) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    if _state["dir"] != d:
        if _state["handler"] is not None:
            log.removeHandler(_state["handler"])
            _state["handler"].close()
        h = logging.handlers.RotatingFileHandler(d / "poegoat.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        h.addFilter(_ScrubFilter())
        log.addHandler(h)
        log.propagate = False
        _state.update(dir=d, handler=h)
    log.setLevel(logging.DEBUG if debug else logging.INFO)
    return d


def shutdown() -> None:
    """Close the log file (Windows can't delete or move an open file)."""
    h = _state["handler"]
    if h is not None:
        log.removeHandler(h)
        h.close()
    _state.update(dir=None, handler=None)


def logs_dir() -> Optional[Path]:
    return _state["dir"]


def set_debug(on: bool) -> None:
    log.setLevel(logging.DEBUG if on else logging.INFO)


def tail(n: int = 200) -> str:
    d = logs_dir()
    if not d or not (d / "poegoat.log").is_file():
        return "(no log yet)"
    lines = (d / "poegoat.log").read_text(encoding="utf-8", errors="replace").splitlines()
    return scrub("\n".join(lines[-n:]))


_NAME_KEYS = {"name", "lastCharacterName", "accountName", "account_name", "seller", "character"}


def redact_accounts(obj: Any, _parent: str = "") -> Any:
    """Listing JSON with seller account/character names replaced (keeps item names)."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if _parent == "account" and k in ("name", "lastCharacterName"):
                out[k] = "<redacted>"
            elif k in _NAME_KEYS - {"name"}:
                out[k] = "<redacted>"
            elif any(s in k.lower() for s in ("token", "whisper", "hideout")):
                continue
            else:
                out[k] = redact_accounts(v, k)
        return out
    if isinstance(obj, list):
        return [redact_accounts(v, _parent) for v in obj]
    return obj


def dump_last_fetch(payload: Dict[str, Any]) -> Optional[Path]:
    """Debug mode only (the caller checks the setting). Overwrites logs/last_fetch.json."""
    d = logs_dir()
    if not d:
        return None
    p = d / "last_fetch.json"
    try:
        p.write_text(scrub(json.dumps(redact_accounts(payload), indent=1, default=str)), encoding="utf-8")
        return p
    except OSError:
        return None
