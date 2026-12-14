#!/bin/sh
# Veyon Master on this desktop (X11, or XWayland under Wayland):   ./run.sh
# veyon-cli against the same keys and rooms:                         ./run.sh cli <arguments>
# Master's config (/etc/xdg/Veyon Solutions), keys (/etc/veyon) and per-user settings such as the
# ticked rooms (/root/.veyon) persist in Docker volumes.
set -eu
cd "$(dirname "$0")"
image=mlab-veyon-master:4.11.7
docker build -q -t "$image" . >/dev/null
if [ "${1:-}" = cli ]; then
  shift
  mkdir -p out # as you, before Docker would create it as root
  exec docker run --rm -v mlab-veyon-keys:/etc/veyon -v "mlab-veyon-conf:/etc/xdg/Veyon Solutions" \
    -v "$PWD/out:/out" "$image" veyon-cli "$@"
fi
docker rm -f mlab-veyon-master >/dev/null 2>&1 || true
exec docker run -d --name mlab-veyon-master --network host \
  -e DISPLAY="${DISPLAY:-:0}" -e XAUTHORITY=/xauth -e QT_QPA_PLATFORM=xcb \
  -v /tmp/.X11-unix:/tmp/.X11-unix:ro -v "${XAUTHORITY:?set XAUTHORITY}:/xauth:ro" \
  -v mlab-veyon-keys:/etc/veyon -v "mlab-veyon-conf:/etc/xdg/Veyon Solutions" -v mlab-veyon-user:/root/.veyon \
  "$image" veyon-master
