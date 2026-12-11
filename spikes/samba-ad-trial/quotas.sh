#!/bin/bash
# Gives every student home folder its own XFS project quota (project ID = the user's RID), as
# the registry will. Counts by folder, so files written over SMB and by a web app both count.
# Usage: ./quotas.sh [default_limit] [user=limit ...]    e.g. ./quotas.sh 1g 1409=100m
set -euo pipefail
cd "$(dirname "$0")"
default=${1:-1g}
shift || true
declare -A override=()
for kv in "$@"; do override[${kv%%=*}]=${kv#*=}; done

dc() { docker compose exec -T dc1 "$@"; }

# user RID pairs for every student (students have employeeID set).
pairs=$(dc ldbsearch -H /var/lib/samba/private/sam.ldb '(&(objectClass=user)(employeeID=*))' \
          sAMAccountName objectSid </dev/null \
        | awk '/^dn:/{u=""; r=""} /^sAMAccountName:/{u=$2} /^objectSid:/{n=split($2,a,"-"); r=a[n]}
               u != "" && r != "" {print u, r; u=""; r=""}')

jobs=""
while read -r user rid; do jobs+="$user $rid ${override[$user]:-$default}"$'\n'; done <<< "$pairs"

# One xfs_quota run per student: within a single run, "project -p" paths accumulate and every
# later setup re-tags all of them with its own ID.
dc bash -c 'while read -r user rid limit; do
              [ -n "$user" ] || continue
              xfs_quota -x -c "project -s -p /srv/users/$user $rid" -c "limit -p bhard=$limit $rid" \
                /srv/users >/dev/null
            done' <<< "$jobs"

echo "$(wc -l <<< "$pairs") student folders have quotas (default $default):"
report=$(dc xfs_quota -x -c 'report -p -N' /srv/users </dev/null)
while read -r user rid; do
  read -r _ used _ hard _ < <(grep "^#$rid " <<< "$report" || echo "- ? - ?")
  printf '  %-6s project %-5s used %6s KiB of %s KiB\n' "$user" "$rid" "$used" "$hard"
done <<< "$pairs"
