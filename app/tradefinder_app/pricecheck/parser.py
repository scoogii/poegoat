"""Parse PoE2 Ctrl+C item text (English client). Port of ParseItem() in PoE2PriceCheck.ahk."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List


@dataclass
class ParsedItem:
    item_class: str = ""
    rarity: str = ""
    names: List[str] = field(default_factory=list)
    name: str = ""
    base_type: str = ""
    stack: int = 1
    gem_level: int = 0
    unidentified: bool = False
    corrupted: bool = False


def parse_item(text: str) -> ParsedItem:
    item = ParsedItem()
    rows = (text or "").replace("\r", "").split("\n")
    rarity_row = -1
    for i, raw in enumerate(rows):
        row = raw.strip()
        if row.startswith("Item Class:"):
            item.item_class = row[11:].strip()
        elif rarity_row < 0 and row.startswith("Rarity:"):
            item.rarity, rarity_row = row[7:].strip(), i
        elif (m := re.match(r"^Stack Size:\s*([^/]+)/", row)):
            digits = re.sub(r"\D", "", m.group(1))
            if digits:
                item.stack = int(digits)
        elif not item.gem_level and (m := re.match(r"^Level:\s*(\d+)", row)):
            item.gem_level = int(m.group(1))
        elif row == "Unidentified":
            item.unidentified = True
        elif row == "Corrupted":
            item.corrupted = True
    if rarity_row < 0:
        return item
    for raw in rows[rarity_row + 1:]:
        row = raw.strip()
        if "--------" in row:
            break
        if row:
            item.names.append(row)
    if not item.names:
        return item
    item.name, item.base_type = item.names[0], item.names[-1]
    item.name = re.sub(r"^Superior\s+", "", item.name)
    item.base_type = re.sub(r"^Superior\s+", "", item.base_type)
    if item.gem_level and item.name.startswith("Uncut ") and "(Level" not in item.name:
        item.name += f" (Level {item.gem_level})"
    return item
