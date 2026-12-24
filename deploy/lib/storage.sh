# Step 4: the volumes the data lives on, mounted by UUID: the home folders (ADR 0003: XFS with
# project quotas) and, with MLAB_STATE_DEVICE, all server data (ADR 0021: ext4).

# A volume that's missing must never look like an empty folder: the DC would make a new domain in
# it, and the backup would save it. So Docker starts only once they're mounted (guard_docker), and
# backup, renew and refresh refuse to run without them (require_volumes).
DOCKER_GUARD=/etc/systemd/system/docker.service.d/mlab-storage.conf

prepare_storage() {
  if [ -n "${MLAB_STATE_DEVICE:-}" ]; then
    if ! mountpoint -q "$STATE" && [ -n "$(ls -A "$STATE" 2>/dev/null)" ]; then
      die "$STATE already holds data on the system disk: MLAB_STATE_DEVICE would hide it. Stop the services, move the data to the new volume, then run again"
    fi
    prepare_volume "$MLAB_STATE_DEVICE" "$STATE" ext4 defaults,nofail mlab-state --format-state "$FORMAT_STATE"
  elif grep -qE "^[^#]\S*\s+$STATE\s" /etc/fstab; then
    die "$STATE has its own volume in /etc/fstab, but MLAB_STATE_DEVICE isn't set in deploy/.env"
  fi
  mkdir -p "$HOMES"
  if [ "$MLAB_HOMES_DEVICE" = none ]; then
    warn "MLAB_HOMES_DEVICE=none: home folders on the root filesystem, without quotas"
  else
    prepare_volume "$MLAB_HOMES_DEVICE" "$HOMES" xfs defaults,prjquota,nofail mlab-homes --format-homes "$FORMAT_HOMES"
    xfs_quota -x -c 'state -p' "$HOMES" | grep -q "Enforcement: ON" \
      || die "$HOMES is mounted without project quotas: unmount it and run again"
  fi
  guard_docker
  systemctl start docker || die "Docker didn't start: see systemctl status docker"
}

# Formats the device only if it's blank and the matching --format option names it.
prepare_volume() {  # device, folder, filesystem, mount options, label, format option, device given with it
  local device=$1 folder=$2 want=$3 options=$4 label=$5 option=$6 format=$7
  local dev fstype uuid
  mkdir -p "$folder"
  dev=$(readlink -f "$device")
  fstype=$(blkid -o value -s TYPE "$dev" 2>/dev/null || true)
  if [ -z "$fstype" ]; then
    [ "$format" = "$device" ] || [ "$(readlink -f "${format:-/nonexistent}")" = "$dev" ] \
      || die "$device is blank: run again with $option $device to format it for $folder"
    [ -z "$(lsblk -no NAME "$dev" | tail -n +2)" ] && [ -z "$(wipefs -n "$dev" 2>/dev/null | tail -n +2)" ] \
      || die "$device has partitions or signatures: not formatting it"
    note "formatting $dev as ${want^^}"
    "mkfs.$want" -q -L "$label" "$dev"
    fstype=$want
  fi
  [ "$fstype" = "$want" ] || die "$device holds $fstype, not ${want^^}"
  uuid=$(blkid -o value -s UUID "$dev")
  local line="UUID=$uuid $folder $want $options 0 2"
  if ! grep -qxF "$line" /etc/fstab; then
    sed -i "\\| $folder |d" /etc/fstab
    echo "$line" >> /etc/fstab
    systemctl daemon-reload
    note "added $folder to /etc/fstab"
  fi
  mountpoint -q "$folder" || mount "$folder"
  [ "$(findmnt -no UUID --mountpoint "$folder")" = "$uuid" ] || die "$folder is mounted from another device than $device"
}

volume_folders() {
  [ -z "${MLAB_STATE_DEVICE:-}" ] || echo "$STATE"
  [ "${MLAB_HOMES_DEVICE:-none}" = none ] || echo "$HOMES"
}

# The volumes are "nofail", so the server still starts, with SSH, when one is missing. Docker doesn't.
guard_docker() {
  local folders
  folders=$(volume_folders | paste -sd' ')
  if [ -z "$folders" ]; then
    [ ! -f "$DOCKER_GUARD" ] || { rm -f "$DOCKER_GUARD"; systemctl daemon-reload; }
    return
  fi
  mkdir -p "$(dirname "$DOCKER_GUARD")"
  if write_if_changed "$DOCKER_GUARD" 644 root:root <<UNIT
# Written by deploy/bootstrap.sh (ADR 0021): no containers without the disks their data is on.
[Unit]
RequiresMountsFor=$folders
UNIT
  then
    systemctl daemon-reload
    note "Docker now waits for $folders"
  fi
}

require_volumes() {
  local folder
  for folder in $(volume_folders); do
    mountpoint -q "$folder" || die "$folder isn't mounted: its disk is missing. Nothing was done"
  done
}
