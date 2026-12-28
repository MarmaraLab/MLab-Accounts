#!/bin/bash
# The domain controller (ADR 0011). Provisions the domain on the first start, when there's no
# Samba database (a restore brings one back, and then nothing is provisioned), then runs Samba in
# the foreground. Host networking: PCs reach it at MLAB_SERVER_IP like a natively installed DC.
set -euo pipefail
: "${MLAB_REALM:?}" "${MLAB_SERVER_IP:?}"
realm=${MLAB_REALM,,}
netbios=${MLAB_NETBIOS:-MLAB}
secrets=/var/lib/mlab/secrets
tls=/var/lib/samba/private/tls

if [ ! -f /var/lib/samba/private/sam.ldb ]; then
  echo "==> Provisioning ${realm^^} on ${MLAB_SERVER_IP}"
  rm -f /etc/samba/smb.conf
  # IPv4 only: IPv6 broke the domain join in the trial. RPC's dynamic ports are pinned for the
  # firewall, and NetBIOS is off (ports 137-139 stay closed; Windows 11 doesn't need them).
  samba-tool domain provision --server-role=dc --use-rfc2307 --dns-backend=SAMBA_INTERNAL \
    --realm="${realm^^}" --domain="$netbios" --adminpass="$(cat "$secrets/admin.pw")" \
    --host-name=dc1 --host-ip="$MLAB_SERVER_IP" \
    --option="netbios name = DC1" \
    --option="interfaces = 127.0.0.1 $MLAB_SERVER_IP" \
    --option="bind interfaces only = yes" \
    --option="dns forwarder = ${MLAB_DNS_FORWARDER:-1.1.1.1}" \
    --option="disable netbios = yes" \
    --option="smb ports = 445" \
    --option="rpc server dynamic port range = 49152-49251" \
    --option="tls enabled = yes" \
    --option="tls keyfile = $tls/dc1.key" \
    --option="tls certfile = $tls/dc1.crt" \
    --option="tls cafile = $tls/ca.crt"

  # Home folders (H:). The registry makes each folder and its ACL. "csc policy = disable" keeps
  # PCs from caching it: Windows keeps Offline Files outside the profile, where the wipe doesn't
  # reach (spikes/samba-ad-trial, 2026-12-13).
  cat >> /etc/samba/smb.conf <<'EOF'

[users]
	path = /srv/users
	read only = no
	csc policy = disable
EOF
fi

# Settings from .env that may change after provisioning: a restore onto a machine with another
# address, a different forwarder. (domain.py moves the DNS records.)
sed -i -E -e "s|^(\s*dns forwarder\s*=).*|\1 ${MLAB_DNS_FORWARDER:-1.1.1.1}|" \
  -e "s|^(\s*interfaces\s*=).*|\1 127.0.0.1 $MLAB_SERVER_IP|" /etc/samba/smb.conf

# Samba wants its TLS key root-owned and 0600: copied from the secrets at every start, so a renewed
# certificate is picked up by a restart.
install -d -m 700 "$tls"
install -m 600 -o root -g root "$secrets/dc1.key" "$tls/dc1.key"
install -m 644 -o root -g root "$secrets/dc1.crt" "$secrets/ca.crt" "$tls/"

# Signed time for domain members: Windows trusts the DC's time only if Samba signs the replies,
# through the ntp_signd socket. chronyd serves the host's clock and leaves it alone (-x).
install -d -m 750 -o root -g _chrony /var/lib/samba/ntp_signd
cat > /etc/chrony/mlab-dc.conf <<'EOF'
local stratum 10
allow
ntpsigndsocket /var/lib/samba/ntp_signd
EOF
# A restarted container keeps its files: an old pid file could name an unrelated live process now.
rm -f /run/chrony/chronyd.pid
chronyd -x -f /etc/chrony/mlab-dc.conf

# After a restore (bootstrap.sh restore unpacks the backup in place): the backup's markers go.
/usr/local/sbin/mlab-domain unmark

cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
# The DC resolves through its own DNS, which forwards the rest; samba-tool gpo needs that.
printf 'search %s\nnameserver 127.0.0.1\n' "$realm" > /etc/resolv.conf
# PCs added with the join account are taken out of its hands once they've joined (ADR 0033).
(while sleep 300; do /usr/local/sbin/mlab-domain seal || true; done) &
exec samba --foreground --no-process-group --debug-stdout
