"""Price check module: Python port of app/extras/PoE2PriceCheck.ahk.

parser.py   item clipboard text -> ParsedItem           (pure)
ninja.py    poe.ninja download, ETag cache, PriceDB, price text (pure apart from HTTP)
service.py  refresh scheduler, check(), history         (pure, tested headless)
winhook.py  Windows-only: hotkey, focus check, ONE Ctrl+C, clipboard save/restore
"""
