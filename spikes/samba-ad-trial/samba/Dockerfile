# Samba AD domain controller for the local trial, built from Ubuntu LTS packages only.
FROM ubuntu:26.04
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      samba samba-ad-dc samba-ad-provision winbind krb5-user smbclient ldb-tools acl attr xfsprogs \
      chrony \
 && rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 53 88 123/udp 135 139 389 445 464 636 3268 3269
ENTRYPOINT ["/entrypoint.sh"]
