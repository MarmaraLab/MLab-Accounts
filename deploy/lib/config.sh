# Step 7: each service's settings, written into $CONFIG from deploy/.env and the secrets.
# Derived values (realm, LDAP, CA, keytab, tokens, the files of step 5b) are filled in; MLAB_PCS_*
# settings in .env (Wi-Fi, wallpaper, language, ...) pass through to the PC server and win over the
# defaults here.

# Where the PC server and Authelia are reached: the AD names, with the internal CA.
# (Public names on the LAN with Let's Encrypt, ADR 0012, aren't built yet; the ones for outside the
# school are in lib/public.sh.)
dashboard_url() { echo "https://pcs.$(realm):8443"; }
auth_url() { echo "https://auth.$(realm):9091"; }

# Prints the services to restart: those whose mounted settings files changed. (A changed env file
# needs nothing more: Compose recreates the container when its environment differs.)
write_config() {
  local r base restart=()
  r=$(realm)
  base="DC=${r//./,DC=}"
  install -d -m 750 "$CONFIG"
  install -d -m 755 "$STATE/samba" "$STATE/samba/etc" "$STATE/samba/lib"
  install -d -m 700 "$STATE/registry"
  install -d -m 750 -o "$PCS_UID" -g "$PCS_UID" "$STATE/pcs" "$STATE/pcs/apps" "$CONFIG/pcs"
  # Files given to the PC server (MLAB_PCS_*: wallpaper, installers, Veyon key): its own user reads
  # them, nobody else.
  install -d -m 750 -o "$PCS_UID" -g "$PCS_UID" "$STATE/pcs/files"
  chown -R "$PCS_UID:$PCS_UID" "$STATE/pcs/files"
  chmod -R go-rwx "$STATE/pcs/files"
  install -d -m 750 -o "$AUTHELIA_UID" -g "$AUTHELIA_UID" "$STATE/authelia" "$CONFIG/authelia" "$CONFIG/authelia/certs"
  # Authelia's one-time codes, which the PC server reads when someone adds a second factor (ADR 0026).
  install -d -m 750 -o "$AUTHELIA_UID" -g "$PCS_UID" "$STATE/authelia/notices"
  touch "$STATE/authelia/notices/notification.txt"
  chown "$AUTHELIA_UID:$PCS_UID" "$STATE/authelia/notices/notification.txt"
  chmod 640 "$STATE/authelia/notices/notification.txt"
  rm -f "$STATE/authelia/notification.txt"   # where it was before
  install -d -m 755 "$STATE/veyon-webapi"

  write_if_changed "$CONFIG/compose.env" 600 root:root <<EOF || true
MLAB_STATE=$STATE
MLAB_HOMES=$HOMES
MLAB_REALM=$r
MLAB_DOMAIN=${MLAB_DOMAIN,,}
EOF

  write_if_changed "$CONFIG/dc.env" 600 root:root <<EOF || true
$(envline MLAB_REALM "$r")
$(envline MLAB_DOMAIN "${MLAB_DOMAIN,,}")
$(envline MLAB_SERVER_IP "$MLAB_SERVER_IP")
$(envline MLAB_DNS_FORWARDER "${MLAB_DNS_FORWARDER:-1.1.1.1}")
$(envline MLAB_APP_NAMES "$(app_names | paste -sd " ")")
EOF

  local quota_default=${MLAB_QUOTA_DEFAULT:-1g} quota_staff=${MLAB_QUOTA_STAFF:-5g}
  [ "$MLAB_HOMES_DEVICE" = none ] && quota_default=none quota_staff=none
  write_if_changed "$CONFIG/registry.env" 600 root:root <<EOF || true
$(envline MLAB_REALM "$r")
$(envline MLAB_LDAP_URL "ldaps://dc1.$r")
$(envline MLAB_LDAP_CA_FILE "$SECRETS/ca.crt")
$(envline MLAB_BIND_USER "mlab-registry-svc@$r")
$(envline MLAB_BIND_PASSWORD "$(cat "$SECRETS/registry-svc.pw")")
$(envline MLAB_BASE_OU "OU=MLab")
$(envline MLAB_HOME_SHARE "\\\\dc1.$r\\users")
$(envline MLAB_HOME_DRIVE "${MLAB_HOME_DRIVE:-H:}")
$(envline MLAB_HOMES_PATH /srv/users)
$(envline MLAB_HOMES_EXEC "")
$(envline MLAB_QUOTA_DEFAULT "$quota_default")
$(envline MLAB_QUOTA_STAFF "$quota_staff")
$(envline MLAB_REGISTRY_LISTEN 127.0.0.1:8450)
$(envline MLAB_REGISTRY_TOKEN "$(cat "$SECRETS/registry.token")")
$(envline MLAB_DIRECTORY_TOKEN "$([ -z "$(app_entries)" ] || cat "$SECRETS/directory.token")")
$(envline MLAB_DB "$STATE/registry/registry.sqlite3")
$(envline MLAB_SLIPS_DIR "$STATE/registry/slips")
$(envline MLAB_SCHOOL_NAME "${MLAB_SCHOOL_NAME:-}")
$(envline MLAB_WEB_URL "${MLAB_WEB_URL:-}")
EOF

  # The PC server runs as its own user: its files are copies it may read.
  local f
  for f in pcs.crt pcs.key ca.crt; do
    install -m 400 -o "$PCS_UID" -g "$PCS_UID" "$SECRETS/$f" "$CONFIG/pcs/$f"
  done
  write_if_changed "$CONFIG/pcs/krb5.conf" 444 root:root <<EOF && restart+=(pcs)
[libdefaults]
  default_realm = ${r^^}
  dns_lookup_kdc = false
  dns_canonicalize_hostname = false
  rdns = false
[realms]
  ${r^^} = {
    kdc = 127.0.0.1
    kpasswd_server = 127.0.0.1
  }
[domain_realm]
  .$r = ${r^^}
EOF
  declare -A pcs=(
    [MLAB_PCS_DB]="$STATE/pcs/pcs.sqlite3"
    [MLAB_PCS_APPS_DIR]="$STATE/pcs/apps"
    [MLAB_PCS_FILES_DIR]="$STATE/pcs/shared"   # not in the backup (lib/backup.sh)
    [MLAB_PCS_LISTEN]=0.0.0.0:8443
    [MLAB_PCS_TLS_CERT]="$CONFIG/pcs/pcs.crt"
    [MLAB_PCS_TLS_KEY]="$CONFIG/pcs/pcs.key"
    [MLAB_PCS_KEYTAB]="$CONFIG/pcs/pcs.keytab"
    [MLAB_PCS_REALM]="${r^^}"
    [MLAB_PCS_WIPE_KEEP]='MLAB\Administrator'
    [MLAB_PCS_ADMINS]="MLab PC Admins"
    [MLAB_PCS_TEACHERS]="MLab Teachers"
    [MLAB_PCS_ACCOUNT_ADMINS]="MLab Account Admins"
    [MLAB_PCS_LDAP_URL]="ldaps://dc1.$r"
    [MLAB_PCS_LDAP_CA_FILE]="$CONFIG/pcs/ca.crt"
    [MLAB_PCS_SERVICE_ACCOUNT]=mlab-pcs-svc
    [MLAB_PCS_DASHBOARD]=/opt/mlab-pcs/dashboard
    [MLAB_PCS_UPDATES]=true
    [MLAB_PCS_REGISTRY_URL]=http://127.0.0.1:8450
    [MLAB_PCS_REGISTRY_TOKEN]="$(cat "$SECRETS/registry.token")"
    [MLAB_PCS_OIDC_ISSUER]="$(auth_url)"
    [MLAB_PCS_DASHBOARD_URL]="$(dashboard_url)"
    [MLAB_PCS_OIDC_CLIENT_ID]=mlab-dashboard
    [MLAB_PCS_OIDC_CLIENT_SECRET]="$(cat "$SECRETS/dashboard-oidc.secret")"
    [MLAB_PCS_OIDC_CA_FILE]="$CONFIG/pcs/ca.crt"
    [MLAB_PCS_OIDC_NOTICE_FILE]=/var/lib/mlab/authelia-notices/notification.txt
  )
  if public_on; then
    pcs[MLAB_PCS_PUBLIC_URL]=$(public_dashboard_url)
    pcs[MLAB_PCS_PUBLIC_OIDC_ISSUER]=$(public_auth_url)
    pcs[MLAB_PCS_FILES_URL]=$(public_files_url)
  fi
  if home_on; then pcs[MLAB_PCS_HOME_URL]=$(public_home_url); fi
  [ -n "$(app_entries)" ] && pcs[MLAB_PCS_CONNECTED]=$(apps_for_pcs)
  [ "${MLAB_SCREENS:-false}" = true ] && pcs[MLAB_PCS_VEYON_WEBAPI]=http://127.0.0.1:11080
  # What step 5b put in place (lib/pcfiles.sh).
  local teacher agent
  teacher=$(teacher_app) agent=$(agent_app)
  [ -n "$teacher" ] && pcs[MLAB_PCS_TEACHER_APP]=$teacher
  [ -n "$agent" ] && pcs[MLAB_PCS_AGENT]=$agent
  if [ "${MLAB_VEYON:-false}" = true ]; then
    pcs[MLAB_PCS_VEYON_CONFIG]=$VEYON_FILES/veyon.json
    pcs[MLAB_PCS_VEYON_MASTER_CONFIG]=$VEYON_FILES/veyon-master.json
    pcs[MLAB_PCS_VEYON_KEY_GROUP]="MLab Teachers"
    pcs[MLAB_PCS_VEYON_INSTALLER]=$VEYON_FILES/$VEYON_INSTALLER
  fi
  if [ "${MLAB_REMOTE:-false}" = true ]; then
    pcs[MLAB_PCS_REMOTE]=true
    pcs[MLAB_PCS_OPENSSH]=$OPENSSH
  fi
  local name
  for name in $(compgen -e | grep '^MLAB_PCS_' || true); do pcs[$name]=${!name}; done
  for name in $(printf '%s\n' "${!pcs[@]}" | sort); do envline "$name" "${pcs[$name]}"; done \
    | write_if_changed "$CONFIG/pcs.env" 600 root:root || true

  # The sign-in address: our page in front of Authelia (ADR 0024).
  install -d -m 755 "$CONFIG/signin"
  install -d -m 750 -o "$SIGNIN_UID" -g "$SIGNIN_UID" "$CONFIG/signin/certs"
  for f in auth.crt auth.key apps.crt apps.key; do
    [ ! -f "$SECRETS/$f" ] || install -m 400 -o "$SIGNIN_UID" -g "$SIGNIN_UID" "$SECRETS/$f" "$CONFIG/signin/certs/$f"
  done
  apps_proxy | write_if_changed "$CONFIG/signin/apps.conf" 444 root:root && restart+=(signin)
  write_if_changed "$CONFIG/signin/nginx.conf" 444 root:root < "$DEPLOY/web/nginx.conf" && restart+=(signin)

  install -m 400 -o "$AUTHELIA_UID" -g "$AUTHELIA_UID" "$SECRETS/oidc-jwk.pem" "$CONFIG/authelia/oidc-jwk.pem"
  rm -f "$CONFIG/authelia/auth.crt" "$CONFIG/authelia/auth.key"   # Authelia's own until ADR 0024
  install -m 444 "$SECRETS/ca.crt" "$CONFIG/authelia/certs/ca.crt"
  # The sign-in page's own text (deploy/authelia/locales: only the keys listed replace Authelia's)
  # and logo: MLab's, or the school's if MLAB_LOGO is set.
  rm -rf "$CONFIG/authelia/assets"
  cp -r "$DEPLOY/authelia" "$CONFIG/authelia/assets"
  [ -n "${MLAB_LOGO:-}" ] && cp "$MLAB_LOGO" "$CONFIG/authelia/assets/logo.png"
  chmod -R a+rX,go-w "$CONFIG/authelia/assets"
  install -m 444 "$CONFIG/authelia/assets/logo.png" "$CONFIG/signin/logo.png"
  (cd "$CONFIG/authelia/assets" && find . -type f -exec sha256sum {} + | sort -k2) \
    | write_if_changed "$CONFIG/authelia/assets.sha256" 444 root:root || true
  authelia_config "$r" "$base" | write_if_changed "$CONFIG/authelia/configuration.yml" 444 root:root || true
  # The sum makes Compose recreate Authelia when its settings change, before it starts the proxy that takes
  # over its port (a restart comes only after everything is up).
  write_if_changed "$CONFIG/authelia.env" 600 root:root <<EOF || true
$(envline AUTHELIA_IDENTITY_VALIDATION_RESET_PASSWORD_JWT_SECRET "$(cat "$SECRETS/authelia-jwt")")
$(envline AUTHELIA_SESSION_SECRET "$(cat "$SECRETS/authelia-session")")
$(envline AUTHELIA_STORAGE_ENCRYPTION_KEY "$(cat "$SECRETS/authelia-storage")")
$(envline AUTHELIA_AUTHENTICATION_BACKEND_LDAP_PASSWORD "$(cat "$SECRETS/authelia-svc.pw")")
$(envline AUTHELIA_IDENTITY_PROVIDERS_OIDC_HMAC_SECRET "$(cat "$SECRETS/authelia-oidc-hmac")")
$(envline DASHBOARD_OIDC_SECRET_DIGEST "$(cat "$SECRETS/dashboard-oidc.digest")")
$(envline MLAB_SETTINGS_SUM "$(cat "$CONFIG/authelia/configuration.yml" "$CONFIG/authelia/assets.sha256" | sha256sum | cut -c1-64)")
EOF
  write_public_site >&2
  write_home_site >&2
  [ ${#restart[@]} -eq 0 ] || printf '%s\n' "${restart[@]}" | sort -u
}

authelia_config() {
  local r=$1 base=$2
  cat <<EOF
# Written by deploy/bootstrap.sh (ADR 0012): password sign-in for the dashboard. Secrets come from
# authelia.env and the files beside this one.
server:
  # Behind the sign-in proxy (ADR 0024), which also does TLS.
  address: 'tcp://127.0.0.1:9092/'
  asset_path: '/config/assets/'
  # The one-time codes for changing a second factor. The PC server asks for everyone's (ADR 0026), and these count per
  # address: the defaults, 15 an hour, would be for the whole school. It limits wrong tries per account itself.
  endpoints:
    rate_limits:
      session_elevation_start:
        buckets: [{period: '1 minute', requests: 30}, {period: '1 hour', requests: 300}]
      session_elevation_finish:
        buckets: [{period: '1 minute', requests: 30}, {period: '1 hour', requests: 300}]

certificates_directory: '/config/certs'

# Light or dark, as the device is set.
theme: 'auto'

log:
  level: 'info'

authentication_backend:
  password_reset:
    disable: true
  ldap:
    implementation: 'activedirectory'
    address: 'ldaps://dc1.$r:636'
    tls:
      server_name: 'dc1.$r'
    base_dn: '$base'
    user: 'CN=authelia-svc,CN=Users,$base'
    # Nested groups count (a teacher through a subject group): AD's in-chain matching rule.
    groups_filter: '(&(member:1.2.840.113556.1.4.1941:={dn})(objectClass=group))'

session:
  # No "remember me": the session ends with the browser, as it should on a borrowed laptop.
  remember_me: -1
  cookies:
    - domain: '$r'
      authelia_url: '$(auth_url)'$(public_on && public_cookies)

totp:
  issuer: 'MLab'

webauthn:
  # Passkeys instead of the password (ADR 0039). To Authelia one is a single factor; the PC server counts one that asked for a
  # finger, face or PIN as both, and only those made in its dashboard.
  enable_passkey_login: true
  display_name: 'MLab'
  attestation_conveyance_preference: 'none'
  timeout: '2 minutes'
  selection_criteria:
    discoverability: 'required'
    user_verification: 'required'

regulation:
  max_retries: 5
  find_time: '2m'
  ban_time: '10m'

storage:
  local:
    path: '/data/db.sqlite3'

notifier:
  filesystem:
    filename: '/data/notices/notification.txt'

access_control:
  default_policy: 'one_factor'

identity_providers:
  oidc:
    jwks:
      - key: {{ secret "/config/oidc-jwk.pem" | mindent 10 "|" | msquote }}$(public_on && public_policy)
    clients:
      - client_id: 'mlab-dashboard'
        client_name: 'MLab'
        client_secret: '{{ env "DASHBOARD_OIDC_SECRET_DIGEST" }}'
        redirect_uris: ['$(dashboard_url)/api/manage/oidc/callback']
        scopes: ['openid', 'profile', 'groups']
        # A second factor is one's own choice (ADR 0026): the PC server asks for it from whoever turned it on.
        authorization_policy: 'one_factor'
        consent_mode: 'implicit'
        require_pkce: true
        pkce_challenge_method: 'S256'
        token_endpoint_auth_method: 'client_secret_basic'
        response_types: ['code']
        grant_types: ['authorization_code']$(public_on && public_client)$(home_on && home_client)$(apps_clients)
EOF
}

# What Authelia needs for sign-in from outside the school (ADR 0022). Each printed after a newline, so
# that without MLAB_PUBLIC_WEB the file above stays as it was.
public_cookies() {
  cat <<EOF

    # From outside. The cookie stays on Authelia's own name: a wider one would go to every other site
    # under the domain. The second entry only lets the sign-out page return to the dashboard.
    - domain: 'auth.${MLAB_DOMAIN,,}'
      authelia_url: '$(public_auth_url)'
    - domain: 'panel.${MLAB_DOMAIN,,}'
      authelia_url: '$(public_dashboard_url)'
EOF
}

public_policy() {
  cat <<EOF

    authorization_policies:
      dashboard_public:
        default_policy: 'deny'
        rules:
          - policy: 'one_factor'
            subject:
              - ['group:MLab PC Admins']
              - ['group:MLab Teachers']
              - ['group:MLab Account Admins']
EOF
}

public_client() { oidc_client mlab-dashboard-public MLab "$(public_dashboard_url)/api/manage/oidc/callback" dashboard_public; }

# The start page (ADR 0037). Only its address to return to is new: the domain itself gets no cookie of Authelia's.
home_client() {
  local policy=dashboard_public
  if students_outside; then policy=one_factor; fi   # the PC server decides (ADR 0038)
  oidc_client mlab-dashboard-home MLab "$(public_home_url)/api/manage/oidc/callback" "$policy"
}

oidc_client() {  # id, name, where it returns to, policy
  cat <<EOF

      - client_id: '$1'
        client_name: '$2'
        client_secret: '{{ env "DASHBOARD_OIDC_SECRET_DIGEST" }}'
        redirect_uris: ['$3']
        scopes: ['openid', 'profile', 'groups']
        authorization_policy: '$4'
        consent_mode: 'implicit'
        require_pkce: true
        pkce_challenge_method: 'S256'
        token_endpoint_auth_method: 'client_secret_basic'
        response_types: ['code']
        grant_types: ['authorization_code']
EOF
}
