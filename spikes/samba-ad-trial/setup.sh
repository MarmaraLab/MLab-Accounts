#!/usr/bin/env bash
# Generates local-only trial secrets: .env and secrets/ (both gitignored). Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p secrets
rand() { openssl rand -hex "${1:-32}"; }

if [ ! -f .env ]; then
  cat > .env <<EOF
ADMIN_PASSWORD=Adm-$(rand 12)-9x
AUTHELIA_SVC_PASSWORD=Svc-$(rand 12)-9x
AUTHELIA_JWT_SECRET=$(rand)
AUTHELIA_SESSION_SECRET=$(rand)
AUTHELIA_STORAGE_KEY=$(rand)
AUTHELIA_OIDC_HMAC=$(rand)
EOF
  chmod 600 .env
fi

[ -f secrets/oidc-jwk.pem ] || openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
  -out secrets/oidc-jwk.pem 2>/dev/null
[ -f secrets/tls.crt ] || openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=auth.mlab.test" \
  -addext "subjectAltName=DNS:auth.mlab.test" -keyout secrets/tls.key -out secrets/tls.crt 2>/dev/null
# Trial CA + DC certificate for LDAPS. Samba's auto-generated cert has a negative serial number,
# which Go clients (Authelia) reject.
if [ ! -f secrets/dc1.crt ]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=MLab Trial CA" \
    -keyout secrets/ca.key -out secrets/ca.crt 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=dc1.ad.mlab.test" \
    -keyout secrets/dc1.key -out secrets/dc1.csr 2>/dev/null
  openssl x509 -req -in secrets/dc1.csr -CA secrets/ca.crt -CAkey secrets/ca.key -CAcreateserial \
    -days 30 -extfile <(printf "subjectAltName=DNS:dc1.ad.mlab.test,DNS:dc1\nextendedKeyUsage=serverAuth") \
    -out secrets/dc1.crt 2>/dev/null
  rm -f secrets/dc1.csr
fi
echo "secrets ready"
