#!/bin/sh
# Veyon's WebAPI for the dashboard's screens (spike):   ./webapi.sh
# It runs headless from the same image as Master, with its own config volume, and listens on this
# machine only (127.0.0.1:11080): the PC server sends the Veyon private key in every sign-in, over
# plain HTTP. It signs in to PCs with the key each request names; it holds no keys itself.
set -eu
cd "$(dirname "$0")"
image=mlab-veyon-master:4.11.7
docker build -q -t "$image" . >/dev/null
docker rm -f mlab-veyon-webapi >/dev/null 2>&1 || true
# MALLOC_ARENA_MAX: without it glibc keeps most of the memory of closed connections (about 17 MB
# each); with it, most goes back once nobody watches. The connection limit goes from 32 to 40: a
# watched room of 30, a live view and one room action's eight (ADR 0016).
exec docker run -d --name mlab-veyon-webapi -p 127.0.0.1:11080:11080 -e MALLOC_ARENA_MAX=2 \
  -v "mlab-veyon-webapi-conf:/etc/xdg/Veyon Solutions" "$image" \
  sh -c 'veyon-cli config set WebAPI/ConnectionLimit 40 && exec veyon-cli webapi runserver'
