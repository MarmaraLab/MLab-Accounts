# 0021: The server's data can live on its own volumes, on a RAID array

- Status: Proposed
- Date: 2026-12-24

## Context

- ADR 0011 puts the home folders on their own XFS filesystem and everything else
  (`/var/lib/mlab`: the domain, the databases, the secrets) on the system disk.
- The school's server has one old, small system disk and three larger disks in a RAID 5 array. With
  that layout the array protects the home folders, but not the accounts: if the system disk dies,
  nobody can sign in until the backup is restored.
- A data volume that is missing at boot is dangerous. Its folder is still there, empty: the DC's
  container would make a new domain in it, and the nightly backup would save empty home folders.
  This was already possible with the home folders' disk.

## Decision

- **One LVM group on the array, with two volumes:** `homes` (XFS with project quotas, as before) and
  `state` (ext4, mounted at `/var/lib/mlab`). Part of the array stays unassigned: both filesystems can
  grow while in use, but XFS can't shrink.
- **`deploy/make-volumes.sh DEVICE`** makes them (1 TB and 200 GB unless told otherwise). It refuses a
  device that holds any file, is in use by something else or is the system's, and asks before it erases.
  It doesn't create arrays, and it works on a plain disk too.
- **`MLAB_STATE_DEVICE`** in `deploy/.env` names the volume for `/var/lib/mlab`. It's optional: empty
  keeps ADR 0011's layout. Like the homes device, it's formatted only when it's blank and
  `--format-state` names it. If `/var/lib/mlab` already holds data on the system disk, the script stops.
- **Nothing runs without the volumes.** They stay `nofail`, so the server boots and answers SSH without
  them, but Docker requires both mounts (a systemd drop-in), and `backup`, `renew` and `refresh` stop
  with an error. This also applies when only the home folders have their own device.

## Alternatives

- **ext4 for the home folders.** It has project quotas too, but the registry's quota code uses
  `xfs_quota` and is tested with XFS. Changing it gains nothing.
- **The whole array as one XFS filesystem.** Simpler, but home folders could fill the space the domain's
  database needs, and the space could never be divided differently.
- **Partitions instead of LVM.** They can't be resized freely.

## Consequences

- If the system disk dies, a new one needs only Ubuntu, this checkout and the same `deploy/.env`: the
  script finds the volumes and carries on, without a restore.
- RAID isn't a backup: deleted files, ransomware and a lost server still need `MLAB_BACKUP_REPO` on
  another disk or machine.
- `deploy/.env` is on the system disk. Keep the copy ADR 0011 asks for.
- Docker's images and containers stay on the system disk. They can be rebuilt.
- Nothing reports a failed disk in the array yet.

## Tested

On a test VM (Ubuntu 26.04, 2026-12-24) with three 12 GB disks in RAID 5:

- `make-volumes.sh` refused: the system disk, an array member, a file at the top, a hidden file, a file
  in `lost+found`, a volume in use, a device that's too small, an answer other than ERASE, and a second run.
- The whole stack ran from the two volumes: two made-up students with quotas, and a backup. A second run
  of `bootstrap.sh` recreated no container.
- One array disk failed while running, and one missing at boot: everything kept working or came up
  (46 seconds after the start).
- Two disks missing: the server booted with SSH, Docker stayed off, `/var/lib/mlab` stayed empty, and
  `backup`, `renew`, `refresh` and `bootstrap.sh` itself stopped with an error. Any `docker` command
  waits up to 90 seconds before it fails. With the disks back, everything started by itself.
- A blank system disk with the same array and `.env`: `bootstrap.sh` without the `--format` options brought
  back the same domain, accounts, quotas and files, from the volumes alone.
- Both volumes grew by 1 GB while in use. `restore` onto blank volumes brought everything back too, on a
  system whose `/etc/fstab` still named the old ones. The first try stopped without a message, because
  Docker was started before the volumes were ready; it's now started after them.
- An older test server, with only its home folders on their own disk, upgraded and stayed healthy.
- Not tested: real disks, and moving an existing `/var/lib/mlab` onto a volume.
