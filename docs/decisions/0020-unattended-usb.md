# 0020: The USB stick can install a lab PC without anyone at it

- Status: Proposed
- Date: 2026-12-23
- Changes ADR 0019 in one point: Setup no longer always asks for the disk.

## Context

- **About 30 PCs are to be installed.** With ADR 0019's stick, each one needs someone at Setup's disk
  page and again at the end, to type a name. The stick stays in for the whole 15 to 20 minutes.
- **ADR 0019 left the disk to a person** because a wrong guess erases the wrong disk. The lab PCs are
  all the same model with one internal disk, so for them there's little to guess.

## Options

- **An agent on the old Windows** that makes a partition, puts the installer there and starts it.
  Possible, but each PC still needs an administrator at it once, 8 GB has to reach it, it depends on a
  Windows that students have used, and a failure halfway needs a stick anyway.
- **Installing over the network (PXE):** ruled out in ADR 0019, and unchanged.
- **A disk in Setup's answer file:** erases disk 0 of whatever PC the stick is put in.
- **A check before Setup starts, which erases only the PCs we mean.** Chosen.

## Decision

- **The stick is needed only until the first restart.** Setup copies our files to `C:\MLab` with
  Windows (its `$OEM$` folder), so the stick can go on to the next PC.
- **A PC's name comes from a list** of serial numbers and names, `deploy/pc/usb/pcs.csv` (gitignored).
  A PC that isn't on it asks for its name, as before.
- **The disk is erased without the disk page only if `MLAB_USB_ERASE_MODEL` is set.** It's empty by
  default, and Setup then asks as in ADR 0019. When it's set, a script in Setup's boot image checks the
  PC first (`deploy/pc/usb/boot/start.js`) and goes ahead only if:
  - the PC is exactly that model;
  - it has one disk besides the stick, and that one isn't a USB disk;
  - it's on the list of serial numbers, if the stick has a list. A PC that isn't on it waits for
    someone to press OK;
  - nobody stops it within 60 seconds. The screen shows the PC, its name and the disk, and Enter or Esc
    cancels;
  - this stick hasn't installed Windows on it before. Otherwise a PC set to start from USB would be
    erased again at every restart. It asks, and doesn't go on by itself.
- **Anything else, an error included, gives Setup's disk page.**
- **Joining the domain stays a separate visit,** after Windows Update (ADR 0019).

## Consequences

- **A PC of that model that isn't ours is erased if nobody stops it** and the stick has no list. With a
  list it isn't: use one.
- **The list has to be made first,** from the serial numbers on the PCs' labels.
- **Several sticks can go round the room:** plug in, choose the stick, take it out after the first
  restart.
- **We now change Setup's boot image** (two entries added to `boot.wim`), so a new Windows version needs
  one test install. Secure Boot should still accept the stick: it checks the boot files, which stay
  Microsoft's.
- **The stick also holds the PCs' serial numbers.** It already had to be locked away.

## Tested

On test VMs (2026-12-23), with a made-up model and PC list:

- A listed PC, untouched: erased after the countdown, Windows installed with the stick taken out at the
  first restart, named from the list, and stopped at the sign-in screen. No password was left on the
  disk (admin's or Wi-Fi's), and only administrators can open `C:\MLab`.
- Started from the stick again at the first restart: it asked and erased nothing. Pressing OK erased
  the installed Windows and started over.
- Setup's disk page came up, with nothing erased, for a PC not on the list (Cancel), a model with one
  more letter in its name, and a second internal disk. A USB disk as the only other disk was refused too.
- With both options off, `boot.wim` is the same as Microsoft's.

Not tested yet: a real stick and laptop, Secure Boot, and the Turkish ISO.
