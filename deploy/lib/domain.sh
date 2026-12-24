# Step 6: the domain. The DC container provisions it on its first start (no Samba database);
# mlab-domain (deploy/images/dc/domain.py) then makes sure OUs, groups, service accounts, SPNs, DNS
# records and GPOs are there, every run.

# A connection opened before the ports were reserved can still hold one (see reserve_ports).
wait_for_rpc_ports() {
  [ -z "$(compose ps -q --status running dc 2>/dev/null)" ] || return 0
  local held tries
  for tries in $(seq 30); do
    held=$(ss -Htanp "sport >= :${RPC_PORTS%-*} and sport <= :${RPC_PORTS#*-}")
    [ -n "$held" ] || return 0
    [ "$tries" -gt 1 ] || note "waiting for a connection on one of the DC's ports to end"
    sleep 3
  done
  printf '%s\n' "$held" >&2
  die "that connection holds a port the DC needs: end it, or restart the server, and run this again"
}

setup_domain() {
  wait_for_rpc_ports
  note "building and starting the DC"
  compose up -d --build --wait dc
  compose exec -T dc mlab-domain ensure
  local tmp; tmp=$(mktemp)
  compose exec -T dc mlab-domain keytab > "$tmp"
  [ -s "$tmp" ] || die "the PC server's keytab came back empty"
  if ! cmp -s "$tmp" "$CONFIG/pcs/pcs.keytab" 2>/dev/null; then
    install -m 400 -o "$PCS_UID" -g "$PCS_UID" "$tmp" "$CONFIG/pcs/pcs.keytab"
    note "exported the PC server's keytab"
    KEYTAB_CHANGED=1
  fi
  rm -f "$tmp"
}
