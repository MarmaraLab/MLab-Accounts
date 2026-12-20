# Step 6: the domain. The DC container provisions it on its first start (no Samba database);
# mlab-domain (deploy/images/dc/domain.py) then makes sure OUs, groups, service accounts, SPNs, DNS
# records and GPOs are there, every run.

setup_domain() {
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
