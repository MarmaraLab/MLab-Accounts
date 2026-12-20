#!/bin/sh
# The registry's container (ADR 0011). xfs_quota finds a filesystem's quotas through its device
# node, which a container doesn't have: make it here, from the major:minor in this container's own
# mount table (so it follows the disk if the kernel names it differently after a reboot). The kernel
# only looks the node up, and Docker's device rules still refuse to open it: the container can't
# read the disk.
set -eu
homes=/srv/users
# mountinfo: ID parent major:minor root mountpoint options ... - fstype source superoptions
line=$(awk -v p="$homes" '$5 == p' /proc/self/mountinfo | tail -n 1)
fstype=$(printf '%s\n' "$line" | sed -E 's/.* - ([^ ]+) .*/\1/')
source=$(printf '%s\n' "$line" | sed -E 's/.* - [^ ]+ ([^ ]+) .*/\1/')
if [ "$fstype" = xfs ] && [ -n "$source" ] && [ ! -e "$source" ]; then
  numbers=$(printf '%s\n' "$line" | cut -d' ' -f3)
  mkdir -p "$(dirname "$source")"
  mknod "$source" b "${numbers%%:*}" "${numbers#*:}"
fi
exec /opt/mlab-registry/venv/bin/mlab-registry "$@"
