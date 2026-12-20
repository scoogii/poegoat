"""Data folder rename: TradeFinder -> PoeGoat is copied once, the old folder is kept."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tradefinder_app import paths


class MigrationTests(unittest.TestCase):
    def test_copies_once_and_keeps_old(self):
        base = Path(tempfile.mkdtemp())
        old, new = base / "TradeFinder", base / "PoeGoat"
        (old / "refs").mkdir(parents=True)
        (old / "tradefinder.sqlite3").write_bytes(b"db")
        (old / "refs" / "a.xml").write_text("<x/>")
        (old / "webview-profile" / "Cache").mkdir(parents=True)
        (old / "webview-profile" / "Cookies").write_bytes(b"c")
        self.assertTrue(paths.migrate_legacy(old, new))
        self.assertEqual((new / "tradefinder.sqlite3").read_bytes(), b"db")
        self.assertTrue((new / "refs" / "a.xml").is_file())
        self.assertTrue((new / "webview-profile" / "Cookies").is_file(), "stay signed in after the rename")
        self.assertFalse((new / "webview-profile" / "Cache").exists())
        self.assertTrue((old / "tradefinder.sqlite3").is_file())
        (new / "tradefinder.sqlite3").write_bytes(b"newer")
        self.assertFalse(paths.migrate_legacy(old, new), "never overwrites the new folder")
        self.assertEqual((new / "tradefinder.sqlite3").read_bytes(), b"newer")

    def test_data_dir_uses_poegoat_name(self):
        base = Path(tempfile.mkdtemp())
        env = {k: v for k, v in os.environ.items() if k != "TRADEFINDER_DATA"}
        env.update(LOCALAPPDATA=str(base), XDG_DATA_HOME=str(base))
        with mock.patch.dict(os.environ, env, clear=True):
            (base / paths._folder_name("TradeFinder")).mkdir()
            (base / paths._folder_name("TradeFinder") / "tradefinder.sqlite3").write_bytes(b"db")
            d = paths.data_dir()
        self.assertEqual(d.name.lower(), "poegoat")
        self.assertEqual((d / "tradefinder.sqlite3").read_bytes(), b"db")


if __name__ == "__main__":
    unittest.main()
