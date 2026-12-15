"""The app catalog (ADR 0007), shared by the command line and the dashboard: what's in it, what each
PC has, and adding or removing apps."""

from __future__ import annotations

from dataclasses import dataclass

from mlab_pcs import winget
from mlab_pcs.config import Settings
from mlab_pcs.db import App, Database, InstalledApp, iso, utc_now


class CatalogError(Exception):
    """Something the person asking can fix: an unknown app, an ambiguous name."""


@dataclass(frozen=True)
class CatalogEntry:
    app: App
    on_pcs: int | None           # PCs that report it installed; None when the app can't be detected
    of_pcs: int                  # PCs that report their installed programs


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


def entries(db: Database) -> list[CatalogEntry]:
    installed = db.installed()
    return [CatalogEntry(a, sum(1 for e in installed.values() if has_key(e, a.detect)) if a.detect else None,
                         len(installed)) for a in db.apps()]


def matches(db: Database, settings: Settings, pc: str) -> list[Match]:
    """What `pc` has installed, matched to winget's catalog; empty before it reports."""
    found = db.installed(pc).get(pc, [])
    if not found:
        return []
    index = winget.index(settings.apps_dir)
    catalog = {a.id.lower() for a in db.apps()}
    result = []
    for e in found:
        packages = index.by_product_code(e.key)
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
