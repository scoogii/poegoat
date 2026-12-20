"""Clipboard PoB detection: offers only NEW codes, never applies by itself."""
import base64
import tempfile
import unittest
import zlib
from pathlib import Path

from helpers import DEMO
from tradefinder_app.context import build_context
from tradefinder_app.ui.api import Api

BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


def code(xml):
    return base64.urlsafe_b64encode(zlib.compress(xml.encode(), 9)).decode()   # "eN..." like PoB


class Shell:
    def __init__(self):
        self.clip = {"seq": 1, "text": ""}

    def read_clipboard(self):
        return dict(self.clip)

    def signin_status(self):
        return {"open": False}


class ClipboardPobTests(unittest.TestCase):
    def setUp(self):
        self.c = build_context(transport=None, data_dir=Path(tempfile.mkdtemp(prefix="tf-clip-")))
        self.c.trade.save_pob(BUILD)
        self.sh = self.c.shell = Shell()
        self.api = Api(self.c)

    def tearDown(self):
        self.c.storage.close()

    def ask(self):
        r = self.api.call("clipboard_pob")
        self.assertTrue(r["ok"], r)
        return r["data"]

    def test_ignores_text_and_the_current_build(self):
        self.sh.clip = {"seq": 2, "text": "hello"}
        self.assertFalse(self.ask()["found"])
        self.sh.clip = {"seq": 3, "text": code(BUILD)}            # same build (code may differ, XML same)
        self.assertFalse(self.ask()["found"])
        self.sh.clip = {"seq": 4, "text": "eN" + "A" * 300}          # looks like a code, isn't one
        self.assertFalse(self.ask()["found"])

    def test_offers_new_code_and_applies_only_on_click(self):
        new = BUILD.replace('level="85"', 'level="86"', 1)
        self.assertNotEqual(new, BUILD)
        self.sh.clip = {"seq": 5, "text": code(new) + "\n"}
        r = self.ask()
        self.assertTrue(r["found"])
        self.assertEqual(r["summary"]["level"], 86)
        self.assertEqual(self.c.trade.character_overview()["level"], 85)    # nothing applied yet
        # clipboard changed in between -> refuse
        self.sh.clip = {"seq": 6, "text": "something else"}
        bad = self.api.call("clipboard_pob_apply", {"hash": r["hash"]})
        self.assertFalse(bad["ok"])
        self.sh.clip = {"seq": 7, "text": code(new)}
        ok = self.api.call("clipboard_pob_apply", {"hash": r["hash"]})
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(self.c.trade.character_overview()["level"], 86)
        self.assertFalse(self.ask()["found"])                              # now it IS the build

    def test_dismiss_and_setting_off(self):
        new = BUILD.replace('level="85"', 'level="87"', 1)
        self.sh.clip = {"seq": 8, "text": code(new)}
        r = self.ask()
        self.api.call("clipboard_pob_dismiss", {"hash": r["hash"]})
        self.assertFalse(self.ask()["found"])
        self.api.call("save_settings", {"values": {"clipboard_watch": False}})
        self.sh.clip = {"seq": 9, "text": code(BUILD.replace('level="85"', 'level="88"', 1))}
        self.assertTrue(self.ask().get("disabled"))

    def test_decodes_once_per_clipboard_change(self):
        new = BUILD.replace('level="85"', 'level="86"', 1)
        self.sh.clip = {"seq": 10, "text": code(new)}
        calls = []
        orig = self.c.trade._inspect_pob_text
        self.c.trade._inspect_pob_text = lambda t: calls.append(1) or orig(t)
        for _ in range(5):
            self.ask()
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
