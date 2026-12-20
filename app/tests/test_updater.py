"""Updater: version comparison, asset selection, checksum verification, host allowlist, caching.
All HTTP is faked; nothing touches the network."""
import hashlib
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from tradefinder_app import updater as U

REPO = "scoogii/poegoat"
DL = f"https://github.com/{REPO}/releases/download"


def release(tag="v0.4.0", installer=b"MZ-fake-installer", assets=None, sums=None):
    v = tag.lstrip("v")
    name = f"PoeGoat-Setup-{v}.exe"
    sums_text = sums if sums is not None else f"{hashlib.sha256(installer).hexdigest()}  {name}\n"
    rel = {"tag_name": tag, "body": "notes", "html_url": f"https://github.com/{REPO}/releases/tag/{tag}",
           "assets": assets if assets is not None else [
               {"name": name, "browser_download_url": f"{DL}/{tag}/{name}", "size": len(installer)},
               {"name": "SHA256SUMS.txt", "browser_download_url": f"{DL}/{tag}/SHA256SUMS.txt", "size": len(sums_text)}]}
    return rel, {f"{DL}/{tag}/{name}": installer, f"{DL}/{tag}/SHA256SUMS.txt": sums_text.encode()}


class FakeHttp:
    """Stands in for urllib_get, including its allowlist check on the requested URL."""

    def __init__(self, api_release=None, files=None, error=None):
        self.api_release, self.files, self.error, self.calls = api_release, files or {}, error, []

    def __call__(self, url, headers, allowed, max_bytes, sink=None, timeout=30.0):
        U.check_url(url, allowed)
        self.calls.append(url)
        if url.startswith("https://api.github.com/"):
            if self.error:
                raise self.error
            return json.dumps(self.api_release).encode()
        data = self.files[url]
        if len(data) > max_bytes:
            raise U.UpdateError("too large")
        if sink:
            sink(data)
            return b""
        return data


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class VersionTests(unittest.TestCase):
    def test_semver_ordering(self):
        self.assertTrue(U.is_newer("v0.4.0", "0.3.9"))
        self.assertTrue(U.is_newer("0.10.0", "0.9.9"))          # numeric, not string, compare
        self.assertTrue(U.is_newer("1.0.0", "0.99.99"))
        self.assertFalse(U.is_newer("v0.3.0", "0.3.0"))
        self.assertFalse(U.is_newer("0.2.9", "0.3.0"))
        self.assertTrue(U.is_newer("1.0.0", "1.0.0-beta.2"))     # release > prerelease
        self.assertTrue(U.is_newer("1.0.0-beta.10", "1.0.0-beta.2"))
        self.assertTrue(U.is_newer("1.0.0-beta", "1.0.0-alpha"))
        self.assertFalse(U.is_newer("1.0.0+build5", "1.0.0"))
        for bad in ("", "latest", "1.2", "v1.2.3.4", "01.2.3x"):
            with self.assertRaises(ValueError):
                U.parse_version(bad)


class HostTests(unittest.TestCase):
    def test_allowlist(self):
        U.check_url(f"{DL}/v1.0.0/x.exe", U.DOWNLOAD_START_HOSTS)
        U.check_url("https://objects.githubusercontent.com/abc", U.DOWNLOAD_REDIRECT_HOSTS)
        U.check_url("https://release-assets.githubusercontent.com/abc", U.DOWNLOAD_REDIRECT_HOSTS)
        for bad in ("http://github.com/x", "https://evil.com/x", "https://github.com.evil.com/x",
                    "https://evilgithub.com/x", "https://user:pw@github.com/x", "https://github.com:8443/x",
                    "ftp://github.com/x", "file:///C:/x.exe", "https://objects.githubusercontent.com/x"):
            with self.subTest(bad=bad), self.assertRaises(U.UpdateError):
                U.check_url(bad, U.DOWNLOAD_START_HOSTS)
        with self.assertRaises(U.UpdateError):
            U.check_url("https://api.github.com.evil.io/repos", U.API_HOSTS)

    def test_redirect_handler_refuses_other_hosts(self):
        h = U._AllowlistRedirects(U.DOWNLOAD_REDIRECT_HOSTS)
        req = mock.Mock()
        with self.assertRaises(U.UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "https://evil.example/x.exe")
        with self.assertRaises(U.UpdateError):
            h.redirect_request(req, None, 302, "Found", {}, "http://objects.githubusercontent.com/x")


