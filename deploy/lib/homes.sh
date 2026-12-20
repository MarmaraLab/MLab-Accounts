# Step 4: the home folders' filesystem (ADR 0003): XFS with project quotas, mounted by UUID.

prepare_homes() {
  mkdir -p "$HOMES"
  if [ "$MLAB_HOMES_DEVICE" = none ]; then
    warn "MLAB_HOMES_DEVICE=none: home folders on the root filesystem, without quotas"
    return
  fi
  local dev fstype uuid
  dev=$(readlink -f "$MLAB_HOMES_DEVICE")
  fstype=$(blkid -o value -s TYPE "$dev" 2>/dev/null || true)
  if [ -z "$fstype" ]; then
    [ "$FORMAT_HOMES" = "$MLAB_HOMES_DEVICE" ] || [ "$(readlink -f "${FORMAT_HOMES:-/nonexistent}")" = "$dev" ] \
      || die "$MLAB_HOMES_DEVICE is blank: run again with --format-homes $MLAB_HOMES_DEVICE to make it the home folders' filesystem"
    [ -z "$(lsblk -no NAME "$dev" | tail -n +2)" ] && [ -z "$(wipefs -n "$dev" 2>/dev/null | tail -n +2)" ] \
      || die "$MLAB_HOMES_DEVICE has partitions or signatures: not formatting it"
    note "formatting $dev as XFS"
    mkfs.xfs -q -L mlab-homes "$dev"
    fstype=xfs
  fi
  [ "$fstype" = xfs ] || die "$MLAB_HOMES_DEVICE holds $fstype, not XFS"
  uuid=$(blkid -o value -s UUID "$dev")
  local line="UUID=$uuid $HOMES xfs defaults,prjquota,nofail 0 2"
  if ! grep -qxF "$line" /etc/fstab; then
    sed -i "\\| $HOMES |d" /etc/fstab
    echo "$line" >> /etc/fstab
    systemctl daemon-reload
    note "added to /etc/fstab"
  fi
  mountpoint -q "$HOMES" || mount "$HOMES"
  xfs_quota -x -c 'state -p' "$HOMES" | grep -q "Enforcement: ON" \
    || die "$HOMES is mounted without project quotas: unmount it and run again"
}
