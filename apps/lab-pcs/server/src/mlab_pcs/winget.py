"""Winget's public package catalog, read without Windows (ADR 0007).

The index is winget's own: `source2.msix` from Microsoft's CDN, a zip holding a SQLite database of
package IDs, names, latest versions and the product codes each package registers in Windows'
installed-programs list. A product code is the name of that list's registry key, so the key a PC
reports finds its package exactly.

Each version's installer manifest comes from the winget-pkgs repository on GitHub: the vendor's
download URL, its SHA-256 and the switches for a silent install. The server downloads installers
itself and checks the hash; PCs only ever get them from the server.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

INDEX_URL = "https://cdn.winget.microsoft.com/cache/source2.msix"
MANIFESTS_URL = "https://raw.githubusercontent.com/microsoft/winget-pkgs/master/manifests"
INDEX_FILE = "winget-index.db"
INDEX_MAX_AGE = 24 * 3600
MAX_INSTALLER = 4 * 1024**3
_USER_AGENT = "mlab-pcs"
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$")


class WingetError(Exception):
    pass


@dataclass(frozen=True)
class Package:
    id: str
    name: str
    latest_version: str


@dataclass(frozen=True)
class Installer:
    """One installer from a manifest, in the form agents run it."""
    url: str
    sha256: str
    type: str          # msi (run with msiexec) or exe
    args: str          # silent switches for an exe; extra properties for an msi
    detect: str | None  # the installed-programs key it registers, if the manifest names one
    architecture: str
    winget_type: str


def valid_id(package_id: str) -> bool:
    return bool(_ID.match(package_id))


# --- Index -------------------------------------------------------------------------------


def refresh_index(directory: Path, url: str = INDEX_URL) -> Path:
    """Downloads the index and puts its database in place atomically."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / INDEX_FILE
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        msix = Path(tmp) / "source.msix"
        _download(url, msix, max_bytes=200 * 1024**2)
        try:
            with zipfile.ZipFile(msix) as z, z.open("Public/index.db") as src, open(Path(tmp) / INDEX_FILE, "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
        except (zipfile.BadZipFile, KeyError) as e:
            raise WingetError(f"the winget index from {url} isn't what was expected: {e}") from e
        Index(Path(tmp) / INDEX_FILE).check()
        os.replace(Path(tmp) / INDEX_FILE, target)
    return target


def index(directory: Path, max_age: float = INDEX_MAX_AGE) -> Index:
    """The cached index, refreshed first when it's missing or older than a day."""
    path = directory / INDEX_FILE
    if not path.exists() or time.time() - path.stat().st_mtime > max_age:
        refresh_index(directory)
    return Index(path)


class Index:
    def __init__(self, path: Path):
        self.path = path

    def _query(self, sql: str, args: tuple[Any, ...]) -> list[sqlite3.Row]:
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, args).fetchall()
        except sqlite3.DatabaseError as e:
            raise WingetError(f"can't read the winget index {self.path}: {e}") from e
        finally:
            conn.close()

    def check(self) -> None:
        if not self._query("SELECT 1 FROM packages p JOIN productcodes2 c ON c.package = p.rowid LIMIT 1", ()):
            raise WingetError("the winget index has no packages")

    def by_id(self, package_id: str) -> Package | None:
        rows = self._query("SELECT id, name, latest_version FROM packages WHERE id = ? COLLATE NOCASE", (package_id,))
        return Package(*rows[0]) if rows else None

    def by_product_code(self, key: str) -> list[Package]:
        """Packages that register this installed-programs key. Winget stores them lower case."""
        rows = self._query(
            "SELECT p.id, p.name, p.latest_version FROM productcodes2 c JOIN packages p ON p.rowid = c.package "
            "WHERE c.productcode = ? ORDER BY p.id", (key.lower(),))
        return [Package(*r) for r in rows]

    def search(self, text: str, limit: int = 20) -> list[Package]:
        like = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = self._query(
            "SELECT id, name, latest_version FROM packages WHERE id LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' "
            "ORDER BY length(name), id LIMIT ?", (like, like, limit))
        return [Package(*r) for r in rows]


# --- Manifests ---------------------------------------------------------------------------


def manifest_url(package_id: str, version: str, base: str = MANIFESTS_URL) -> str:
    """winget-pkgs keeps 7zip.7zip 26.06 at manifests/7/7zip/7zip/26.06/7zip.7zip.installer.yaml."""
    if not valid_id(package_id) or not _VERSION.match(version):
        raise WingetError(f"not a winget package ID and version: {package_id} {version}")
    parts = "/".join(urllib.parse.quote(p) for p in package_id.split("."))
    return f"{base}/{package_id[0].lower()}/{parts}/{urllib.parse.quote(version)}/{urllib.parse.quote(package_id)}.installer.yaml"


def fetch_manifest(package_id: str, version: str, base: str = MANIFESTS_URL) -> dict[str, Any]:
    url = manifest_url(package_id, version, base)
    try:
        with _open(url) as r:
            text = r.read(1024**2 + 1)
    except urllib.error.HTTPError as e:
        raise WingetError(f"no installer manifest for {package_id} {version} ({e.code} from {url})") from e
    if len(text) > 1024**2:
        raise WingetError(f"the manifest at {url} is larger than 1 MiB")
    manifest = yaml.safe_load(text)
    if not isinstance(manifest, dict) or manifest.get("PackageIdentifier", "").lower() != package_id.lower():
        raise WingetError(f"the manifest at {url} isn't {package_id}'s")
    return manifest


