"""Auto-update from GitHub Releases (no extra keys or servers).

How it works
  1. check():   GET https://api.github.com/repos/<GITHUB_REPO>/releases/latest (unauthenticated:
                GitHub allows 60 requests/hour per IP, so the answer is cached for 6 hours; a
                manual "Check for updates" click re-asks at most once a minute).
                The release's tag (vX.Y.Z) is compared with this build's __version__.
  2. download(): picks the release assets "PoeGoat-Setup-X.Y.Z.exe" and "SHA256SUMS.txt",
                downloads both over HTTPS from github.com (GitHub redirects asset downloads to its
                own *.githubusercontent.com storage; every hop is checked against an allowlist
                and any other host is refused), and verifies the installer's SHA-256 against
                SHA256SUMS.txt. A mismatch deletes the file.
  3. launch_installer(): starts the verified installer with
                /SILENT /CLOSEAPPLICATIONS /RESTARTAPPLICATIONS /UPDATED=1; the app then exits,
                the installer waits for it to close, upgrades in place and starts PoeGoat again.

Trust model (see SECURITY.md): integrity relies on GitHub's account security, HTTPS and the
SHA-256 list published in the same release. There is no separate signing key. Authenticode code
signing can be added later without changing this module.

GUI-free and OS-free except launch_installer(); everything else is unit tested with fake HTTP.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

API_URL = "https://api.github.com/repos/{repo}/releases/latest"
API_HOSTS = frozenset({"api.github.com"})
# Asset links must start on github.com; GitHub then redirects to its storage hosts.
DOWNLOAD_START_HOSTS = frozenset({"github.com"})
DOWNLOAD_REDIRECT_HOSTS = frozenset({
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
})
CHECK_INTERVAL_S = 6 * 3600          # automatic checks: at most every 6 h (rate limit: 60/h per IP)
MANUAL_MIN_INTERVAL_S = 60           # "Check for updates" button: at most once a minute
INSTALLER_RX = re.compile(r"^PoeGoat-Setup-(\d+\.\d+\.\d+)\.exe$")
SUMS_NAME = "SHA256SUMS.txt"
MAX_INSTALLER_BYTES = 400 * 1024 * 1024
MAX_SMALL_BYTES = 2 * 1024 * 1024    # API JSON and SHA256SUMS.txt
INSTALLER_ARGS = ["/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS", "/UPDATED=1"]

_VER_RX = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")


class UpdateError(Exception):
    pass


# ----------------------------------------------------------------------------- versions
def parse_version(s: str) -> Tuple[int, int, int, int, Tuple]:
    """'v1.2.3' / '1.2.3-beta.2' -> sortable key (semver precedence; build metadata ignored)."""
    m = _VER_RX.match((s or "").strip())
    if not m:
        raise ValueError(f"not a version: {s!r}")
    a, b, c, pre = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    if pre is None:
        return (a, b, c, 1, ())
    ids = tuple((0, int(x), "") if x.isdigit() else (1, 0, x) for x in pre.split("."))
    return (a, b, c, 0, ids)


def is_newer(remote: str, local: str) -> bool:
    return parse_version(remote) > parse_version(local)


# ----------------------------------------------------------------------------- hosts
def check_url(url: str, allowed: frozenset) -> str:
    u = urllib.parse.urlsplit(url or "")
    if u.scheme != "https":
        raise UpdateError(f"Refusing a non-HTTPS update URL: {url}")
    host = (u.hostname or "").lower()
    if host not in allowed:
        raise UpdateError(f"Refusing to download from {host or '?'} (only GitHub is allowed)")
    if u.username or u.password or (u.port not in (None, 443)):
        raise UpdateError(f"Refusing an unusual update URL: {url}")
    return url


class _AllowlistRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allowed: frozenset):
        self.allowed = allowed

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, self.allowed)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_get(url: str, headers: Dict[str, str], allowed: frozenset, max_bytes: int,
               sink: Optional[Callable[[bytes], None]] = None, timeout: float = 30.0) -> bytes:
    """GET with a host allowlist on the URL and every redirect. With `sink`, streams chunks to it
    and returns b"". Raises UpdateError (or urllib.error.HTTPError for HTTP status errors)."""
    check_url(url, allowed)
    opener = urllib.request.build_opener(_AllowlistRedirects(allowed))
    req = urllib.request.Request(url, headers=headers)
    with opener.open(req, timeout=timeout) as r:
        check_url(r.geturl(), allowed)
        total, chunks = 0, []
        while True:
            b = r.read(256 * 1024)
            if not b:
                break
            total += len(b)
            if total > max_bytes:
                raise UpdateError("Download is larger than expected; refusing it")
            if sink:
                sink(b)
            else:
                chunks.append(b)
        return b"".join(chunks)


# ----------------------------------------------------------------------------- release parsing
@dataclass
class Asset:
    name: str
    url: str
    size: int


def _asset_from(d: Dict[str, Any]) -> Asset:
    return Asset(str(d.get("name") or ""), str(d.get("browser_download_url") or ""), int(d.get("size") or 0))


def select_assets(release: Dict[str, Any], repo: str) -> Tuple[Asset, Asset]:
    """The installer for exactly the release's version, plus SHA256SUMS.txt, both hosted under
    https://github.com/<repo>/releases/download/."""
    version = str(release.get("tag_name") or "").lstrip("v")
    assets = [_asset_from(a) for a in release.get("assets") or []]
    inst = [a for a in assets if (m := INSTALLER_RX.match(a.name)) and m.group(1) == version]
    sums = [a for a in assets if a.name == SUMS_NAME]
    if not inst:
        raise UpdateError(f"Release {release.get('tag_name')} has no PoeGoat-Setup-{version}.exe")
    if not sums:
        raise UpdateError(f"Release {release.get('tag_name')} has no {SUMS_NAME}; refusing an unverifiable update")
    prefix = f"/{repo.lower()}/releases/download/"
    for a in (inst[0], sums[0]):
        check_url(a.url, DOWNLOAD_START_HOSTS)
        if not urllib.parse.urlsplit(a.url).path.lower().startswith(prefix):
            raise UpdateError(f"Asset {a.name} is not part of {repo}'s releases")
    return inst[0], sums[0]


