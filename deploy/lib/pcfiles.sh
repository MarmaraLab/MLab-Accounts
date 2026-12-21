# Step 5b: what the PCs get from this server, besides settings: the agent and join-pc.ps1 for the
# USB stick, the teacher program (ADR 0014) and, with MLAB_VEYON=true, Veyon's installer and its
# settings (ADR 0006). The programs are built from this checkout; Veyon's installer is downloaded
# at the version pinned here and checked against its SHA-256.

# Keep in step with deploy/images/veyon/Dockerfile (the WebAPI runs the same version).
VEYON_INSTALLER=veyon-4.11.7.0-win64-setup.exe
VEYON_INSTALLER_URL=https://github.com/veyon/veyon/releases/download/v4.11.7/$VEYON_INSTALLER
VEYON_INSTALLER_SHA256=653643383c565395277c09a290b1a51863fb40d99b9ae316e2c4817b89d5114b

USB=$STATE/usb                     # copy this folder to the USB stick for join-pc.ps1
PROGRAMS=$STATE/pcs/files/programs
VEYON_FILES=$STATE/pcs/files/veyon

# The teacher program the PC server hands out; empty before the first build.
teacher_app() { compgen -G "$PROGRAMS/mlab-teacher-*.exe" | sort -V | tail -n 1 || true; }

# Builds the agent and the teacher program (a few minutes and about 2 GB of disk the first time,
# seconds when their code hasn't changed), and puts each where it's used. $1: --pull to build on
# a fresh .NET image.
build_programs() {
  local out
  out=$(mktemp -d)
  docker build --quiet ${1:+"$1"} -f "$DEPLOY/images/programs/Dockerfile" \
    --output "type=local,dest=$out" "$DEPLOY/.." >/dev/null || die "building the agent and the teacher program failed"
  [ -f "$out/mlab-agent.exe" ] && compgen -G "$out/mlab-teacher-*.exe" >/dev/null \
    || die "the programs' build gave no mlab-agent.exe or mlab-teacher-*.exe"

  install -d -m 755 "$USB"
  install -m 644 "$out/mlab-agent.exe" "$USB/mlab-agent.exe"
  install -m 644 "$DEPLOY/pc/join-pc.ps1" "$USB/join-pc.ps1"
  install -d -m 750 -o "$PCS_UID" -g "$PCS_UID" "$PROGRAMS"
  # A version already here is kept: teacher PCs reinstall the program whenever its file changes, so
  # only a new <Version> (apps/lab-pcs/teacher-app/Directory.Build.props) replaces it.
  local exe
  for exe in "$out"/mlab-teacher-*.exe; do
    [ -f "$PROGRAMS/$(basename "$exe")" ] || install -m 600 -o "$PCS_UID" -g "$PCS_UID" "$exe" "$PROGRAMS/$(basename "$exe")"
  done
  # Only the newest teacher program is handed out: older ones go.
  for exe in "$PROGRAMS"/mlab-teacher-*.exe; do
    [ "$exe" = "$(teacher_app)" ] || rm -f "$exe"
  done
  rm -rf "$out"
  note "agent and join-pc.ps1 in $USB, $(basename "$(teacher_app)") for teacher PCs"
}

fetch_veyon() {
  install -d -m 750 -o "$PCS_UID" -g "$PCS_UID" "$VEYON_FILES"
  local target=$VEYON_FILES/$VEYON_INSTALLER tmp
  if [ ! -f "$target" ] || ! echo "$VEYON_INSTALLER_SHA256  $target" | sha256sum -c --status >/dev/null 2>&1; then
    tmp=$(mktemp)
    curl -fsSL --retry 3 -o "$tmp" "$VEYON_INSTALLER_URL" || { rm -f "$tmp"; die "can't download $VEYON_INSTALLER_URL"; }
    echo "$VEYON_INSTALLER_SHA256  $tmp" | sha256sum -c --status \
      || { rm -f "$tmp"; die "$VEYON_INSTALLER doesn't match its pinned SHA-256: not used"; }
    install -m 600 -o "$PCS_UID" -g "$PCS_UID" "$tmp" "$target"
    rm -f "$tmp"
    note "downloaded $VEYON_INSTALLER"
  fi
  # The PCs' Veyon settings (key file sign-in) and Veyon Master's on teacher PCs. To change them,
  # point MLAB_PCS_VEYON_CONFIG or MLAB_PCS_VEYON_MASTER_CONFIG at a file of your own: these
  # copies are rewritten on every run.
  local app=$DEPLOY/../apps/lab-pcs/server
  install -m 600 -o "$PCS_UID" -g "$PCS_UID" "$app/veyon.example.json" "$VEYON_FILES/veyon.json"
  install -m 600 -o "$PCS_UID" -g "$PCS_UID" "$app/veyon-master.example.json" "$VEYON_FILES/veyon-master.json"
}

prepare_pc_files() {
  install -d -m 750 -o "$PCS_UID" -g "$PCS_UID" "$STATE/pcs" "$STATE/pcs/files"
  build_programs "${1:-}"
  [ "${MLAB_VEYON:-false}" = true ] && fetch_veyon
  return 0
}
