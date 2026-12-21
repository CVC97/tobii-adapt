"""Self-update from GitHub Releases.

Release layout (produced by .github/workflows/release.yml):

    tag:     vX.Y.Z
    assets:  tobii_adapt-X.Y.Z-setup.exe
             SHA256SUMS.txt     ("<sha256>  <filename>" per line)

Flow: check the latest release -> download the installer -> verify its
SHA-256 -> run it silently -> quit the app. The installer closes the
running app if needed and starts the new version afterwards.

Only offered at startup (never during a session). For a private repository,
set the environment variable TOBII_ADAPT_GITHUB_TOKEN to a read-only token.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import certifi
import truststore

from . import GITHUB_REPO, __version__

API = "https://api.github.com"
USER_AGENT = "tobii_adapt-updater"
SUMS_NAME = "SHA256SUMS.txt"
INSTALLER_RE = re.compile(r"^tobii_adapt-(\d+\.\d+\.\d+)-setup\.exe$")


class UpdateError(RuntimeError):
    pass


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    notes: str
    installer_name: str
    installer_url: str  # API asset URL (works for public and private repos)
    sums_url: str | None


def parse_version(v: str) -> tuple[int, ...]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", v.strip())
    if not m:
        raise ValueError(f"Not a version: {v!r}")
    return tuple(int(x) for x in m.groups())


def is_newer(candidate: str, current: str = __version__) -> bool:
    return parse_version(candidate) > parse_version(current)


def ssl_context() -> ssl.SSLContext:
    """TLS context that verifies certificates with the operating system's own verifier.

    Python's default context only knows the root certificates already present in the
    Windows store. Windows downloads roots on demand, so on a fresh PC GitHub's root can
    be missing (CERTIFICATE_VERIFY_FAILED, "unable to get local issuer certificate").
    truststore lets Windows do the check, which triggers that download. The bundled
    certifi roots are the fallback if the PC may not download roots.
    """
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cafile=certifi.where())
    return ctx


def _request(url: str, accept: str = "application/vnd.github+json", timeout: float = 15.0):
    headers = {"Accept": accept, "User-Agent": USER_AGENT}
    token = os.environ.get("TOBII_ADAPT_GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout, context=ssl_context())


def latest_release(repo: str = GITHUB_REPO) -> Release:
    if repo.startswith("OWNER/"):
        raise UpdateError("Update source not configured (GITHUB_REPO in tobii_adapt/__init__.py).")
    try:
        with _request(f"{API}/repos/{repo}/releases/latest") as r:
            data = json.load(r)
    except OSError as e:
        raise UpdateError(f"Could not reach GitHub: {e}") from e
    return parse_release(data)


def parse_release(data: dict) -> Release:
    installer = sums = None
    for a in data.get("assets", []):
        if INSTALLER_RE.match(a["name"]):
            installer = a
        elif a["name"] == SUMS_NAME:
            sums = a
    if installer is None:
        raise UpdateError(f"Release {data.get('tag_name')} has no installer asset.")
    return Release(
        version=INSTALLER_RE.match(installer["name"]).group(1),
        tag=data["tag_name"],
        notes=data.get("body") or "",
        installer_name=installer["name"],
        installer_url=installer["url"],
        sums_url=sums["url"] if sums else None,
    )


def parse_sums(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2:
            out[parts[1].lstrip("*")] = parts[0].lower()
    return out


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(release: Release, dest_dir: Path, progress: Callable[[int, int], None] = lambda done, total: None) -> Path:
    """Download and verify the installer. Raises UpdateError if the checksum does not match."""
    if not release.sums_url:
        raise UpdateError("Release has no SHA256SUMS.txt; refusing to install an unverified file.")
    with _request(release.sums_url, accept="application/octet-stream") as r:
        sums = parse_sums(r.read().decode("utf-8"))
    expected = sums.get(release.installer_name)
    if not expected:
        raise UpdateError(f"{SUMS_NAME} has no entry for {release.installer_name}.")

    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / release.installer_name
    tmp = dest.with_suffix(".part")
    with _request(release.installer_url, accept="application/octet-stream", timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 16):
            f.write(chunk)
            done += len(chunk)
            progress(done, total)
    actual = sha256_of(tmp)
    if actual != expected:
        tmp.unlink(missing_ok=True)
        raise UpdateError(f"Checksum mismatch for {release.installer_name}: expected {expected}, got {actual}.")
    tmp.replace(dest)
    return dest


def run_installer(path: Path, silent: bool = True) -> None:
    """Start the installer detached. The caller must quit the app right after."""
    if sys.platform != "win32":
        raise UpdateError("Installing updates is only supported on Windows.")
    args = [str(path)]
    if silent:
        args += ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(args, creationflags=flags, close_fds=True)
