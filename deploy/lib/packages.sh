# Step 2: host packages, from the distribution only (it adds no apt repositories).

install_packages() {
  [ "$NO_PACKAGES" = 1 ] && { note "skipped (--no-packages)"; return; }
  local want=(nftables xfsprogs restic python3 openssl)
  # Docker's own packages (docker-ce), if they're already there, clash with the distribution's: keep them.
  if dpkg-query -W -f='${Status}' docker-ce 2>/dev/null | grep -q "ok installed"; then
    note "using the docker-ce that's installed"
    want+=(docker-compose-plugin docker-buildx-plugin)
  else
    want+=(docker.io docker-compose-v2 docker-buildx)
  fi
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