def parse_sums(text: str) -> Dict[str, str]:
    """sha256sum / Get-FileHash style lines: '<64 hex>  name' or '<64 hex> *name'."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def verify_file(path: Path, expected: str) -> None:
    got = sha256_file(path)
    if got != (expected or "").lower():
        try:
            Path(path).unlink()
        except OSError:
            pass
        raise UpdateError(f"Checksum mismatch for {Path(path).name}: the download was deleted")


def can_self_install() -> bool:
    """Only the installed Windows build can run the installer (not a source checkout)."""
    return os.name == "nt" and bool(getattr(sys, "frozen", False))


# ----------------------------------------------------------------------------- updater
class Updater:
    def __init__(self, current: str, repo: str, cache_path: Path, *,
                 http_get: Callable[..., bytes] = urllib_get, now: Callable[[], float] = time.time,
                 download_dir: Optional[Path] = None, enabled: Optional[bool] = None):
        self.current = current
        self.repo = repo
        self.cache_path = Path(cache_path)
        self.http_get = http_get
        self.now = now
        self.download_dir = Path(download_dir) if download_dir else Path(tempfile.gettempdir()) / "PoeGoat-update"
        self.enabled = (not os.environ.get("POEGOAT_NO_UPDATE")) if enabled is None else enabled
        self.downloaded: Optional[Path] = None

    # -------------------------------------------------------------- cache
    def _load_cache(self) -> Dict[str, Any]:
        try:
            d = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_cache(self, d: Dict[str, Any]) -> None:
        try:
            self.cache_path.write_text(json.dumps(d), encoding="utf-8")
        except OSError:
            pass

    def _headers(self) -> Dict[str, str]:
        return {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": f"PoeGoat/{self.current} (update check)"}

    # -------------------------------------------------------------- check
    def status(self, release: Optional[Dict[str, Any]], checked_at: Optional[float], error: str = "") -> Dict[str, Any]:
        out = {"current": self.current, "checked_at": checked_at, "can_install": can_self_install(),
               "releases_url": f"https://github.com/{self.repo}/releases/latest", "error": error}
        if error:
            out["status"] = "error"
            out["message"] = error
            return out
        if not release:
            out.update(status="unknown", message="Not checked yet")
            return out
        tag = str(release.get("tag_name") or "")
        out.update(latest=tag.lstrip("v"), notes=release.get("body") or "", html_url=release.get("html_url") or out["releases_url"])
        try:
            newer = is_newer(tag, self.current)
        except ValueError:
            out.update(status="error", message=f"The latest release has an unexpected tag: {tag!r}")
            return out
        if newer:
            out.update(status="available", message=f"PoeGoat {tag.lstrip('v')} is available (you have {self.current}).")
        else:
            out.update(status="up_to_date", message=f"You have the latest version ({self.current}).")
        return out

    def check(self, force: bool = False) -> Dict[str, Any]:
        if not self.enabled:
            d = self.status(None, None)
            why = "POEGOAT_NO_UPDATE is set" if os.environ.get("POEGOAT_NO_UPDATE") else "demo mode"
            d.update(status="disabled", message=f"Update checks are turned off ({why}).")
            return d
        cache = self._load_cache()
        age = self.now() - float(cache.get("checked_at") or 0)
        fresh = age < (MANUAL_MIN_INTERVAL_S if force else CHECK_INTERVAL_S)
        if fresh and (cache.get("release") or cache.get("error")):
            return self.status(cache.get("release"), cache.get("checked_at"), cache.get("error") or "")
        url = API_URL.format(repo=self.repo)
        try:
            raw = self.http_get(url, self._headers(), API_HOSTS, MAX_SMALL_BYTES)
            rel = json.loads(raw.decode("utf-8"))
            keep = {"tag_name": rel.get("tag_name"), "body": (rel.get("body") or "")[:4000],
                    "html_url": rel.get("html_url"), "assets": [
                        {"name": a.get("name"), "browser_download_url": a.get("browser_download_url"), "size": a.get("size")}
                        for a in rel.get("assets") or []]}
            self._save_cache({"checked_at": self.now(), "release": keep})
            return self.status(keep, self.now())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                err = "No releases have been published yet."
            elif e.code in (403, 429):
                reset = (e.headers or {}).get("X-RateLimit-Reset") if e.headers else None
                when = f" Try again after {time.strftime('%H:%M', time.localtime(int(reset)))}." if reset and str(reset).isdigit() else ""
                err = "GitHub's hourly limit for update checks was reached." + when
            else:
                err = f"Update check failed: HTTP {e.code}"
        except (UpdateError, OSError, ValueError) as e:
            err = f"Update check failed: {e}"
        # Remember failures too, so a broken network doesn't cause a request on every start.
        self._save_cache({"checked_at": self.now(), "release": cache.get("release"), "error": err})
        return self.status(None, self.now(), err)

    # -------------------------------------------------------------- download + verify
    def download(self) -> Path:
        rel = self._load_cache().get("release")
        if not rel:
            raise UpdateError("Check for updates first")
        if not is_newer(str(rel.get("tag_name") or "0.0.0"), self.current):
            raise UpdateError("No newer version to install")
        inst, sums = select_assets(rel, self.repo)
        hdr = {"User-Agent": f"PoeGoat/{self.current} (updater)", "Accept": "application/octet-stream"}
        text = self.http_get(sums.url, hdr, DOWNLOAD_REDIRECT_HOSTS, MAX_SMALL_BYTES).decode("utf-8", "replace")
        expected = parse_sums(text).get(inst.name)
        if not expected:
            raise UpdateError(f"{SUMS_NAME} has no checksum for {inst.name}")
        self.download_dir.mkdir(parents=True, exist_ok=True)
        dest = self.download_dir / inst.name
        part = dest.with_suffix(".part")
        with open(part, "wb") as f:
            self.http_get(inst.url, hdr, DOWNLOAD_REDIRECT_HOSTS, MAX_INSTALLER_BYTES, sink=f.write)
        verify_file(part, expected)
        os.replace(part, dest)
        self.downloaded = dest
        return dest

    def launch_installer(self, path: Optional[Path] = None) -> None:
        """Starts the verified installer detached. The caller must then exit the app."""
        p = Path(path or self.downloaded or "")
        if not p.is_file():
            raise UpdateError("The downloaded installer is missing")
        if not can_self_install():
            raise UpdateError("Automatic install works in the installed Windows app only. "
                              f"Download it from https://github.com/{self.repo}/releases/latest")
        flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([str(p), *INSTALLER_ARGS], creationflags=flags, close_fds=True)
