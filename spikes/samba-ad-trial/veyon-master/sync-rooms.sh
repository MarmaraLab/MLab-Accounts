#!/bin/sh
# Keeps this Master's room list in step with the mlab-pcs server, as the agent does on a Windows
# teacher PC: every 30 s it writes `mlab-pcs veyon-rooms` into Master's config, and Master reads
# it again by itself about once a minute.
#   ./sync-rooms.sh <mlab-pcs .env file>      (runs until stopped)
set -eu
cd "$(dirname "$0")"
env_file=$(realpath "${1:?usage: sync-rooms.sh <mlab-pcs .env file>}")
server=../../../apps/lab-pcs/server
mkdir -p out
last=
while true; do
  if (cd "$server" && uv run -q mlab-pcs --env "$env_file" veyon-rooms) > out/rooms.json.new; then
    if ! cmp -s out/rooms.json.new out/rooms.json; then
      mv out/rooms.json.new out/rooms.json
      ./run.sh cli config import /out/rooms.json && echo "$(date +%T) room list updated"
    fi
  fi
  sleep 30
done
