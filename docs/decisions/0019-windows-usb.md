# 0019: Lab PCs get Windows from a USB stick we prepare

- Status: Accepted
- Date: 2026-12-23

## Context

- **The lab PCs are reinstalled before they join.** Students have used them, so what's on them can't
  be trusted. They're ThinkPads sold with Windows Pro, and they become Windows 11 Education (ADR 0006).
- **There are many of them, and one or two people.** Setup's questions, answered by hand on every PC,
  take time and come out differently each time.
- **The licence comes later.** The PCs run unactivated at first and are activated once the school has
  its key.
- **Windows Setup would pick the wrong edition.** A PC sold with Pro has a Pro key in its firmware, and
  Setup installs what that key says unless it's given another.
- **The server may not be there yet** on the day the PCs are installed.

## Options

- **Setup by hand from Microsoft's own stick:** nothing to build, about 15 answers per PC.
- **A disk image copied to every PC:** needs one prepared PC, Windows' `sysprep`, and a new image for
  every change. Our agent already installs the programs, language and settings, so the image would
  hold little.
- **Installing over the network (PXE):** needs wired PCs and changes to the school's DHCP. The PCs are
  on Wi-Fi.
- **A customised Windows ISO with the updates in it:** has to be rebuilt every month.
- **Microsoft's unmodified ISO plus an answer file, on a stick.** Chosen.

## Decision

`deploy/pc/make-usb.sh` turns Microsoft's normal ISO into a stick, on any Linux machine.

- **The ISO is the normal multi-edition one** from Microsoft's download page, in Turkish: the PCs are
  then Turkish from the start. An evaluation ISO is refused: Windows from it can never be activated.
- **Only Education goes on the stick,** with Microsoft's published setup key for it. That key picks the
  edition over the firmware's and activates nothing.
- **Setup asks one thing: which disk to install on.** The answer file doesn't choose, since a wrong
  guess erases the wrong disk.
- **At the first sign-in a script** asks for the PC's name and leaves two shortcuts on the desktop: "MLab - Connect" for the
  school Wi-Fi (ADR 0023) and "MLab - Join", which runs `join-pc.ps1`. Joining is a separate step, because Windows Update
  should finish first and the server may come later.
- **The same script first removes what Setup leaves behind:** a copy of the answer file with the
  administrator's password (`C:\Windows\Panther\unattend-original.xml`, readable by every user), and one
  more automatic sign-in than the answer file asks for. Both were seen in the test.
- **Activation:** `slmgr /ipk <the school's key>`, then `slmgr /ato`, on each PC.
- **The settings are in `deploy/pc/usb/usb.env`** (gitignored): the local administrator, the Wi-Fi, the
  domain and the server's address.

## Consequences

- **The stick and its image hold two passwords in readable form,** the local administrator's and the
  Wi-Fi's. Keep the stick locked away and delete the image afterwards. Every PC installed from it has
  the same local administrator password.
- **Everything on the chosen disk is lost.** Old partitions are deleted by hand on Setup's disk page.
- **Until it's activated,** Windows shows a watermark and blocks its personalisation settings. An
  Education licence is still needed: installing first doesn't replace it.
- **A new Windows version means a new ISO and stick.** PCs already installed get it as an update.

## Tested

On a test VM with a Pro key in its firmware (2026-12-23), from the stick to the PC in the dashboard:
Education installed over an older Windows, no password left on the disk, no automatic sign-in after
the restart, and the domain joined with the shortcut. Not tested yet: a real stick and laptop, Secure
Boot, the Wi-Fi profile, and the Turkish ISO (the English one was used).
