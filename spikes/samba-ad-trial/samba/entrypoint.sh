#!/bin/bash
# Provisions the trial domain on first start, then runs the DC in the foreground.
# Runs with host networking so LAN clients (a Windows PC) can join, like a natively installed DC.
set -euo pipefail
: "${REALM:?}" "${DOMAIN:?}" "${ADMIN_PASSWORD:?}" "${AUTHELIA_SVC_PASSWORD:?}" "${DC_IP:?}" "${DC_IFACE:?}"

if [ ! -f /var/lib/samba/private/sam.ldb ]; then
  echo "==> Provisioning ${REALM} on ${DC_IFACE} (${DC_IP})"
  rm -f /etc/samba/smb.conf
  samba-tool domain provision --server-role=dc --use-rfc2307 --dns-backend=SAMBA_INTERNAL \
    --realm="${REALM}" --domain="${DOMAIN}" --adminpass="${ADMIN_PASSWORD}" \
    --host-name=dc1 --host-ip="${DC_IP}" \
    --option="netbios name = DC1" \
    --option="interfaces = 127.0.0.1 ${DC_IP}" \
    --option="bind interfaces only = yes" \
    --option="dns forwarder = ${DNS_FORWARDER:-1.1.1.1}" \
    --option="tls enabled = yes" \
    --option="tls keyfile = /var/lib/samba/private/tls/dc1.key" \
    --option="tls certfile = /var/lib/samba/private/tls/dc1.crt" \
    --option="tls cafile = /var/lib/samba/private/tls/ca.crt"

  # Personal drives share. Per-student folders and ACLs are created by the registry.
  # "csc policy = disable" tells clients not to cache it: lab PCs are shared, and Windows keeps
  # Offline Files copies of redirected folders outside the profile, where the wipe doesn't reach.
  mkdir -p /srv/users
  cat >> /etc/samba/smb.conf <<'EOF'

[users]
	path = /srv/users
	read only = no
	csc policy = disable
EOF

  # Read-only bind account for Authelia.
  samba-tool user create authelia-svc "${AUTHELIA_SVC_PASSWORD}" --description="Authelia LDAP bind"
  samba-tool user setexpiry authelia-svc --noexpiry
fi

# Samba requires the TLS key to be root-owned and 0600, so copy it out of the read-only mount.
install -d -m 700 /var/lib/samba/private/tls
install -m 600 -o root -g root /secrets/dc1.key /var/lib/samba/private/tls/dc1.key
install -m 644 -o root -g root /secrets/dc1.crt /secrets/ca.crt /var/lib/samba/private/tls/

# Trial stand-in for the dedicated home-folder partition (ADR 0003): an XFS disk image with
# project quotas, loop-mounted at /srv/users. Production mounts a real partition here instead.
if [ -n "${HOMES_IMG_SIZE:-}" ] && ! mountpoint -q /srv/users; then
  img=/var/lib/mlab-homes/homes.img
  if [ ! -f "$img" ]; then
    echo "==> Creating ${HOMES_IMG_SIZE} XFS home-folder image"
    truncate -s "${HOMES_IMG_SIZE}" "$img"
    mkfs.xfs -q "$img"
  fi
  # The container's /dev is a snapshot from its start: create the loop node if the kernel just
  # made a new one (losetup then prints "/dev/loopN (lost)").
  dev=$(losetup -f); dev=${dev%% *}
  [ -b "$dev" ] || mknod "$dev" b 7 "${dev#/dev/loop}"
  mkdir -p /srv/users
  mount -o "loop=${dev},prjquota" "$img" /srv/users
  echo "==> /srv/users: $(df -h --output=fstype,size /srv/users | tail -1) on ${dev}"
fi

# Time for domain members. Windows trusts the DC's time only if Samba signs the replies, which it
# does through the ntp_signd socket for an NTP server that asks (chrony's ntpsigndsocket). chronyd
# serves the host's clock: -x leaves the clock alone, since the host keeps it in sync itself.
install -d -m 750 -o root -g _chrony /var/lib/samba/ntp_signd
cat > /etc/chrony/mlab-dc.conf <<'EOF'
local stratum 10
allow
ntpsigndsocket /var/lib/samba/ntp_signd
EOF
chronyd -x -f /etc/chrony/mlab-dc.conf

cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
# A DC resolves through its own DNS (it forwards everything else). samba-tool gpo needs this to
# find the DC.
printf 'search %s\nnameserver 127.0.0.1\n' "${REALM,,}" > /etc/resolv.conf
exec samba --foreground --no-process-group --debug-stdout
