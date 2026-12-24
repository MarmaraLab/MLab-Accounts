#!/usr/bin/env bash
# Divides one big disk or RAID array into the two volumes bootstrap.sh uses (ADR 0021), with LVM:
#   deploy/make-volumes.sh [--homes-size 1T] [--state-size 200G] DEVICE
# e.g. deploy/make-volumes.sh /dev/md0
#
# The rest stays unassigned: a volume can grow later while in use, but XFS can never shrink.
# ERASES the device. It refuses if the device holds any file, is part of something else or is the
# system disk, and asks before it changes anything. The array itself isn't touched.
set -euo pipefail
die() { printf '\033[31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }
VG=mlab HOMES_SIZE=1T STATE_SIZE=200G DEVICE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --homes-size|--state-size)
      [[ ${2:-} =~ ^[0-9]+[GT]$ ]] || die "$1 needs a size like 500G or 1T"
      if [ "$1" = --homes-size ]; then HOMES_SIZE=$2; else STATE_SIZE=$2; fi
      shift ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) die "unknown option: $1 (see --help)" ;;
    *) [ -z "$DEVICE" ] || die "one device only"; DEVICE=$1 ;;
  esac
  shift
done

# --- Checks: nothing changes in this part ---
[ -n "$DEVICE" ] || die "which device? (see --help)"
[ "$(id -u)" -eq 0 ] || die "run as root"
for tool in pvcreate vgcreate lvcreate wipefs findmnt; do
  command -v "$tool" >/dev/null || die "$tool is missing: install lvm2 and util-linux"
done
dev=$(readlink -f "$DEVICE")
[ -b "$dev" ] || die "$DEVICE isn't a block device"
! vgs "$VG" >/dev/null 2>&1 || die "there's already an LVM group named $VG: the volumes exist (see lvs)"
[ "$(lsblk -nro NAME "$dev" | wc -l)" -eq 1 ] || die "$DEVICE has partitions or volumes on it"
! swapon --show=NAME --noheadings | xargs -r readlink -f | grep -qxF "$dev" || die "$DEVICE is swap"
size=$(blockdev --getsize64 "$dev")
need=$(( $(numfmt --from=iec "$HOMES_SIZE") + $(numfmt --from=iec "$STATE_SIZE") + 1024 * 1024 * 1024 ))
[ "$size" -ge "$need" ] || die "$DEVICE has $(numfmt --to=iec "$size"): too small for $HOMES_SIZE + $STATE_SIZE"

fstype=$(blkid -p -o value -s TYPE "$dev" || true)
mapfile -t mounts < <(findmnt -nro TARGET --source "$dev" || true)
uuid=""
if [ -z "$fstype" ]; then
  [ -z "$(wipefs -n "$dev")" ] || die "$DEVICE holds something this script doesn't know (see wipefs -n $DEVICE)"
else
  case "$fstype" in ext4|xfs|btrfs) ;; *) die "$DEVICE holds $fstype: not touching it" ;; esac
  uuid=$(blkid -p -o value -s UUID "$dev")
  [ ${#mounts[@]} -le 1 ] || die "$DEVICE is mounted in several places: ${mounts[*]}"
  case "${mounts[0]:-}" in /|/boot|/boot/*|/usr|/var|/home) die "$DEVICE is the system's ${mounts[0]}" ;; esac
  if [ -n "${mounts[0]:-}" ]; then
    look=${mounts[0]}
  else
    look=$(mktemp -d)
    trap 'umount "$look" 2>/dev/null || true; rmdir "$look" 2>/dev/null || true' EXIT
    mount -o ro "$dev" "$look"
  fi
  files=$(find "$look" -xdev -mindepth 1 ! -path "$look/lost+found" -printf '%P\n' -quit)
  if [ -n "$files" ]; then
    ls -la "$look" >&2
    die "$DEVICE isn't empty. Move those files away first"
  fi
  [ -n "${mounts[0]:-}" ] || { umount "$look"; rmdir "$look"; trap - EXIT; }
fi

echo "This will be ERASED (it holds no files):"
lsblk -o NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS "$dev" | sed 's/^/    /'
[ -z "${mounts[0]:-}" ] || echo "    ${mounts[0]} is unmounted, and leaves /etc/fstab (a copy stays in /etc/fstab.before-mlab)."
echo "and divided into:"
echo "    /dev/$VG/homes  $HOMES_SIZE  home folders"
echo "    /dev/$VG/state  $STATE_SIZE  server data"
echo "    unassigned  $(numfmt --to=iec $((size - need + 1024 * 1024 * 1024)))"
md=/sys/block/$(basename "$dev")/md
if [ -f "$md/degraded" ] && [ "$(cat "$md/degraded")" != 0 ]; then
  echo "NOTE: the array isn't complete ($(cat "$md/sync_action")): until it is, one failed disk may lose everything."
fi
read -r -p "Type ERASE to go on: " answer || true
[ "${answer:-}" = ERASE ] || die "not confirmed, nothing was changed"

# --- Changes ---
if [ -n "${mounts[0]:-}" ]; then umount "${mounts[0]}"; fi
if [ -n "$uuid" ] && grep -qE "^(UUID=\"?$uuid\"?|/dev/disk/by-uuid/$uuid|$dev)\s" /etc/fstab; then
  cp -a /etc/fstab /etc/fstab.before-mlab
  sed -i -E "\\#^(UUID=\"?$uuid\"?|/dev/disk/by-uuid/$uuid|$dev)[[:space:]]#d" /etc/fstab
  systemctl daemon-reload
fi
# An empty folder left behind would take files onto the system disk.
if [ -n "${mounts[0]:-}" ]; then rmdir "${mounts[0]}" 2>/dev/null || true; fi
wipefs -qa "$dev"
pvcreate -q "$dev"
vgcreate -q "$VG" "$dev"
lvcreate -q -y -W y -L "$HOMES_SIZE" -n homes "$VG"
lvcreate -q -y -W y -L "$STATE_SIZE" -n state "$VG"
udevadm settle
echo
lvs "$VG"
cat <<MSG

Done. In deploy/.env:
    MLAB_HOMES_DEVICE=/dev/$VG/homes
    MLAB_STATE_DEVICE=/dev/$VG/state
Then:
    sudo deploy/bootstrap.sh --format-homes /dev/$VG/homes --format-state /dev/$VG/state
MSG
