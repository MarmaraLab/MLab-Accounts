"""The app catalog (ADR 0007), shared by the command line and the dashboard: what's in it, what each
PC has, and adding or removing apps."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from datetime import datetime

from mlab_pcs import winget
from mlab_pcs.config import Settings
from mlab_pcs.db import App, AppProgress, Database, InstalledApp, iso, utc_now

log = logging.getLogger(__name__)
# Installed-programs lists add versions and architectures to names: "7-Zip 26.06 (x64)".
_NAME_NOISE = re.compile(r"\([^)]*\)|\b(?:x64|x86|arm64|64-bit|32-bit)\b|\bv?\d+(?:\.\d+)+\b")


class CatalogError(Exception):
    """Something the person asking can fix: an unknown app, an ambiguous name."""


@dataclass(frozen=True)
class CatalogEntry:
    app: App
    on_pcs: int | None           # PCs that report it installed; None when the app can't be detected
    of_pcs: int                  # PCs that report their installed programs
    installing: tuple[str, ...] = ()            # online PCs installing this version now
    failed: tuple[tuple[str, str], ...] = ()    # (PC, error): their last try at this version failed


@dataclass(frozen=True)
class Match:
    """One of a PC's installed programs, with the winget packages it could be."""
    entry: InstalledApp
    packages: list[winget.Package]
    in_catalog: set[str]         # IDs among `packages` already in the catalog


@dataclass(frozen=True)
class Pick:
    """An app chosen to be added: the package, its version, and the installed-programs key to match."""
    package: winget.Package
    version: str
    same_key: str | None


def entries(db: Database, settings: Settings, now: datetime) -> list[CatalogEntry]:
    installed = db.installed()
    pcs = db.pcs()
    known = {pc.name for pc in pcs}
    online = {pc.name for pc in pcs if settings.is_online(pc.last_seen, now)}
    progress: dict[str, list[AppProgress]] = {}
    for p in db.app_progress():
        if p.pc in known:
            progress.setdefault(p.app.lower(), []).append(p)
    out = []
    for a in db.apps():
        mine = [p for p in progress.get(a.id.lower(), []) if p.version == a.version]
        # A PC that reports the app installed after all (by hand, or a later try) hasn't failed.
        has = {pc for pc, found in installed.items() if a.detect and has_key(found, a.detect)}
        out.append(CatalogEntry(
            a, len(has) if a.detect else None, len(installed),
            tuple(sorted(p.pc for p in mine if p.kind == "app-installing" and p.pc in online)),
            tuple(sorted((p.pc, p.error or "no reason given") for p in mine
                         if p.kind == "app-failed" and p.pc not in has))))
    return out


def plain_name(name: str) -> str:
    """A program's name without versions, architectures or case, to compare it with winget's."""
    return " ".join(_NAME_NOISE.sub(" ", name.casefold()).split())


def learn_keys(db: Database, pc: str, apps: list[App]) -> list[App]:
    """Some winget manifests name no installed-programs key (VS Code's), so the PCs can't tell
    whether those apps are installed. Such an app takes the key `pc` lists under the app's name,
    if exactly one entry has it; from then on every PC detects it. Returns `apps`, updated."""
    missing = [a for a in apps if not a.detect]
    if not missing:
        return apps
    found = db.installed(pc).get(pc, [])
    learned: dict[str, str] = {}
    for a in missing:
        name = plain_name(a.name)
        keys = {e.key for e in found if name and plain_name(e.name) == name}
        if len(keys) == 1 and db.set_app_detect(a.id, key := keys.pop()):
            log.info("%s is detected by the installed-programs key %s, learned from %s", a.id, key, pc)
            learned[a.id] = key
    return [replace(a, detect=learned[a.id]) if a.id in learned else a for a in apps]


