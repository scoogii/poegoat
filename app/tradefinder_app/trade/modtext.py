"""Mod lines from trade2 JSON as plain text.

The live PoE2 trade2 fetch API can put objects instead of strings into mod arrays (seen in v0.3.0:
AttributeError "'dict' object has no attribute 'strip'" during a ring search). Everything that
reads mod lines goes through here: str -> as is, dict -> its text/description/name field,
anything else -> str(); empty values are skipped."""
from __future__ import annotations

from typing import Any, List


def mod_text(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        for k in ("text", "description", "name", "value"):
            v = x.get(k)
            if isinstance(v, str) and v.strip():
                return v
        return ""
    if isinstance(x, (list, tuple)):
        return " ".join(mod_text(v) for v in x).strip()
    return str(x)


def mod_texts(lines: Any) -> List[str]:
    if lines is None:
        return []
    if not isinstance(lines, (list, tuple)):
        lines = [lines]
    return [t for t in (mod_text(x) for x in lines) if t.strip()]
