"""After an update the window must load the NEW UI: ?v= URLs and clearing WebView2's caches (never cookies)."""
import re
import tempfile
import unittest
import urllib.parse
from pathlib import Path

import helpers  # noqa: F401  (sys.path)
from tradefinder_app import __version__, paths
from tradefinder_app.ui import webcache

CACHES = ["EBWebView/Default/Cache/Cache_Data", "EBWebView/Default/Code Cache/js", "EBWebView/Default/GPUCache",
          "EBWebView/Default/Service Worker/CacheStorage/abc"]
KEEP = ["EBWebView/Default/Network/Cookies", "EBWebView/Default/Local Storage/leveldb",
        "EBWebView/Default/Session Storage", "EBWebView/Default/IndexedDB", "EBWebView/Default/Service Worker/Database",
        "EBWebView/Local State"]


def tree(root: Path):
    for d in CACHES + KEEP:
        p = root / d
        if "." in p.name or p.name in ("Cookies", "Local State"):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
        else:
            p.mkdir(parents=True, exist_ok=True)
            (p / "f").write_text("x")


class Settings:
    def __init__(self, v=None):
        self.s = {"last_ui_version": v}

    def get(self):
        return dict(self.s)

    def set(self, d):
        self.s.update(d)
        return self.s


class WebCacheTests(unittest.TestCase):
    def test_only_cache_folders_are_selected(self):
        root = Path(tempfile.mkdtemp())
        tree(root)
        got = {p.relative_to(root.resolve()).as_posix() for p in webcache.stale_cache_dirs(root)}
        self.assertEqual(got, {"EBWebView/Default/Cache", "EBWebView/Default/Code Cache", "EBWebView/Default/GPUCache",
                               "EBWebView/Default/Service Worker/CacheStorage"})
        self.assertEqual(webcache.stale_cache_dirs(Path(tempfile.mkdtemp())), [])    # fresh profile: nothing

    def test_version_change_clears_caches_and_keeps_signin(self):
        root = Path(tempfile.mkdtemp())
        tree(root)
        st = Settings("0.3.0")
        removed = webcache.clear_stale_ui_cache(root, st.get, st.set, "0.4.1")
        self.assertEqual(len(removed), 4)
        for d in CACHES:
            self.assertFalse((root / d).exists(), d)
        for d in KEEP:
            self.assertTrue((root / d).exists(), d)                 # cookies + local storage survive
        self.assertEqual(st.s["last_ui_version"], "0.4.1")
        tree(root)                                                   # same version again: untouched
        self.assertEqual(webcache.clear_stale_ui_cache(root, st.get, st.set, "0.4.1"), [])
        self.assertTrue((root / CACHES[0]).exists())

    def test_first_run_after_update_without_setting(self):
        root = Path(tempfile.mkdtemp())
        tree(root)
        st = Settings(None)                                          # v0.4.0 never stored it
        self.assertTrue(webcache.clear_stale_ui_cache(root, st.get, st.set, __version__))

    def test_symlinked_cache_is_not_followed(self):
        root, outside = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        (outside / "precious").write_text("x")
        (root / "EBWebView/Default").mkdir(parents=True)
        try:
            (root / "EBWebView/Default/Cache").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        self.assertEqual(webcache.stale_cache_dirs(root), [])

    def test_versioned_urls(self):
        url = webcache.versioned(str(paths.web_dir() / "index.html"), "0.4.1")
        self.assertTrue(url.endswith("index.html?v=0.4.1"))
        # pywebview turns the local path into http://127.0.0.1:<port>/index.html?v=0.4.1
        import os
        self.assertEqual(os.path.relpath(url, str(paths.web_dir())).replace("\\", "/"), "index.html?v=0.4.1")
        self.assertEqual(webcache.versioned("x.html", "1.0.0 beta"), "x.html?v=1.0.0%20beta")

    def test_pages_load_assets_with_the_page_version(self):
        for name in ("index.html", "tooltip.html"):
            html = (paths.web_dir() / name).read_text(encoding="utf-8")
            # no bare app.css / app.js reference that a stale cache could satisfy
            self.assertFalse(re.search(r'(href|src)="app\.(css|js)"', html), name)
            self.assertIn("app.css?v='+window.__UI_V", html)
        self.assertIn("app.js?v='+window.__UI_V", (paths.web_dir() / "index.html").read_text(encoding="utf-8"))

    def test_gui_uses_versioned_urls_and_clears_before_start(self):
        src = (Path(webcache.__file__).parent / "gui.py").read_text(encoding="utf-8")
        self.assertIn('webcache.versioned(str(paths.web_dir() / "index.html"), __version__)', src)
        self.assertIn('webcache.versioned(str(paths.web_dir() / "tooltip.html"), __version__)', src)
        self.assertLess(src.index("clear_stale_ui_cache("), src.index("webview.start("))


if __name__ == "__main__":
    unittest.main()
