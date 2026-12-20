# Step 9: nightly backup, weekly image refresh, daily certificate check.

timer() {  # name, description, schedule, bootstrap command
  cat > "/etc/systemd/system/mlab-$1.service" <<UNIT
[Unit]
Description=MLab: $2 (deploy/bootstrap.sh $4)
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=$DEPLOY/bootstrap.sh $4
UNIT
  cat > "/etc/systemd/system/mlab-$1.timer" <<UNIT
[Unit]
Description=MLab: $2

[Timer]
OnCalendar=$3
RandomizedDelaySec=15m
Persistent=true

[Install]
WantedBy=timers.target
UNIT
}

install_timers() {
  timer refresh "rebuild the images with fresh base images" "Sun *-*-* 04:00" refresh
  timer renew "renew certificates with fewer than 60 days left" "*-*-* 03:30" renew
  timer backup "nightly backup" "*-*-* 02:30" backup
  systemctl daemon-reload
  systemctl enable --now mlab-refresh.timer mlab-renew.timer >/dev/null 2>&1
  if [ -n "${MLAB_BACKUP_REPO:-}" ]; then
    systemctl enable --now mlab-backup.timer >/dev/null 2>&1
  else
    systemctl disable --now mlab-backup.timer >/dev/null 2>&1 || true
  fi
  # `mlab` runs the stack's commands for admins (mlab ps, mlab registry list, ...).
  ln -sf "$DEPLOY/mlab" /usr/local/sbin/mlab
}
