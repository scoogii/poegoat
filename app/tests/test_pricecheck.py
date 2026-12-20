import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from helpers import DEMO
from tradefinder_app.pricecheck.ninja import (NinjaFetcher, PriceDB, download_prices, format_num, ingest_exchange,
                                              ingest_uniques, price_item, resolve_league)
from tradefinder_app.pricecheck.parser import parse_item
from tradefinder_app.pricecheck.service import PriceCheckService
from tradefinder_app.ui.demo_server import demo_ninja_opener

NINJA = json.loads((DEMO / "ninja.json").read_text(encoding="utf-8"))


def loaded_db():
    db = PriceDB(league="L")
    for t, j in NINJA["exchange"].items():
        ingest_exchange(db, j, t)
    for t, j in NINJA["uniques"].items():
        ingest_uniques(db, j, t)
    db.loaded, db.updated = True, 1.0
    return db


class ParserTests(unittest.TestCase):
    def test_unique(self):
        it = parse_item("Item Class: Belts\r\nRarity: Unique\r\nHeadhunter\r\nHeavy Belt\r\n--------\r\nCorrupted")
        self.assertEqual((it.item_class, it.rarity, it.name, it.base_type, it.corrupted),
                         ("Belts", "Unique", "Headhunter", "Heavy Belt", True))

    def test_stack_gem_superior(self):
        self.assertEqual(parse_item("Rarity: Currency\nDivine Orb\n--------\nStack Size: 1,234/40").stack, 1234)
        g = parse_item("Rarity: Currency\nUncut Skill Gem\n--------\nLevel: 19")
        self.assertEqual(g.name, "Uncut Skill Gem (Level 19)")
        self.assertEqual(parse_item("Rarity: Normal\nSuperior Heavy Belt\n--------").base_type, "Heavy Belt")
        self.assertEqual(parse_item("hello").rarity, "")


class NinjaTests(unittest.TestCase):
    def test_rates_and_prices(self):
        db = loaded_db()
        self.assertEqual(db.ex_per_div, 150)
        self.assertEqual(db.ex_per_chaos, 12.5)
        self.assertEqual(db.find_exchange("divine orb")["ex"], 150)          # core currency without own line
        hh = price_item(parse_item("Rarity: Unique\nHeadhunter\nHeavy Belt\n--------"), db)
        self.assertEqual(hh.kind, "unique")
        self.assertEqual(hh.title, "Headhunter — 312 div | 3,744 chaos | 46,800 ex")
        st = price_item(parse_item("Rarity: Currency\nOrb of Annulment\n--------\nStack Size: 12/20"), db)
        self.assertEqual(st.lines, ["Stack of 12: 0.96 div | 11.5 chaos | 144 ex"])
        unid = price_item(parse_item("Rarity: Unique\nJade Amulet\n--------\nUnidentified"), db)
        self.assertEqual(unid.kind, "unid")
        self.assertTrue(unid.lines[0].startswith("Astramentis"))             # most expensive first
        self.assertEqual(price_item(parse_item("Item Class: Rings\nRarity: Rare\nGrim Band\nRuby Ring\n--------"), db).kind, "gear")
        self.assertEqual(price_item(parse_item("Rarity: Unique\nNope\nRing\n--------"), db).kind, "none")
        low = price_item(parse_item("Rarity: Unique\nKalandra's Touch\nRing\n--------"), db)
        self.assertEqual(low.lines, [])
        self.assertIn("Kalandra\u2019s Touch".replace("\u2019", "'"), low.title)

    def test_format_num(self):
        self.assertEqual([format_num(x) for x in (61000, 312, 12.5, 1.25, 0.05, 0.001, 0, 10.0)],
                         ["61,000", "312", "12.5", "1.25", "0.05", "<0.01", "0", "10"])

    def test_bad_json_raises(self):
        with self.assertRaises(ValueError):
            ingest_exchange(PriceDB(), {"core": {"primary": "divine", "rates": {}}}, "x")
        with self.assertRaises(ValueError):
            ingest_uniques(PriceDB(), [], "x")

    def test_download_and_league(self):
        f = NinjaFetcher(demo_ninja_opener())
        self.assertEqual(resolve_league("auto", f), "Conquerors of Wraeclast")
        self.assertEqual(resolve_league("standard", f), "Standard")
        self.assertEqual(resolve_league("Hardcore X", f), "Hardcore X")
        db, failed = download_prices("auto", f, sleep=lambda s: None)
        self.assertTrue(db.loaded)
        self.assertEqual(failed, [])

    def test_etag_304(self):
        calls = []

        class R(io.BytesIO):
            status = 200
            headers = {"ETag": '"v1"'}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(req, timeout):
            calls.append(req.get_header("If-none-match"))
            if len(calls) == 1:
                return R(b'{"a":1}')
            raise urllib.error.HTTPError(req.full_url, 304, "Not Modified", {}, None)
        f = NinjaFetcher(opener)
        self.assertEqual(f.get("https://x/y"), (200, '{"a":1}'))
        self.assertEqual(f.get("https://x/y"), (304, '{"a":1}'))
        self.assertEqual(calls, [None, '"v1"'])


class ServiceTests(unittest.TestCase):
    def test_check_history_and_cache(self):
        d = Path(tempfile.mkdtemp())
        hist = []
        svc = PriceCheckService(d / "c.json", lambda: {"pricecheck_league": "auto"},
                                fetcher=NinjaFetcher(demo_ninja_opener()), history_sink=hist.append, sleep=lambda s: None)
        self.assertEqual(svc.check_text("Rarity: Currency\nDivine Orb").kind, "notloaded")
        self.assertTrue(svc.refresh())
        self.assertEqual(svc.check_text("").kind, "error")
        r = svc.check_text("Rarity: Currency\nDivine Orb\n--------\nStack Size: 2/20")
        self.assertEqual(r.kind, "exchange")
        self.assertEqual(hist[-1]["item"], "Divine Orb")
        svc2 = PriceCheckService(d / "c.json", lambda: {"pricecheck_league": "auto"}, fetcher=NinjaFetcher(lambda *a: 1 / 0))
        self.assertTrue(svc2.db.loaded and svc2.db.from_cache)                 # cache file reused on start
        self.assertFalse(svc2.refresh())                                       # network down -> keeps old db
        self.assertTrue(svc2.db.loaded)
        self.assertIn("Could not download", svc2.last_error)


class HotkeySpecTests(unittest.TestCase):
    def test_parse_hotkey_logic_without_windows(self):
        # winhook imports ctypes.WinDLL, so test the pure parser by loading only its table logic
        import importlib.util, re, types
        src = (Path(__file__).resolve().parents[1] / "tradefinder_app" / "pricecheck" / "winhook.py").read_text()
        start = src.index("_VK = {")
        end = src.index("def _mods_down")
        ns = {"Tuple": tuple}
        exec("from typing import Tuple\n" + src[start:end], ns)
        self.assertEqual(ns["parse_hotkey"]("F1"), (0x70, ()))
        self.assertEqual(ns["parse_hotkey"]("ctrl+D"), (ord("D"), ("ctrl",)))
        for bad in ("", "hyper+f1", "f99"):
            with self.assertRaises(ValueError):
                ns["parse_hotkey"](bad)


if __name__ == "__main__":
    unittest.main()
