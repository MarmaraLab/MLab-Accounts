# Step 1: what must be true before anything changes.

check_settings() {
  local missing=() name
  for name in MLAB_DOMAIN MLAB_SERVER_IP MLAB_SERVER_IFACE MLAB_LAN_SUBNETS MLAB_ADMIN_SSH_FROM MLAB_HOMES_DEVICE; do
    [ -n "${!name:-}" ] || missing+=("$name")
  done
  [ ${#missing[@]} -eq 0 ] || die "deploy/.env must set: ${missing[*]}"
  [[ ${MLAB_DOMAIN,,} =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]] || die "MLAB_DOMAIN isn't a domain name: $MLAB_DOMAIN"
  [[ $MLAB_SERVER_IP =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "MLAB_SERVER_IP must be an IPv4 address"
  local list
  for list in MLAB_LAN_SUBNETS MLAB_WEB_SUBNETS MLAB_ADMIN_SSH_FROM; do
    valid_networks "${!list:-}" || die "$list: not a list of networks"
  done
  in_networks "$MLAB_SERVER_IP" "$MLAB_LAN_SUBNETS" || warn "MLAB_SERVER_IP isn't in MLAB_LAN_SUBNETS"
  if [ -n "${MLAB_BACKUP_REPO:-}" ] && [ -z "${MLAB_BACKUP_PASSWORD:-}" ]; then
    die "MLAB_BACKUP_REPO is set but MLAB_BACKUP_PASSWORD isn't"
  fi
  [ -n "${MLAB_BACKUP_REPO:-}" ] || warn "MLAB_BACKUP_REPO is empty: no backups"
  case "${MLAB_SCREENS:-false}" in true|false) ;; *) die "MLAB_SCREENS must be true or false" ;; esac
  case "${MLAB_PUBLIC_WEB:-false}" in true|false) ;; *) die "MLAB_PUBLIC_WEB must be true or false" ;; esac
  case "${MLAB_HOME:-false}" in true|false) ;; *) die "MLAB_HOME must be true or false" ;; esac
  if [ "${MLAB_HOME:-false}" = true ] && [ "${MLAB_PUBLIC_WEB:-false}" != true ]; then die "MLAB_HOME=true needs MLAB_PUBLIC_WEB=true"; fi
  case "${MLAB_VEYON:-false}" in true|false) ;; *) die "MLAB_VEYON must be true or false" ;; esac
  case "${MLAB_REMOTE:-false}" in true|false) ;; *) die "MLAB_REMOTE must be true or false" ;; esac
  [ -z "${MLAB_JOIN_PASSWORD:-}" ] || [ ${#MLAB_JOIN_PASSWORD} -ge 7 ] || die "MLAB_JOIN_PASSWORD needs at least 7 characters"
  case "${MLAB_PCS_OIDC_MFA:-off}" in off|admins|everyone) ;; *) die "MLAB_PCS_OIDC_MFA must be off, admins or everyone" ;; esac
  [[ ${MLAB_PCS_KEEP_DAYS:-30} =~ ^[0-9]{1,2}$ && 10#${MLAB_PCS_KEEP_DAYS:-30} -le 90 ]] || die "MLAB_PCS_KEEP_DAYS must be a number of days, 0 to 90"
  check_apps
  if [ -n "${MLAB_LOGO:-}" ]; then
    [ -f "$MLAB_LOGO" ] || die "MLAB_LOGO: no such file: $MLAB_LOGO"
    [ "$(head -c 8 "$MLAB_LOGO" | od -An -tx1 | tr -d ' \n')" = 89504e470d0a1a0a ] || die "MLAB_LOGO must be a PNG file"
  fi
  if [ "${MLAB_SCREENS:-false}" = true ] && [ "${MLAB_VEYON:-false}" != true ] \
      && [ -z "${MLAB_PCS_VEYON_CONFIG:-}${MLAB_PCS_VEYON_PRIVATE_KEY:-}" ]; then
    die "MLAB_SCREENS=true needs MLAB_VEYON=true (or MLAB_PCS_VEYON_CONFIG, or MLAB_PCS_VEYON_PRIVATE_KEY)"
  fi
}

# The PC server's container sees only $STATE/pcs: files it's given must be in there. Checked once
# the volumes are mounted (lib/storage.sh).
check_pc_files() {
  local name value
  for name in $(compgen -e | grep '^MLAB_PCS_' || true); do
    value=${!name}
    case "$value" in
      /*) case "$value" in
            "$STATE/pcs/files/"*) [ -f "$value" ] || die "$name: no such file: $value" ;;
            *) die "$name must be a file in $STATE/pcs/files/, where the PC server can see it: $value" ;;
          esac ;;
    esac
  done
}

check_host() {
  [ "$(id -u)" -eq 0 ] || die "run as root"
  if [ "$NO_PACKAGES" != 1 ]; then
    . /etc/os-release
    case "$ID" in ubuntu|debian) ;; *) die "$PRETTY_NAME: install docker, compose, nftables, xfsprogs and restic by hand and run with --no-packages" ;; esac
  fi
  ip -4 -o addr show dev "$MLAB_SERVER_IFACE" 2>/dev/null | grep -q " $MLAB_SERVER_IP/" \
    || die "$MLAB_SERVER_IP isn't on $MLAB_SERVER_IFACE (this script never changes the network settings)"
  [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] \
    || warn "the clock isn't synchronised: Kerberos needs PCs within 5 minutes of the server"
  local mem disk
  mem=$(awk '/MemTotal/ {print int($2 / 1024)}' /proc/meminfo)
  disk=$(df -P -B1M / | awk 'NR == 2 {print $4}')
  [ "$mem" -ge 1800 ] || warn "${mem} MB of RAM: building the images needs about 2 GB (swap helps)"
  # What earlier builds left behind can go: it only makes the next build slower.
  if [ "$disk" -lt 8000 ] && command -v docker >/dev/null; then
    docker builder prune -af >/dev/null 2>&1 || true
    disk=$(df -P -B1M / | awk 'NR == 2 {print $4}')
  fi
  [ "$disk" -ge 8000 ] || die "${disk} MB free on /: at least 8 GB is needed for the images"
  if [ "$MLAB_HOMES_DEVICE" != none ]; then
    [ -b "$(readlink -f "$MLAB_HOMES_DEVICE")" ] || die "MLAB_HOMES_DEVICE $MLAB_HOMES_DEVICE isn't a block device"
  fi
  if [ -n "${MLAB_STATE_DEVICE:-}" ]; then
    [ -b "$(readlink -f "$MLAB_STATE_DEVICE")" ] || die "MLAB_STATE_DEVICE $MLAB_STATE_DEVICE isn't a block device"
    [ "$(readlink -f "$MLAB_STATE_DEVICE")" != "$(readlink -f "$MLAB_HOMES_DEVICE")" ] \
      || die "MLAB_STATE_DEVICE and MLAB_HOMES_DEVICE are the same device"
  fi
}
