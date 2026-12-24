# Step 2: host packages, from the distribution only (no extra apt repositories).

install_packages() {
  [ "$NO_PACKAGES" = 1 ] && { note "skipped (--no-packages)"; return; }
  local want=(docker.io docker-compose-v2 docker-buildx nftables xfsprogs restic python3 openssl)
  local missing=() p
  for p in "${want[@]}"; do dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "ok installed" || missing+=("$p"); done
  if [ ${#missing[@]} -gt 0 ]; then
    note "installing ${missing[*]}"
    DEBIAN_FRONTEND=noninteractive apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${missing[@]}" >/dev/null
  fi
  systemctl enable docker >/dev/null 2>&1   # started once its volumes are mounted (lib/storage.sh)
  docker compose version >/dev/null || die "docker compose doesn't work"
}
