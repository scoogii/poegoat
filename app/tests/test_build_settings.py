"""Quest Spirit, character-name sanity checks and the Character header data."""
import tempfile
import unittest
from pathlib import Path

from helpers import DEMO
from tradefinder_app.character import class_name_warning, looks_like_class_name
from tradefinder_app.context import build_context
from tradefinder_app.ui.api import Api

BUILD = (DEMO / "build9.xml").read_text(encoding="utf-8")


def ctx():
    c = build_context(transport=None, data_dir=Path(tempfile.mkdtemp(prefix="tf-bs-")))
    c.trade.save_pob(BUILD)
    return c


def spirit_row(ov):
    return next(s for s in ov["stats"] if s["key"] == "Spirit")


class QuestSpiritTests(unittest.TestCase):
    def test_default_100_is_added_before_blockers(self):
        c = ctx()
        self.assertEqual(c.storage.get_settings()["quest_spirit"], 100)
        ov = c.trade.character_overview()
        row = spirit_row(ov)
        self.assertEqual(row["value"], 154)            # PoB 54 + 100 quest
        self.assertEqual(row["unreserved"], -28)       # was -128 in PoB
        self.assertEqual(row["bonus"], 100)
        b = next(b for b in ov["blockers"] if b["id"] == "spirit_over")
        self.assertIn("28", b["text"])
        self.assertIn("Spirit looks wrong?", b["hint"])
        self.assertEqual(b["action"], "settings:s-quest-spirit")
        c.storage.close()

    def test_changing_the_setting_rebuilds_profile_and_scores(self):
        c = ctx()
        c.trade.character_overview()
        Api(c).call("save_settings", {"values": {"quest_spirit": 200}})
        ov = c.trade.character_overview()
        self.assertEqual(spirit_row(ov)["value"], 254)
        self.assertFalse(any(b["id"] == "spirit_over" for b in ov["blockers"]))
        # the scorer's spirit hard-fail sees the adjusted value
        armour = {"id": "x", "listing": {"price": {"amount": 1, "currency": "exalted"}},
                  "item": {"name": "X", "baseType": "Dastard Armour", "rarity": "Rare", "frameType": 2,
                           "properties": [{"name": "Armour", "values": [["500", 0]]}],
                           "explicitMods": ["+150 to maximum Life", "+30% to Fire Resistance"]}}
        r = c.scorer.score_listing(c.trade.profile(), armour, "Body Armour")
        self.assertFalse(any("spirit" in f for f in r.fails), r.fails)
        Api(c).call("save_settings", {"values": {"quest_spirit": 0}})
        r = c.scorer.score_listing(c.trade.profile(), armour, "Body Armour")
        self.assertTrue(any("spirit" in f for f in r.fails), r.fails)
        self.assertEqual(spirit_row(c.trade.character_overview())["value"], 54)
        c.storage.close()

    def test_bad_values_are_clamped(self):
        c = ctx()
        s = Api(c).call("save_settings", {"values": {"quest_spirit": -5}})["data"]
        self.assertEqual(s["quest_spirit"], 0)
        s = Api(c).call("save_settings", {"values": {"quest_spirit": "abc"}})["data"]
        self.assertEqual(s["quest_spirit"], 0)
        c.storage.close()


class CharacterNameTests(unittest.TestCase):
    def test_class_names_are_detected(self):
        for n in ("Gemling Legionnaire", "gemling legionnaire", "Gemling", "Mercenary", " witch "):
            self.assertTrue(looks_like_class_name(n), n)
        for n in ("MyCharacter", "scoogii_merc", "Gem", "", None, "Witchy_McWitchface"):
            self.assertFalse(looks_like_class_name(n), n)
        self.assertIn("MyCharacter", class_name_warning("Gemling Legionnaire"))

    def test_header_never_repeats_the_class(self):
        c = ctx()
        r = Api(c).call("save_settings", {"values": {"character_name": "Gemling Legionnaire"}})["data"]
        self.assertIn("looks like a class", r["_warning"])
        ov = c.trade.character_overview()
        self.assertIsNone(ov["character_name"])
        self.assertTrue(ov["character_name_warning"])
        Api(c).call("save_settings", {"values": {"character_name": "MyCharacter"}})
        ov = c.trade.character_overview()
        self.assertEqual(ov["character_name"], "MyCharacter")
        self.assertIsNone(ov["character_name_warning"])
        c.storage.close()

    def test_state_lists_class_names_for_the_ui(self):
        c = ctx()
        st = Api(c).call("get_state")["data"]
        self.assertIn("Gemling Legionnaire", st["class_names"])
        self.assertEqual(st["settings"]["clipboard_watch"], True)
        c.storage.close()


if __name__ == "__main__":
    unittest.main()
