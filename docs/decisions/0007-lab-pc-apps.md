# 0007: Lab PC apps: winget's catalog, installed by our agent

- Status: Accepted (2026-12-20)
- Date: 2026-12-14

## Context

Teachers want to add apps to the lab PCs themselves, and see them appear on every PC during the
lesson. Ideally they'd pick an app that's already installed on one PC and have every other PC get
it.

Options considered:
- **Copy an installed app from one PC.** This doesn't work in general:
  - Installs spread over Program Files, the registry, services, drivers and per-user data.
  - Copying a lab PC's files would let one tampered PC push malware to every PC, installed as
    SYSTEM.
  - Licences don't allow it.
- **Record an install into a package** (App-V on Windows Education/Enterprise, the MSIX
  Packaging Tool). This needs a clean machine and an admin for every app and every update. It's
  worth keeping for apps whose installers misbehave.
- **Run each vendor's own installer silently.** This is what winget, Microsoft's package manager,
  does. Its catalog is public and open source (MIT) and lists, for about 17,000 packages:
  - the vendor's download URL;
  - the installer's SHA-256;
  - the silent-install switches;
  - the key the app registers in Windows' installed-programs list (the "product code").

## Decision

Lab PCs install apps from winget's catalog, through our server, run by `mlab-agent`. The server
also adds two installers of its own the same way: Veyon on every PC, and the teacher program on
teacher PCs (ADR 0014).

1. **The agent reports what each PC has.** It reads the machine-wide installed-programs list and
   sends it with a check-in when it changes. The list leaves out system components and updates,
   and contains no personal data.
2. **The server matches it to winget.** It keeps a copy of winget's own index, `source2.msix`
   from Microsoft's CDN, a SQLite database, refreshed daily. The index lists the product codes
   each package registers, and a product code is the installed-programs key's name, so a PC's
   entry finds its package exactly. Nothing is matched by name.
3. **An admin picks an app**, either one a PC has (`mlab-pcs apps add 7-zip --from PC`) or any
   package ID. The server:
   - fetches that version's installer manifest from the winget-pkgs repository;
   - chooses the installer for 64-bit PCs. It must be machine-wide, MSI if there is one, and
     otherwise a setup engine with known silent switches (NSIS, Inno, Burn) or an exe whose
     manifest gives them. When the app was picked from a PC, the installer that registers that
     PC's key comes first, so every PC gets the same kind of install;
   - downloads it from the vendor and keeps it only if its SHA-256 matches the manifest.
4. **The config lists the catalog**: for each app its ID, version, installer hash, type, silent
   switches and the installed-programs key that shows it's installed.
   - Some manifests name no key (VS Code's, for one). Such an app takes the key of the PC entry
     that has its name, ignoring versions and architectures ("7-Zip 26.06 (x64)" is "7-Zip"), as
     soon as a PC that has it checks in. It takes it only when exactly one entry matches, and
     keeps it from then on. Until then the dashboard shows its install count as unknown.
5. **Every agent installs it at its next check-in** (every 30 s):
   - it downloads the installer from our server, never from the internet, into a folder only
     SYSTEM and Administrators can write to;
   - it checks the hash, runs it silently as SYSTEM with no window, and deletes it;
   - an app already on the PC is taken as it is, unless its version is older than the catalog's;
     apps the agent installed are upgraded when the catalog's installer changes;
   - success and failures (with the exit code) come back as events, and a failure is retried
     after 15 minutes.

Removing an app from the catalog stops new installs. Uninstalling from PCs isn't built yet.

## Trial (2026-12-14, agent 0.5.0)

On the Windows 11 laptop, against the trial server:
- The laptop reported 13 programs. 7 matched winget packages by their key, including 7-Zip,
  LibreOffice, Chrome and TightVNC.
- `apps add 7-zip --from <laptop>`:
  - the server chose 7-Zip 26.06's x64 exe, since the laptop's install has the exe's key, not the
    MSI's;
  - the hash matched;
  - the laptop, which had 26.02, upgraded about 5 s after its next check-in. The installer was
    deleted and `apps` shows 1/1 PCs.
- `apps add Notepad++.Notepad++`: the x64 MSI installed about 5 s after the next check-in.
- Of 13 common school apps checked against the real catalog (GeoGebra, Scratch, Python, Arduino
  IDE, LibreOffice, Firefox, Chrome, Inkscape, GIMP, Thonny, VLC, 7-Zip, Notepad++), all 13 had
  an installer the server can run silently for all users. Most are MSI.

## Consequences

- An admin adds an app with one command, and every PC has it within a minute, with no image
  rebuild and no packaging work. Updating means adding the newer version.
- Trust:
  - A lab PC never supplies bits: it only reports names and keys, which the server caps and uses
    only to look things up.
  - Installers come from the vendor URLs in winget's community-reviewed manifests, pinned by
    SHA-256. The server checks the hash when it downloads, and every agent checks it again.
  - Installers run as SYSTEM, so adding apps stays an admin action on the server until there are
    staff accounts with roles. A teacher-facing app then needs an approval step.
  - Checking the installer's Authenticode signature on the server is a possible addition.
- Licensing: only free or school-licensed apps belong in the catalog. That's the admin's call;
  the server doesn't check licences.
- A whole room downloads an installer at once over Wi-Fi. That's fine for small apps; large ones
  (LibreOffice is about 350 MB) should be added outside lessons, or a pre-download step added
  later.
- Apps not in winget, or with no silent installer, can't be added yet. Two possible ways:
  uploading an installer with its switches, or an App-V package on Education PCs.
- To build next:
  - uninstall (MSI by product code; others by their silent uninstall string);
  - per-room catalogs;
  - a teacher UI on top of the same server commands.
