"""Path of Building code handling: decode, validate, summarise. Offline only."""
from __future__ import annotations

import base64
import re
import zlib
from dataclasses import asdict, dataclass
from typing import Optional


class PobError(ValueError):
    pass


@dataclass
class PobSummary:
    class_name: str
    ascendancy: str
    level: int
    archetype: Optional[str] = None

    def to_dict(self):
        return asdict(self)


def normalise_code(text: str) -> str:
    """Accept a raw code (with whitespace/newlines) or XML; return the trimmed input."""
    t = (text or "").strip()
    if not t:
        raise PobError("Paste a Path of Building code first.")
    if t.startswith("<"):
        return t
    if re.match(r"^https?://", t):
        raise PobError("That's a link. In Path of Building use Export → 'Copy' and paste the code itself.")
    return re.sub(r"\s+", "", t)


def decode(code_or_xml: str) -> str:
    t = normalise_code(code_or_xml)
    if t.startswith("<"):
        xml = t
    else:
        try:
            c = t.replace("+", "-").replace("/", "_")
            xml = zlib.decompress(base64.urlsafe_b64decode(c + "=" * (-len(c) % 4))).decode("utf-8")
        except Exception as e:
            raise PobError(f"That doesn't look like a Path of Building code ({e.__class__.__name__}).") from e
    if "<PathOfBuilding" not in xml:
        raise PobError("Decoded data is not a Path of Building export.")
    return xml


def summarise(xml: str, archetype: Optional[str] = None) -> PobSummary:
    m = re.search(r"<Build ([^>]*)>", xml)
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1))) if m else {}
    try:
        level = int(float(attrs.get("level", "0") or 0))
    except ValueError:
        level = 0
    return PobSummary(attrs.get("className", "?"), attrs.get("ascendClassName", "?"), level, archetype)