class AssetTests(unittest.TestCase):
    def test_selects_installer_for_the_tag_version_and_sums(self):
        rel, _ = release("v0.4.0")
        rel["assets"].insert(0, {"name": "PoeGoat-Setup-0.3.0.exe", "browser_download_url": f"{DL}/v0.4.0/PoeGoat-Setup-0.3.0.exe"})
        rel["assets"].append({"name": "PoeGoat-Setup-0.4.0.exe.zip", "browser_download_url": f"{DL}/v0.4.0/z"})
        inst, sums = U.select_assets(rel, REPO)
        self.assertEqual(inst.name, "PoeGoat-Setup-0.4.0.exe")
        self.assertEqual(sums.name, "SHA256SUMS.txt")

    def test_missing_or_foreign_assets_are_refused(self):
        rel, _ = release("v0.4.0")
        no_sums = dict(rel, assets=[a for a in rel["assets"] if a["name"] != "SHA256SUMS.txt"])
        with self.assertRaisesRegex(U.UpdateError, "unverifiable"):
            U.select_assets(no_sums, REPO)
        with self.assertRaisesRegex(U.UpdateError, "no PoeGoat-Setup"):
            U.select_assets(dict(rel, assets=[rel["assets"][1]]), REPO)
        other_repo = json.loads(json.dumps(rel).replace(f"/{REPO}/", "/someone/else/"))
        with self.assertRaisesRegex(U.UpdateError, "not part of"):
            U.select_assets(other_repo, REPO)
        evil = json.loads(json.dumps(rel).replace("https://github.com", "https://evil.example"))
        with self.assertRaises(U.UpdateError):
            U.select_assets(evil, REPO)

    def test_parse_sums(self):
        h = "a" * 64
        d = U.parse_sums(f"{h}  PoeGoat-Setup-1.0.0.exe\n{'B' * 64} *SHA-other.txt\nnot a line\n")
        self.assertEqual(d, {"PoeGoat-Setup-1.0.0.exe": h, "SHA-other.txt": "b" * 64})


class UpdaterFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()

    def make(self, http, current="0.3.0"):
        return U.Updater(current, REPO, self.tmp / "update_check.json", http_get=http, now=self.clock,
                         download_dir=self.tmp / "dl", enabled=True)

    def test_check_available_then_cached_for_6h(self):
        rel, _ = release("v0.4.0")
        http = FakeHttp(rel)
        up = self.make(http)
        r = up.check()
        self.assertEqual((r["status"], r["latest"], r["current"]), ("available", "0.4.0", "0.3.0"))
        self.assertEqual(http.calls, [f"https://api.github.com/repos/{REPO}/releases/latest"])
        self.clock.t += 5 * 3600
        self.assertEqual(up.check()["status"], "available")
        self.assertEqual(len(http.calls), 1, "cached: no second API call within 6 h")
        self.clock.t += 2 * 3600
        up.check()
        self.assertEqual(len(http.calls), 2)

    def test_manual_check_is_limited_to_once_a_minute(self):
        rel, _ = release("v0.3.0")
        http = FakeHttp(rel)
        up = self.make(http)
        self.assertEqual(up.check(force=True)["status"], "up_to_date")
        up.check(force=True)
        self.assertEqual(len(http.calls), 1)
        self.clock.t += 61
        up.check(force=True)
        self.assertEqual(len(http.calls), 2)

    def test_rate_limit_and_404_messages_are_cached(self):
        hdrs = {"X-RateLimit-Reset": "2000000000"}
        err = urllib.error.HTTPError("u", 403, "rate limited", hdrs, io.BytesIO(b""))
        up = self.make(FakeHttp(error=err))
        r = up.check()
        self.assertEqual(r["status"], "error")
        self.assertIn("hourly limit", r["message"])
        http404 = FakeHttp(error=urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b"")))
        self.clock.t += 7 * 3600
        up.http_get = http404
        self.assertIn("No releases", up.check()["message"])
        up.check()
        self.assertEqual(len(http404.calls), 1, "a failure is remembered too")

    def test_download_verifies_sha256(self):
        rel, files = release("v0.4.0", installer=b"real installer bytes")
        http = FakeHttp(rel, files)
        up = self.make(http)
        up.check()
        p = up.download()
        self.assertEqual(p.read_bytes(), b"real installer bytes")
        self.assertEqual(p.name, "PoeGoat-Setup-0.4.0.exe")
        self.assertFalse(list((self.tmp / "dl").glob("*.part")))

    def test_tampered_download_is_deleted(self):
        rel, files = release("v0.4.0", installer=b"real installer bytes")
        url = rel["assets"][0]["browser_download_url"]
        files[url] = b"tampered!"
        up = self.make(FakeHttp(rel, files))
        up.check()
        with self.assertRaisesRegex(U.UpdateError, "Checksum mismatch"):
            up.download()
        self.assertEqual(list((self.tmp / "dl").iterdir()), [], "nothing left behind")

    def test_sums_without_the_installer_line_is_refused(self):
        rel, files = release("v0.4.0", sums=f"{'0' * 64}  something-else.exe\n")
        up = self.make(FakeHttp(rel, files))
        up.check()
        with self.assertRaisesRegex(U.UpdateError, "no checksum"):
            up.download()

    def test_no_download_when_not_newer(self):
        rel, files = release("v0.3.0")
        up = self.make(FakeHttp(rel, files))
        up.check()
        with self.assertRaisesRegex(U.UpdateError, "No newer"):
            up.download()

    def test_disabled_and_install_guard(self):
        up = U.Updater("0.3.0", REPO, self.tmp / "c.json", http_get=FakeHttp(), enabled=False)
        self.assertEqual(up.check()["status"], "disabled")
        f = self.tmp / "PoeGoat-Setup-9.9.9.exe"
        f.write_bytes(b"x")
        with mock.patch.object(U, "can_self_install", return_value=False), mock.patch.object(U.subprocess, "Popen") as po:
            with self.assertRaisesRegex(U.UpdateError, "installed Windows app"):
                up.launch_installer(f)
            po.assert_not_called()
        with mock.patch.object(U, "can_self_install", return_value=True), mock.patch.object(U.subprocess, "Popen") as po:
            up.launch_installer(f)
            args = po.call_args[0][0]
            self.assertEqual(args[0], str(f))
            for a in ("/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"):
                self.assertIn(a, args)

    def test_real_urllib_get_refuses_bad_hosts_before_any_request(self):
        with mock.patch("urllib.request.OpenerDirector.open") as op:
            with self.assertRaises(U.UpdateError):
                U.urllib_get("https://evil.example/x", {}, U.API_HOSTS, 10)
            op.assert_not_called()


class ApiTests(unittest.TestCase):
    def test_update_methods_exist_and_demo_is_disabled(self):
        from tradefinder_app.context import build_context
        from tradefinder_app.ui.api import Api
        with tempfile.TemporaryDirectory() as d:
            ctx = build_context(transport=None, data_dir=Path(d), demo=True)
            try:
                r = Api(ctx).call("update_check", {"force": True})
                self.assertTrue(r["ok"], r)
                self.assertEqual(r["data"]["status"], "disabled")
                r = Api(ctx).call("update_install")
                self.assertFalse(r["ok"])
                self.assertEqual(r["kind"], "update")
            finally:
                # Windows can't delete the temp dir while the SQLite file is open.
                ctx.storage.close()


if __name__ == "__main__":
    unittest.main()
