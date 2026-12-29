#!/usr/bin/env bash
# The MLab server, from nothing to running (ADR 0011). Run as root from the repository checkout,
# with deploy/.env filled in (see deploy/.env.example and deploy/README.md):
#
#   deploy/bootstrap.sh [--format-homes DEVICE] [--format-state DEVICE] [--no-packages] [--no-firewall]
#       install, apply changed settings, upgrade (after checking out a newer release)
#   deploy/bootstrap.sh restore [SNAPSHOT]     a fresh machine from the backup, then as above
#   deploy/bootstrap.sh backup                 the nightly backup (a timer runs it)
#   deploy/bootstrap.sh renew                  renew certificates with fewer than 60 days left
#   deploy/bootstrap.sh refresh                rebuild the images on fresh base images
#
# Every step checks what's already there and does only what's missing.
set -euo pipefail
DEPLOY=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
. "$DEPLOY/lib/common.sh"
for lib in "$DEPLOY"/lib/*.sh; do [ "$lib" = "$DEPLOY/lib/common.sh" ] || . "$lib"; done

COMMAND=install NO_PACKAGES=0 NO_FIREWALL=0 FORMAT_HOMES="" FORMAT_STATE="" SNAPSHOT="" KEYTAB_CHANGED=0
while [ $# -gt 0 ]; do
  case "$1" in
    install|backup|renew|refresh) COMMAND=$1 ;;
    restore) COMMAND=restore; [ $# -gt 1 ] && [[ $2 != -* ]] && { SNAPSHOT=$2; shift; } ;;
    --no-packages) NO_PACKAGES=1 ;;
    --no-firewall) NO_FIREWALL=1 ;;   # leaves the host's firewall as it is
    --format-homes) [ $# -gt 1 ] || die "--format-homes needs a device"; FORMAT_HOMES=$2; shift ;;
    --format-state) [ $# -gt 1 ] || die "--format-state needs a device"; FORMAT_STATE=$2; shift ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
  shift
done

load_env "$DEPLOY/.env"
exec 9>/run/mlab-bootstrap.lock
# The timers' jobs wait: after a long power cut they all start at once, and a backup must not be skipped.
case "$COMMAND" in backup|renew|refresh) wait=3600 ;; *) wait=0 ;; esac
flock -w "$wait" 9 || die "another bootstrap.sh is running"

start_all() {
  step "Starting"
  compose up -d --build --wait --remove-orphans
  # Every upgrade leaves old images and build cache behind, and would fill the disk in time.
  docker image prune -f >/dev/null
  # The cap must hold one whole build (about 6 GB with the screens): with less, every run would
  # rebuild all images and restart the DC.
  docker builder prune -f --max-used-space 8GB >/dev/null 2>&1 || true
  if [ "${MLAB_SCREENS:-false}" != true ]; then  # a profile's services aren't orphans
    docker compose --project-directory "$DEPLOY" -f "$DEPLOY/compose.yml" --env-file "$CONFIG/compose.env" \
      --profile screens rm -sf veyon-webapi >/dev/null 2>&1 || true
  fi
  local service
  for service in "$@"; do compose restart "$service" >/dev/null && note "restarted $service"; done
  compose ps --format '{{.Service}}: {{.Status}}' | sed 's/^/    /'
}

# Whoever has a second factor in Authelia is asked for it (ADR 0026): the PC server keeps who that is, and
# this tells it about any it doesn't know of, such as those from before.
mark_second_factors() {
  local accounts
  accounts=$(python3 -I - "$STATE/authelia/db.sqlite3" <<'PY'
import re, sqlite3, sys
db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
rows = db.execute("SELECT username FROM totp_configurations UNION SELECT username FROM webauthn_credentials")
print(" ".join(name for name, in rows if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name)))
PY
  )
  # shellcheck disable=SC2086  # one word per account
  [ -z "$accounts" ] || compose exec -T pcs /opt/mlab-pcs/venv/bin/mlab-pcs --env /nonexistent/.env second-factor found $accounts
}

case "$COMMAND" in backup|refresh|renew) require_volumes ;; esac
case "$COMMAND" in
  backup)
    run_backup
    exit 0 ;;
  refresh)
    step "Rebuilding the images on fresh base images"
    compose build --pull --quiet
    prepare_pc_files --pull
    compose up -d --wait --remove-orphans
    docker image prune -f >/dev/null
    exit 0 ;;
  renew)
    renewed=$(issue_certs)
    if [ -n "$renewed" ]; then
      write_config > /dev/null
      for service in $renewed; do compose restart "$service" >/dev/null; note "restarted $service"; done
    fi
    exit 0 ;;
esac

step "Checks"
check_settings
check_host
step "Packages"
install_packages
step "Firewall"
reserve_ports
if [ "$NO_FIREWALL" = 1 ]; then warn "not changed (--no-firewall)"; else apply_firewall; fi
step "Storage"
prepare_storage
check_pc_files
if [ "$COMMAND" = restore ]; then
  step "Restoring from the backup"
  run_restore "${SNAPSHOT:-latest}"
fi
step "Secrets"
make_secrets
step "Programs and files for the PCs"
prepare_pc_files
step "Settings"
# shellcheck disable=SC2207  # service names, one per line
restart=($(write_config))
step "Domain"
setup_domain
[ "$KEYTAB_CHANGED" = 1 ] && restart+=(pcs)
# shellcheck disable=SC2207
restart=($(printf '%s\n' "${restart[@]}" | sort -u))
start_all "${restart[@]}"
mark_second_factors
# Staff made without the registry, such as the first admin: connected apps know only whom it lists (ADR 0038).
compose exec -T registry /opt/mlab-registry/venv/bin/mlab-registry adopt-staff --apply | sed 's/^/    /' \
  || warn "couldn't check for staff missing from the registry: mlab registry adopt-staff"
if [ -f "$PENDING" ]; then  # set by run_restore; kept until these steps succeed
  step "After the restore"
  compose exec -T dc samba-tool ntacl sysvolreset
  note "sysvol's permissions rebuilt from the GPOs"
  compose exec -T registry /opt/mlab-registry/venv/bin/mlab-registry homes --apply
  rm -f "$PENDING"
fi
step "Timers"
install_timers

step "Done. Left to do by hand:"
note "- Copy $USB to a USB stick. On each PC, double-click join.cmd in it (ADR 0015). It sets the DNS rule for"
note "  $(realm), installs the agent and joins the domain; the internal CA reaches the PC by Group Policy."
note "  leave.cmd takes a PC off again."
note "- Make the first admin: mlab first-admin <name.surname> \"<Full name>\""
