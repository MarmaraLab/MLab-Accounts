# The dashboard from outside the school (ADR 0022), when MLAB_PUBLIC_WEB=true. A tunnel on this host
# (cloudflared) hands every request to nginx on the loopback; the site written here passes on three
# names, panel.<domain>, auth.<domain> and files.<domain> (ADR 0025). Neither the tunnel nor nginx is ours: the file is only written, and
# whoever runs nginx links it in.

public_on() { [ "${MLAB_PUBLIC_WEB:-false}" = true ]; }
public_dashboard_url() { echo "https://panel.${MLAB_DOMAIN,,}"; }
public_auth_url() { echo "https://auth.${MLAB_DOMAIN,,}"; }
public_files_url() { echo "https://files.${MLAB_DOMAIN,,}"; }
# The start page (ADR 0037), at the domain itself, when MLAB_HOME=true.
home_on() { [ "${MLAB_HOME:-false}" = true ]; }
public_home_url() { echo "https://${MLAB_DOMAIN,,}"; }

PUBLIC_SITE=$CONFIG/nginx-mlab.conf
HOME_SITE=$CONFIG/nginx-mlab-home.conf

write_public_site() {
  if ! public_on; then
    [ ! -f "$PUBLIC_SITE" ] || { rm -f "$PUBLIC_SITE"; note "MLAB_PUBLIC_WEB is off: take the MLab site out of nginx too"; }
    return 0
  fi
  if public_site | write_if_changed "$PUBLIC_SITE" 644 root:root; then
    note "nginx site written: copy $PUBLIC_SITE into /etc/nginx/sites-enabled/, then nginx -t and reload (deploy/README.md)"
  fi
}

write_home_site() {
  if ! home_on; then
    [ ! -f "$HOME_SITE" ] || { rm -f "$HOME_SITE"; note "MLAB_HOME is off: take the start page's site (mlab-home) out of nginx too"; }
    return 0
  fi
  if sed -e "s/@HOME@/${MLAB_DOMAIN,,}/g" "$DEPLOY/nginx/home.conf" | write_if_changed "$HOME_SITE" 644 root:root; then
    note "the start page's nginx site written: $HOME_SITE. If another site answers for ${MLAB_DOMAIN,,}, whoever runs it gives the name up first (deploy/README.md)"
  fi
}

public_site() {
  sed -e "s/@PANEL@/panel.${MLAB_DOMAIN,,}/g" -e "s/@AUTH@/auth.${MLAB_DOMAIN,,}/g" \
    -e "s/@FILES@/files.${MLAB_DOMAIN,,}/g" "$DEPLOY/nginx/mlab.conf"
  public_apps
}
