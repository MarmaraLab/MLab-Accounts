#!/usr/bin/env bash
# Trial: create per-student H: folders with private ACLs, then test access as a student over SMB.
# Usage: ./homes.sh <slips.csv>   (run from this folder with the stack up)
set -uo pipefail
cd "$(dirname "$0")"
SLIPS=$1; sed -i 's/\r$//' "$SLIPS"
ADMIN="MLAB\\Administrator%$(grep -oP '^ADMIN_PASSWORD=\K.*' .env)"
dc() { docker compose exec -T dc1 "$@" </dev/null; }
dc_in() { docker compose exec -T dc1 "$@"; }

echo "== Share root: admins full; students may only traverse (no listing of others' folders)"
dc smbcacls //127.0.0.1/users "" -U "$ADMIN" --set \
  'ACL:BUILTIN\Administrators:ALLOWED/OI|CI/FULL,ACL:NT AUTHORITY\SYSTEM:ALLOWED/OI|CI/FULL,ACL:MLAB\Domain Users:ALLOWED/0x0/0x001000A0' \
  && echo "root ACL set"

echo "== Per-student folders"
t0=$(date +%s.%N); n=0
while IFS=, read -r user _name _class _pw; do
  [ "$user" = username ] && continue
  dc smbclient //127.0.0.1/users -U "$ADMIN" -c "mkdir $user" >/dev/null 2>&1
  dc smbcacls //127.0.0.1/users "$user" -U "$ADMIN" --add "ACL:MLAB\\$user:ALLOWED/OI|CI/FULL" >/dev/null 2>&1 && n=$((n+1))
done < "$SLIPS"
echo "created $n folders in $(python3 -c "print(round($(date +%s.%N)-$t0,1))")s"

U=1409
OLD=$(awk -F, -v u=$U '$1==u {print $4}' "$SLIPS")
NEW="orman-pusula-kedi-73"
echo "== Student $U, first use of the slip password (expect: must change)"
dc smbclient //127.0.0.1/users -U "MLAB\\$U%$OLD" -c ls 2>&1 | grep -oE 'NT_STATUS_[A-Z_]+' | head -1
echo "== Student changes password (as Windows would prompt)"
printf '%s\n%s\n%s\n' "$OLD" "$NEW" "$NEW" | dc_in smbpasswd -r 127.0.0.1 -U "$U" -s 2>&1 | tail -1
echo "== Own folder: write + list"
dc smbclient //127.0.0.1/users -U "MLAB\\$U%$NEW" -c "cd $U; put /etc/hostname odev.txt; ls" 2>&1 | grep -E 'odev|NT_STATUS' | head -2
echo "== Another student's folder (expect: denied)"
dc smbclient //127.0.0.1/users -U "MLAB\\$U%$NEW" -c "cd 551; ls" 2>&1 | grep -oE 'NT_STATUS_[A-Z_]+' | head -1
echo "== List share root (expect: denied)"
dc smbclient //127.0.0.1/users -U "MLAB\\$U%$NEW" -c "ls" 2>&1 | grep -oE 'NT_STATUS_[A-Z_]+' | head -1
