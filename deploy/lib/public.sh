# The dashboard from outside the school (ADR 0022), when MLAB_PUBLIC_WEB=true. A tunnel on this host
# (cloudflared) hands every request to nginx on the loopback; the site written here passes on three
# names, panel.<domain>, auth.<domain> and files.<domain> (ADR 0025). Neither the tunnel nor nginx is ours: the file is only written, and
# whoever runs nginx links it in.

public_on() { [ "${MLAB_PUBLIC_WEB:-false}" = true ]; }
public_dashboard_url() { echo "https://panel.${MLAB_DOMAIN,,}"; }
public_auth_url() { echo "https://auth.${MLAB_DOMAIN,,}"; }
public_files_url() { echo "https://files.${MLAB_DOMAIN,,}"; }

PUBLIC_SITE=$CONFIG/nginx-mlab.conf

write_public_site() {
  if ! public_on; then
    [ ! -f "$PUBLIC_SITE" ] || { rm -f "$PUBLIC_SITE"; note "MLAB_PUBLIC_WEB is off: take the MLab site out of nginx too"; }
    return 0
  fi
  if public_site | write_if_changed "$PUBLIC_SITE" 644 root:root; then
    note "nginx site written: copy $PUBLIC_SITE into /etc/nginx/sites-enabled/, then nginx -t and reload (deploy/README.md)"
  fi
}

public_site() {
  sed -e "s/@PANEL@/panel.${MLAB_DOMAIN,,}/g" -e "s/@AUTH@/auth.${MLAB_DOMAIN,,}/g" \
    -e "s/@FILES@/files.${MLAB_DOMAIN,,}/g" "$DEPLOY/nginx/mlab.conf"
  public_apps
}
