# Backups (ADR 0011): restic, encrypted and deduplicated, to MLAB_BACKUP_REPO.
# Nightly: a consistent copy of the domain (samba-tool domain backup offline), the three SQLite
# databases (copied with SQLite's backup API), the secrets and config, and the home folders with
# owners, POSIX ACLs and NT ACLs (extended attributes). Kept: 7 daily, 4 weekly, 6 monthly.

STAGING=$STATE/backup   # tonight's copies of the domain and the databases
PENDING=$STATE/restore-pending   # a restore's last steps haven't run yet

restic_env() {
  [ -n "${MLAB_BACKUP_REPO:-}" ] || die "MLAB_BACKUP_REPO is empty"
  export RESTIC_REPOSITORY=$MLAB_BACKUP_REPO RESTIC_PASSWORD=$MLAB_BACKUP_PASSWORD RESTIC_CACHE_DIR=/var/cache/restic
}

sqlite_copy() {  # source, target
  [ -f "$1" ] || return 0
  python3 -I - "$1" "$2" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
src.backup(dst)
dst.close(); src.close()
PY
}

run_backup() {
  restic_env
  restic cat config >/dev/null 2>&1 || { note "making the restic repository"; restic init >/dev/null; }
  rm -rf "$STAGING" "$STATE/samba/lib/mlab-backup"
  install -d -m 700 "$STAGING"
  compose exec -T dc samba-tool domain backup offline --targetdir=/var/lib/samba/mlab-backup >/dev/null
  mv "$STATE/samba/lib/mlab-backup"/samba-backup-*.tar.bz2 "$STAGING/domain.tar.bz2"
  rm -rf "$STATE/samba/lib/mlab-backup"
  sqlite_copy "$STATE/registry/registry.sqlite3" "$STAGING/registry.sqlite3"
  sqlite_copy "$STATE/pcs/pcs.sqlite3" "$STAGING/pcs.sqlite3"
  sqlite_copy "$STATE/authelia/db.sqlite3" "$STAGING/authelia.sqlite3"
  # The live databases and Samba's files are left out: their consistent copies are in $STAGING. Shared files
  # (ADR 0025) aren't backed up: they're large, and whoever uploaded one still has it.
  restic backup --quiet --tag mlab --exclude "$STATE/samba" --exclude "$STATE/registry/registry.sqlite3*" \
    --exclude "$STATE/pcs/pcs.sqlite3*" --exclude "$STATE/authelia/db.sqlite3*" --exclude "$STATE/pcs/shared" \
    "$STATE" "$HOMES"
  restic forget --quiet --tag mlab --keep-daily 7 --keep-weekly 4 --keep-monthly 6 --prune
  note "backed up: $(restic snapshots --tag mlab --latest 1 --compact | awk 'NR == 3 {print $1, $2, $3}')"
}

# On a fresh machine, after the checks, packages, firewall and home partition: puts /var/lib/mlab
# and the home folders back, and unpacks the domain in place, under its old name. (samba-tool domain
# backup restore insists on a new DC name, to keep two copies of one DC apart; with a single DC whose
# old machine is gone, unpacking in place is right.)
run_restore() {
  local snapshot=${1:-latest}
  if [ -f "$PENDING" ]; then
    note "continuing the restore begun earlier"
    return
  fi
  restic_env
  [ ! -f "$STATE/samba/lib/private/sam.ldb" ] || die "this machine already has a domain: restore only onto a fresh one"
  note "restoring snapshot $snapshot"
  restic restore "$snapshot" --tag mlab --target / --include "$STATE" --include "$HOMES"
  local tar=$STAGING/domain.tar.bz2
  [ -f "$tar" ] || die "the snapshot holds no domain backup"
  # samba-tool domain backup offline's archive: etc/, private/, state/ and sysvol.tar.gz, whose NT
  # ACLs (*.NTACL files) only Samba's own restore applies. They're rebuilt from the GPOs instead
  # (samba-tool ntacl sysvolreset), once the DC runs.
  python3 -I - "$tar" "$STATE/samba" <<'PY'
import io, os, sys, tarfile
src, samba = sys.argv[1], sys.argv[2]
lib = os.path.join(samba, "lib")
def unpack(archive, where, rename):
    for m in archive.getmembers():
        target = rename(m.name)
        if target is None:
            continue
        m.name = target
        archive.extract(m, where, filter="tar")
with tarfile.open(src) as t:
    unpack(t, samba, lambda n: n if n.startswith("etc/") else None)
    unpack(t, lib, lambda n: n if n.startswith("private/") else None)
    unpack(t, lib, lambda n: n[len("state/"):] if n.startswith("state/") else None)
    with tarfile.open(fileobj=io.BytesIO(t.extractfile("sysvol.tar.gz").read())) as sysvol:
        unpack(sysvol, os.path.join(lib, "sysvol"), lambda n: None if n.endswith(".NTACL") else n)
PY
  mv -f "$STAGING/registry.sqlite3" "$STATE/registry/registry.sqlite3" 2>/dev/null || true
  [ -f "$STAGING/pcs.sqlite3" ] && install -o "$PCS_UID" -g "$PCS_UID" -m 600 "$STAGING/pcs.sqlite3" "$STATE/pcs/pcs.sqlite3"
  [ -f "$STAGING/authelia.sqlite3" ] && install -o "$AUTHELIA_UID" -g "$AUTHELIA_UID" -m 600 "$STAGING/authelia.sqlite3" "$STATE/authelia/db.sqlite3"
  touch "$PENDING"
}
