"""Print the CHANGELOG.md section for one version (used as the GitHub Release notes).

  python scripts/release_notes.py 0.4.1          print the notes, exit 1 if there is no section
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

CHANGELOG = Path(__file__).resolve().parent.parent / "CHANGELOG.md"


def section(version: str, text: str) -> str:
    """Body of the '## v<version>' (or '## <version>', '## [<version>]') heading, up to the next '## '."""
    v = re.escape(version.lstrip("v"))
    m = re.search(rf"^##\s+\[?v?{v}\]?(?:\s.*)?$", text, flags=re.M)
    if not m:
        return ""
    rest = text[m.end():]
    nxt = re.search(r"^##\s", rest, flags=re.M)
    return (rest[: nxt.start()] if nxt else rest).strip()


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    notes = section(argv[1], CHANGELOG.read_text(encoding="utf-8"))
    if not notes:
        print(f"CHANGELOG.md has no section for {argv[1]}", file=sys.stderr)
        return 1
    print(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
