# Shared by bootstrap.sh's steps (ADR 0011). Sourced, not run.

STATE=/var/lib/mlab                # all state, in the backup
HOMES=/srv/mlab/homes              # home folders, on their own XFS filesystem
SECRETS=$STATE/secrets
CONFIG=$STATE/config
RPC_PORTS=49152-49251              # the DC's dynamic RPC ports (also in images/dc/entrypoint.sh)
PCS_UID=10001                      # the PC server's user in its image
AUTHELIA_UID=10002
SIGNIN_UID=10003                   # the sign-in proxy's user
AUTHELIA_IMAGE=authelia/authelia:4.39.28

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[33m    ! %s\033[0m\n' "$*" >&2; }
die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }

# BuildKit's default attestations carry build timestamps: every build would get a new image ID,
# and Compose would recreate every container (the DC too) on every run.
export BUILDX_NO_DEFAULT_ATTESTATIONS=1

compose() {
  docker compose --project-directory "$DEPLOY" -f "$DEPLOY/compose.yml" --env-file "$CONFIG/compose.env" \
    $([ "${MLAB_SCREENS:-false}" = true ] && echo --profile screens) "$@"
}

# deploy/.env, read as KEY=value lines (not sourced: it's data). Only MLAB_* names are taken.
load_env() {
  local file=$1 line key value
  [ -f "$file" ] || die "$file is missing: copy deploy/.env.example to deploy/.env and fill it in"
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
    [[ $line =~ ^[[:space:]]*(MLAB_[A-Z0-9_]+)=(.*)$ ]] || die "$file: can't read this line: ${line%%=*}=..."
    key=${BASH_REMATCH[1]} value=${BASH_REMATCH[2]}
    if [[ $value =~ ^\"(.*)\"[[:space:]]*$ || $value =~ ^\'(.*)\'[[:space:]]*$ ]]; then
      value=${BASH_REMATCH[1]}
    else
      value=${value%%[[:space:]]#*}               # a comment after an unquoted value
      value=${value%"${value##*[![:space:]]}"}
    fi
    export "$key=$value"
  done < "$file"
}

# A value for a Compose env file. Single quotes keep Compose from expanding $ (password digests).
envline() {
  local key=$1 value=$2
  [[ $value == *"'"* ]] && die "$key can't contain a single quote"
  printf "%s='%s'\n" "$key" "$value"
}

# Writes a file only if its content changed; returns 0 if it did.
write_if_changed() {
  local target=$1 mode=$2 owner=$3 tmp
  tmp=$(mktemp)
  cat > "$tmp"
  if [ -f "$target" ] && cmp -s "$tmp" "$target"; then
    rm -f "$tmp"
    return 1
  fi
  install -m "$mode" -o "${owner%%:*}" -g "${owner##*:}" "$tmp" "$target"
  rm -f "$tmp"
  return 0
}

# Whether an address is in any of the comma-separated networks.
in_networks() {
  python3 -I - "$1" "$2" <<'PY'
import ipaddress, sys
addr = ipaddress.ip_address(sys.argv[1])
nets = [ipaddress.ip_network(n.strip(), strict=False) for n in sys.argv[2].split(",") if n.strip()]
sys.exit(0 if any(addr in n for n in nets if n.version == addr.version) else 1)
PY
}

valid_networks() {
  python3 -I - "$1" <<'PY'
import ipaddress, sys
try:
    [ipaddress.ip_network(n.strip(), strict=False) for n in sys.argv[1].split(",") if n.strip()]
except ValueError as e:
    sys.exit(str(e))
PY
}

realm() { echo "ad.${MLAB_DOMAIN,,}"; }
