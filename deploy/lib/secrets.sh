# Step 5: secrets, made once on the server and kept in $SECRETS (0700), which travels in the
# backup. Only deploy/.env (with the backup password) is kept away from the server.

new_password() { echo "Mlab-$(openssl rand -hex 12)-Zz9"; }  # meets AD's complexity rule

once() {  # file, command that prints its content
  local file=$SECRETS/$1
  shift
  [ -s "$file" ] && return 0
  (umask 077; "$@" > "$file.tmp") && mv "$file.tmp" "$file"
  note "made ${file#"$SECRETS/"}"
}

# A certificate from the internal CA; renewed by `bootstrap.sh renew` when fewer than 60 days are left.
leaf() {  # name, SAN list
  local name=$1 san=$2 cn=${2%%,*}
  cn=${cn#DNS:}
  if [ -s "$SECRETS/$name.crt" ] && openssl x509 -checkend $((60 * 86400)) -noout -in "$SECRETS/$name.crt" >/dev/null \
     && [ "$(openssl x509 -noout -ext subjectAltName -in "$SECRETS/$name.crt" | tail -n +2 | tr -d ' ')" = "$san" ]; then
    return 1
  fi
  (umask 077
   openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$cn" -keyout "$SECRETS/$name.key" -out "$SECRETS/$name.csr" 2>/dev/null
   openssl x509 -req -in "$SECRETS/$name.csr" -CA "$SECRETS/ca.crt" -CAkey "$SECRETS/ca.key" -CAcreateserial \
     -days 730 -out "$SECRETS/$name.crt" -extfile <(printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature,keyEncipherment\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always\n' "${san//,/, }") 2>/dev/null)
  rm -f "$SECRETS/$name.csr"
  note "certificate for ${san//DNS:/}" >&2
  return 0
}

make_ca() {
  [ -s "$SECRETS/ca.crt" ] && return
  (umask 077
   openssl req -x509 -newkey rsa:4096 -nodes -days 3650 -subj "/CN=MLab CA (${MLAB_DOMAIN,,})" \
     -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
     -addext "subjectKeyIdentifier=hash" \
     -keyout "$SECRETS/ca.key" -out "$SECRETS/ca.crt" 2>/dev/null)
  note "made the internal CA (10 years)"
}

# Certificates of the internal CA; prints the names of those renewed.
issue_certs() {
  local r; r=$(realm)
  leaf dc1 "DNS:dc1.$r,DNS:$r" && echo dc
  leaf pcs "DNS:pcs.$r" && echo pcs
  leaf auth "DNS:auth.$r" && echo signin
  [ -n "$(app_names)" ] && leaf apps "$(apps_san)" && echo signin
  return 0
}

make_secrets() {
  install -d -m 700 "$SECRETS"
  once admin.pw new_password
  once registry-svc.pw new_password
  once pcs-svc.pw new_password
  once authelia-svc.pw new_password
  # The join account's password is typed on every PC, so it's chosen in .env (ADR 0033).
  if [ -n "${MLAB_JOIN_PASSWORD:-}" ]; then
    (umask 077; printf '%s\n' "$MLAB_JOIN_PASSWORD" > "$SECRETS/join.pw")
  else
    rm -f "$SECRETS/join.pw"
  fi
  once registry.token openssl rand -hex 32
  once directory.token openssl rand -hex 32   # for connected apps: who there is, read only (ADR 0038)
  once authelia-jwt openssl rand -hex 32
  once authelia-session openssl rand -hex 32
  once authelia-storage openssl rand -hex 32
  once authelia-oidc-hmac openssl rand -hex 32
  once oidc-jwk.pem openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048
  once dashboard-oidc.secret openssl rand -hex 32
  if [ ! -s "$SECRETS/dashboard-oidc.digest" ]; then
    # Authelia's own tool hashes the client secret; the hash goes into its config.
    docker run --rm -i "$AUTHELIA_IMAGE" sh -c 'read -r s; authelia crypto hash generate pbkdf2 --variant sha512 --password "$s"' \
        < "$SECRETS/dashboard-oidc.secret" | sed -n 's/^Digest: //p' > "$SECRETS/dashboard-oidc.digest"
    [ -s "$SECRETS/dashboard-oidc.digest" ] || die "couldn't hash the dashboard's client secret"
    chmod 600 "$SECRETS/dashboard-oidc.digest"
  fi
  make_ca
  issue_certs > /dev/null
}
