# Connected apps (ADR 0028): other apps on this server, each on a loopback port of its own, that use our sign-in.
# MLAB_APPS="name|Title|port|open paths|icon" with ; between apps. The sign-in proxy answers at https://<name>.<realm>:8444,
# and with MLAB_PUBLIC_WEB at https://<name>.<domain>, and asks the PC server who's there before it passes anything on.

APPS_PORT=8444
RESERVED_NAMES=" pcs auth panel files dc1 www mail ns autodiscover "

app_entries() {  # one app a line: name|title|port|open paths|icon
  printf '%s\n' "${MLAB_APPS:-}" | tr ';' '\n' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e '/^$/d'
}
app_names() { app_entries | cut -d'|' -f1; }
app_url() { echo "https://$1.$(realm):$APPS_PORT"; }
public_app_url() { ! public_on || echo "https://$1.${MLAB_DOMAIN,,}"; }   # nothing when there's no outside

check_apps() {
  local name title port open icon path seen=" "
  while IFS='|' read -r name title port open icon; do
    [[ $name =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || die "MLAB_APPS: '$name' isn't a name (small letters, digits, -)"
    [[ $RESERVED_NAMES != *" $name "* && $seen != *" $name "* ]] || die "MLAB_APPS: the name '$name' is taken"
    seen+="$name "
    [[ -n $title && ${#title} -le 40 && $title != *[\'\"\\]* ]] || die "MLAB_APPS: $name needs a title of at most 40 characters, without quotes"
    if ! [[ $port =~ ^[0-9]{4,5}$ ]] || [ "$port" -lt 1024 ] || [ "$port" -gt 65535 ]; then
      die "MLAB_APPS: $name needs a port from 1024 to 65535"
    fi
    [[ $icon =~ ^[a-z0-9-]{0,40}$ ]] || die "MLAB_APPS: $name: '$icon' isn't an icon's name (apps/dashboard/src/features/start/icons.ts)"
    for path in $open; do
      [[ $path =~ ^/[A-Za-z0-9._/-]*/$ && $path != / && $path != /_mlab/* ]] || die "MLAB_APPS: $name: '$path' must be a path such as /api/hook/"
    done
  done < <(app_entries)
}

apps_for_pcs() {  # MLAB_PCS_CONNECTED: id|title|inside address|public address|icon
  local name title port open icon out=""
  while IFS='|' read -r name title port open icon; do
    out+="$name|$title|$(app_url "$name")|$(public_app_url "$name")|$icon;"
  done < <(app_entries)
  echo "$out"
}

apps_san() {  # the names on the apps' certificate
  local name out=""
  for name in $(app_names); do out+="${out:+,}DNS:$name.$(realm)"; done
  echo "$out"
}

apps_clients() {  # Authelia's clients, after the dashboard's
  local name title rest
  while IFS='|' read -r name title rest; do
    oidc_client "mlab-app-$name" "$title" "$(app_url "$name")/_mlab/callback" one_factor
    if public_on; then oidc_client "mlab-app-$name-public" "$title" "$(public_app_url "$name")/_mlab/callback" dashboard_public; fi
  done < <(app_entries)
}

apps_proxy() {  # what the sign-in proxy's nginx.conf includes
  local name title port open icon path names
  echo "# Connected apps (ADR 0028). Written by deploy/bootstrap.sh from MLAB_APPS."
  [ -n "$(app_entries)" ] || return 0
  echo "ssl_certificate /etc/mlab/certs/apps.crt;"
  echo "ssl_certificate_key /etc/mlab/certs/apps.key;"
  echo "server { listen $APPS_PORT ssl default_server; return 444; }"
  while IFS='|' read -r name title port open icon; do
    names="$name.$(realm)"
    if public_on; then names+=" $name.${MLAB_DOMAIN,,}"; fi
    sed -e '/^@OPEN@$/,$d' -e "s/@NAMES@/$names/" -e "s/@PORT@/$port/" "$DEPLOY/web/app.conf"
    for path in $open; do
      sed -e '1,/^@OPEN@$/d' -e "s|@PATH@|$path|" -e "s/@PORT@/$port/" "$DEPLOY/web/app.conf"
    done
    echo "}"
  done < <(app_entries)
}

public_apps() {  # their part of the public nginx site
  local name
  for name in $(app_names); do sed -e "s/@APP@/$name.${MLAB_DOMAIN,,}/g" "$DEPLOY/nginx/app.conf"; done
}