def matches(db: Database, settings: Settings, pc: str) -> list[Match]:
    """What `pc` has installed, matched to winget's catalog; empty before it reports."""
    found = db.installed(pc).get(pc, [])
    if not found:
        return []
    index = winget.index(settings.apps_dir)
    apps = db.apps()
    catalog = {a.id.lower() for a in apps}
    # Keys winget's index doesn't know, but an app of the catalog was given (see learn_keys).
    learned = {a.detect.casefold(): a.id for a in apps if a.detect}
    result = []
    for e in found:
        packages = index.by_product_code(e.key)
        if not packages and (app_id := learned.get(e.key.casefold())) and (package := index.by_id(app_id)):
            packages = [package]
        result.append(Match(e, packages, {p.id for p in packages if p.id.lower() in catalog}))
    return result


def search(settings: Settings, text: str, limit: int = 20) -> list[winget.Package]:
    return winget.index(settings.apps_dir).search(text, limit)


def pick(db: Database, settings: Settings, target: str, from_pc: str | None = None,
         version: str | None = None) -> Pick:
    """The package for a winget ID, or for one of `from_pc`'s installed programs (by key or name)."""
    index = winget.index(settings.apps_dir)
    same_key = None
    if from_pc:
        entry = pick_installed(db.installed(from_pc).get(from_pc, []), target, from_pc)
        packages = index.by_product_code(entry.key)
        if not packages:
            raise CatalogError(f"{entry.name} isn't in winget's catalog, so it can't be added this way yet")
        if len(packages) > 1:
            raise CatalogError(f"{entry.name} matches several winget packages; add one by ID: "
                               + ", ".join(p.id for p in packages))
        package, same_key = packages[0], entry.key
    else:
        package = index.by_id(target) if winget.valid_id(target) else None
        if package is None:
            hint = ", ".join(p.id for p in index.search(target, 5))
            raise CatalogError(f"no winget package {target}" + (f"; did you mean: {hint}" if hint else ""))
    return Pick(package, version or package.latest_version, same_key)


def add(db: Database, settings: Settings, chosen: Pick, report=lambda line: None) -> App:
    """Downloads the installer, checks its hash against winget's manifest, and puts it in the catalog.
    `report` hears each step, for the command line."""
    installer = winget.choose_installer(winget.fetch_manifest(chosen.package.id, chosen.version), chosen.same_key)
    report(f"{chosen.package.name} {chosen.version}: {installer.winget_type} installer ({installer.architecture})")
    report(f"  from {installer.url}")
    winget.download_installer(installer, settings.apps_dir)
    report(f"  downloaded, SHA-256 matches the manifest: {installer.sha256}")
    old = next((a for a in db.apps() if a.id.lower() == chosen.package.id.lower()), None)
    app = App(chosen.package.id, chosen.package.name, chosen.version, installer.sha256, installer.type,
              installer.args, installer.detect, installer.url, iso(utc_now()))
    db.put_app(app)
    if old and old.sha256 != installer.sha256:
        drop_unused_installer(db, settings, old.sha256)
    return app


def remove(db: Database, settings: Settings, app_id: str) -> App | None:
    app = db.remove_app(app_id)
    if app is not None:
        drop_unused_installer(db, settings, app.sha256)
    return app


def pick_installed(entries: list[InstalledApp], target: str, pc: str) -> InstalledApp:
    """The PC's entry whose key or name is `target`; failing that, the only one whose name contains it."""
    wanted = target.casefold()
    exact = [e for e in entries if wanted in (e.key.casefold(), e.name.casefold())]
    found = exact or [e for e in entries if wanted in e.name.casefold()]
    if not found:
        raise CatalogError(f"{pc} has nothing installed called {target!r} (see: mlab-pcs apps installed {pc})")
    if len(found) > 1:
        raise CatalogError(f"{target!r} matches several of {pc}'s apps: " + ", ".join(e.name for e in found))
    return found[0]


def has_key(entries: list[InstalledApp], key: str) -> bool:
    return any(e.key.casefold() == key.casefold() for e in entries)


def drop_unused_installer(db: Database, settings: Settings, sha256: str) -> None:
    if db.app_by_sha256(sha256) is None:
        (settings.apps_dir / sha256).unlink(missing_ok=True)
