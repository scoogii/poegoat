#!/usr/bin/env python3
"""PoeGoat's version lives in ONE place: __version__ in app/tradefinder_app/__init__.py.
Everything else reads it from there (PyInstaller stamps it into PoeGoat.exe, the installer reads it
back, the release workflow checks the git tag against it, the updater compares against it).

  python scripts/bump_version.py patch        0.3.0 -> 0.3.1
  python scripts/bump_version.py minor        0.3.0 -> 0.4.0
  python scripts/bump_version.py major        0.3.0 -> 1.0.0
  python scripts/bump_version.py 1.2.3        set an exact version
  python scripts/bump_version.py --print      print the current version
  python scripts/bump_version.py --check-tag v1.2.3   exit 1 unless the tag matches (release CI)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

INIT = Path(__file__).resolve().parent.parent / "app" / "tradefinder_app" / "__init__.py"
RX = re.compile(r'(?m)^(__version__\s*=\s*")([^"]+)(")')
SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")


def current() -> str:
    m = RX.search(INIT.read_text(encoding="utf-8"))
    if not m:
        raise SystemExit(f"__version__ not found in {INIT}")
    return m.group(2)


def bumped(v: str, part: str) -> str:
    a, b, c = (int(x) for x in v.split("."))
    return {"major": f"{a + 1}.0.0", "minor": f"{a}.{b + 1}.0", "patch": f"{a}.{b}.{c + 1}"}[part]


def main(argv: list) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv else 2
    if argv[0] == "--print":
        print(current())
        return 0
    if argv[0] == "--check-tag":
        tag = argv[1] if len(argv) > 1 else ""
        v = current()
        if tag != f"v{v}":
            print(f"::error::Tag {tag!r} does not match __version__ {v!r}. "
                  f"Run 'python scripts/bump_version.py {tag.lstrip('v') or 'X.Y.Z'}', commit, and tag again.")
            return 1
        if not SEMVER.match(v):
            print(f"::error::__version__ {v!r} is not X.Y.Z")
            return 1
        print(f"OK: tag {tag} matches __version__ {v}")
        return 0
    old = current()
    arg = argv[0].lstrip("v")
    new = bumped(old, arg) if arg in ("major", "minor", "patch") else arg
    if not SEMVER.match(new):
        print(f"Not a version: {argv[0]!r} (use X.Y.Z, or major / minor / patch)")
        return 2
    INIT.write_text(RX.sub(lambda m: m.group(1) + new + m.group(3), INIT.read_text(encoding="utf-8"), count=1),
                    encoding="utf-8", newline="\n")
    print(f"{old} -> {new}\n\nNext:\n  git commit -am \"Release v{new}\"\n  git tag v{new}\n  git push origin main v{new}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