# Silent switches winget itself uses for each installer type, plus /ALLUSERS for Inno Setup,
# since lab PCs need machine-wide installs.
_DEFAULT_SILENT = {
    "nullsoft": "/S",
    "inno": "/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS",
    "burn": "/quiet /norestart",
}
# Most predictable first: MSI packages, then the common setup engines, then plain exes.
_TYPE_ORDER = ["msi", "wix", "burn", "nullsoft", "inno", "exe"]
_ARCH_ORDER = ["x64", "neutral", "x86"]
_INHERITED = ("InstallerType", "Scope", "InstallerSwitches", "ProductCode", "AppsAndFeaturesEntries",
              "InstallerUrl", "InstallerSha256")


def choose_installer(manifest: dict[str, Any], same_key: str | None = None) -> Installer:
    """The installer a 64-bit lab PC should run: machine scope, the most predictable type.

    `same_key` (an app picked from a PC) prefers the installer that registers that PC's
    installed-programs key, so every PC ends up with the same kind of install as the one it was
    picked from.
    """
    root = {k: manifest[k] for k in _INHERITED if k in manifest}
    candidates: list[tuple[int, int, Installer]] = []
    skipped: list[str] = []
    for raw in manifest.get("Installers") or []:
        inst = {**root, **raw}
        # As winget does: an installer's switches override the root's one by one, not as a whole.
        inst["InstallerSwitches"] = {**(root.get("InstallerSwitches") or {}), **(raw.get("InstallerSwitches") or {})}
        arch, wtype = str(inst.get("Architecture", "")), str(inst.get("InstallerType", "")).lower()
        if arch not in _ARCH_ORDER:
            continue
        if wtype not in _TYPE_ORDER:
            skipped.append(f"{wtype or 'unknown'} ({arch})")
            continue
        if str(inst.get("Scope", "machine")).lower() != "machine":
            skipped.append(f"{wtype} for one user ({arch})")
            continue
        switches = inst.get("InstallerSwitches") or {}
        custom = str(switches.get("Custom") or "").strip()
        if wtype in ("msi", "wix"):
            kind, args = "msi", custom
        else:
            silent = str(switches.get("Silent") or _DEFAULT_SILENT.get(wtype, "")).strip()
            if not silent:
                skipped.append(f"exe with no known silent switch ({arch})")
                continue
            # Manifests often repeat a switch we add anyway (/ALLUSERS): pass it once.
            ours = {t.casefold() for t in silent.split()}
            extra = " ".join(t for t in custom.split() if t.casefold() not in ours)
            kind, args = "exe", f"{silent} {extra}".strip()
        url, sha = str(inst.get("InstallerUrl", "")), str(inst.get("InstallerSha256", "")).lower()
        if not url.startswith("https://") or not re.fullmatch(r"[0-9a-f]{64}", sha):
            skipped.append(f"{wtype} without an https URL and SHA-256 ({arch})")
            continue
        detect = inst.get("ProductCode")
        if not detect:
            entries = inst.get("AppsAndFeaturesEntries") or []
            detect = next((e.get("ProductCode") for e in entries if isinstance(e, dict) and e.get("ProductCode")), None)
        installer = Installer(url, sha, kind, args, str(detect) if detect else None, arch, wtype)
        same = 0 if same_key and installer.detect and installer.detect.casefold() == same_key.casefold() else 1
        candidates.append((same, _ARCH_ORDER.index(arch), _TYPE_ORDER.index(wtype), installer))
    if not candidates:
        why = ", ".join(dict.fromkeys(skipped)) or "none for x64 or x86"
        raise WingetError(f"no installer a lab PC can run silently for all users: {why}")
    return min(candidates, key=lambda c: c[:3])[3]


# --- Downloads ---------------------------------------------------------------------------


def download_installer(installer: Installer, directory: Path) -> Path:
    """Downloads into `directory`/<sha256>, keeping it only if the hash matches the manifest's."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / installer.sha256
    if target.exists() and _sha256_file(target) == installer.sha256:
        return target
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        part = Path(tmp) / "installer"
        got = _download(installer.url, part, max_bytes=MAX_INSTALLER)
        if got != installer.sha256:
            raise WingetError(f"{installer.url} doesn't match the manifest's SHA-256 (got {got})")
        os.replace(part, target)
    return target


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _open(url: str, timeout: float = 60):
    if not url.startswith("https://"):
        raise WingetError(f"refusing a non-https URL: {url}")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": _USER_AGENT}), timeout=timeout)


def _download(url: str, dest: Path, max_bytes: int) -> str:
    """Streams `url` to `dest` and returns its SHA-256."""
    h = hashlib.sha256()
    size = 0
    try:
        with _open(url) as r, open(dest, "wb") as f:
            if not r.geturl().startswith("https://"):
                raise WingetError(f"{url} redirected to a non-https URL")
            while chunk := r.read(1 << 20):
                size += len(chunk)
                if size > max_bytes:
                    raise WingetError(f"{url} is larger than {max_bytes // 1024**2} MiB")
                h.update(chunk)
                f.write(chunk)
    except urllib.error.URLError as e:
        raise WingetError(f"couldn't download {url}: {e}") from e
    return h.hexdigest()
