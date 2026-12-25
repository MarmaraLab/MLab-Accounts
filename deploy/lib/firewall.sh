# Step 3: the host firewall (ADR 0011). One nftables table of our own, `inet mlab`, loaded by our
# own unit, mlab-firewall.service. Not by nftables.service: Ubuntu's /etc/nftables.conf starts
# with "flush ruleset", which would also drop Docker's rules.

FIREWALL=/etc/mlab/firewall.nft

nft_set() {  # name, family (ipv4_addr|ipv6_addr), comma-separated networks of that family only
  local name=$1 type=$2 list=$3 elements
  elements=$(python3 -I - "$type" "$list" <<'PY'
import ipaddress, sys
v = 4 if sys.argv[1] == "ipv4_addr" else 6
nets = [ipaddress.ip_network(n.strip(), strict=False) for n in sys.argv[2].split(",") if n.strip()]
print(", ".join(str(n) for n in nets if n.version == v))
PY
)
  local body="type $type; flags interval;"
  [ -n "$elements" ] && body+=" elements = { $elements };"
  printf '  set %s { %s }\n' "$name" "$body"
}

render_firewall() {
  local lan_tcp="53, 88, 135, 389, 445, 464, 3268, 8443, 8444, 9091, $RPC_PORTS"
  local lan_udp="53, 88, 123, 389, 464"
  cat <<NFT
# Written by deploy/bootstrap.sh from deploy/.env: edit those, not this file (ADR 0011).
table inet mlab
delete table inet mlab
table inet mlab {
$(nft_set lan4 ipv4_addr "$MLAB_LAN_SUBNETS")
$(nft_set lan6 ipv6_addr "$MLAB_LAN_SUBNETS")
$(nft_set web4 ipv4_addr "${MLAB_WEB_SUBNETS:-}")
$(nft_set web6 ipv6_addr "${MLAB_WEB_SUBNETS:-}")
$(nft_set ssh4 ipv4_addr "$MLAB_ADMIN_SSH_FROM")
$(nft_set ssh6 ipv6_addr "$MLAB_ADMIN_SSH_FROM")

  chain input {
    type filter hook input priority filter; policy drop;
    iif lo accept
    ct state established,related accept
    ct state invalid drop
    ip protocol icmp icmp type { echo-request, destination-unreachable, time-exceeded, parameter-problem } accept
    ip6 nexthdr icmpv6 icmpv6 type { echo-request, destination-unreachable, packet-too-big, time-exceeded, parameter-problem, nd-router-advert, nd-neighbor-solicit, nd-neighbor-advert, mld-listener-query } accept
    udp sport 67 udp dport 68 accept comment "DHCP replies"

    ip saddr @ssh4 tcp dport 22 accept
    ip6 saddr @ssh6 tcp dport 22 accept

    # School PCs: the domain (DNS, Kerberos, time, RPC, LDAP, SMB, password changes, global
    # catalog), the PC server and the dashboard, and password sign-in.
    ip saddr @lan4 tcp dport { $lan_tcp } accept
    ip6 saddr @lan6 tcp dport { $lan_tcp } accept
    ip saddr @lan4 udp dport { $lan_udp } accept
    ip6 saddr @lan6 udp dport { $lan_udp } accept

    # Personal devices (ADR 0012): the dashboard and the sign-in page only.
    ip saddr @web4 tcp dport { 8443, 8444, 9091 } accept
    ip6 saddr @web6 tcp dport { 8443, 8444, 9091 } accept
  }
}
NFT
}

# The SSH sessions this runs over must stay allowed: the clients of all open SSH connections.
ssh_clients() {
  if [ -n "${SSH_CONNECTION:-}" ]; then echo "${SSH_CONNECTION%% *}"; fi
  ss -Htn state established '( sport = :22 )' 2>/dev/null | awk '{print $4}' | sed -E 's/^\[?([^]]*)\]?:[0-9]+$/\1/; s/^::ffff://'
}

# Linux gives outgoing connections ports from 32768-60999, which includes the DC's. One such
# connection (Docker's, a VPN's) on one of them, and Samba doesn't start: they're kept for the DC.
reserve_ports() {
  write_if_changed /etc/sysctl.d/60-mlab.conf 644 root:root <<EOF || true
# Written by deploy/bootstrap.sh: the domain controller's RPC ports, not for outgoing connections.
net.ipv4.ip_local_reserved_ports = $RPC_PORTS
EOF
  sysctl -q -p /etc/sysctl.d/60-mlab.conf
}

apply_firewall() {
  local client new old
  for client in $(ssh_clients | sort -u); do
    in_networks "$client" "$MLAB_ADMIN_SSH_FROM" \
      || die "an SSH session comes from $client, which MLAB_ADMIN_SSH_FROM doesn't allow: the firewall would lock it out"
  done
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    note "turning ufw off: this firewall replaces it"
    ufw --force disable >/dev/null
  fi
  mkdir -p /etc/mlab
  new=$(render_firewall)
  nft -c -f - <<< "$new" || die "the firewall rules didn't parse"
  if [ -f "$FIREWALL" ] && [ "$new" = "$(cat "$FIREWALL")" ] && nft list table inet mlab >/dev/null 2>&1; then
    note "unchanged"
  else
    old=$(nft list table inet mlab 2>/dev/null || true)
    nft -f - <<< "$new"
    if [ -t 0 ] && [ -n "$(ssh_clients)" ]; then
      # As netplan try does: an answer over this session shows it still works.
      local answer=""
      read -r -t 60 -p "    New firewall rules are on. Type yes within 60 s to keep them: " answer || true
      if [ "$answer" != yes ]; then
        nft delete table inet mlab
        [ -n "$old" ] && nft -f - <<< "$old"
        die "rolled the firewall back"
      fi
    fi
    printf '%s\n' "$new" > "$FIREWALL"
    note "applied"
  fi
  cat > /etc/systemd/system/mlab-firewall.service <<UNIT
[Unit]
Description=MLab host firewall (deploy/bootstrap.sh, ADR 0011)
DefaultDependencies=no
Before=network-pre.target docker.service
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $FIREWALL
ExecStop=/usr/sbin/nft delete table inet mlab

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now mlab-firewall.service >/dev/null 2>&1
}
