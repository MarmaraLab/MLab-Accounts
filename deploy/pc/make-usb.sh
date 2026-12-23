#!/usr/bin/env bash
# Builds the USB stick that installs Windows on a lab PC, ready to join the domain (ADR 0019).
#
#   deploy/pc/make-usb.sh --iso Win11.iso [--env usb.env] [--agent mlab-agent.exe] [--out usb.img]
#   deploy/pc/make-usb.sh --write usb.img /dev/sdX
#
# The first makes an image file and needs no root. The second writes it to a stick, erasing it.
# Runs on any Linux with 7z, wimlib, mtools and dosfstools; needs about 20 GB of free disk.
set -euo pipefail
umask 077   # the image holds passwords

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
LABEL=MLAB-USB

step() { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }
usage() { sed -n '2,8s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit "${1:-0}"; }

# --- Writing a stick -----------------------------------------------------------------------------

write_stick() {
  local image=$1 disk=$2 real info answer
  [ -f "$image" ] || die "no such image: $image"
  real=$(readlink -f "$disk")
  [ -b "$real" ] || die "$disk isn't a disk"
  [ "$(lsblk -dno TYPE "$real")" = disk ] || die "$real isn't a whole disk (give /dev/sdX, not /dev/sdX1)"
  # Never an internal disk, whatever was typed.
  [ "$(lsblk -dno TRAN "$real" | tr -d ' ')" = usb ] || die "$real isn't a USB disk"
  lsblk -nro MOUNTPOINTS "$real" | grep -q . && die "$real is in use: unmount it first"
  [ "$(lsblk -bdno SIZE "$real" | tr -d ' ')" -ge "$(stat -c %s "$image")" ] || die "$real is smaller than the image"
  info=$(lsblk -dno NAME,SIZE,VENDOR,MODEL "$real")
  step "Everything on this stick will be erased:"
  lsblk -o NAME,SIZE,VENDOR,MODEL,LABEL,FSTYPE "$real" | sed 's/^/    /'
  read -r -p "    Type $(basename "$real") to go on: " answer
  [ "$answer" = "$(basename "$real")" ] || die "nothing written"
  [ "$(lsblk -dno NAME,SIZE,VENDOR,MODEL "$real")" = "$info" ] || die "the disk changed meanwhile: nothing written"
  sudo dd if="$image" of="$real" bs=4M conv=fsync oflag=direct status=progress
  step "Checking what was written"
  sudo cmp -n "$(stat -c %s "$image")" "$image" "$real" || die "the stick doesn't match the image: try another one"
  note "The stick is ready."
}

# --- Building the image --------------------------------------------------------------------------

# Not ${1//&/...}: from bash 5.2 on, & in the replacement means what was matched.
xml() { printf %s "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'; }

load_settings() {
  local line
  [ -f "$1" ] || die "$1 is missing: copy deploy/pc/usb/usb.env.example to it and fill it in"
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    [[ $line =~ ^[[:space:]]*(#|$) ]] && continue
    [[ $line =~ ^(MLAB_USB_[A-Z_]+)=(.*)$ ]] || die "$1: can't read this line: ${line%%=*}=..."
    printf -v "${BASH_REMATCH[1]}" %s "${BASH_REMATCH[2]}"
  done < "$1"
}

# usb/autounattend.xml with the settings filled in.
answers() {
  local text name
  text=$(<"$HERE/usb/autounattend.xml")
  for name in LANGUAGE KEYBOARD REGION TIMEZONE SETUP_KEY ADMIN ADMIN_PASSWORD; do
    local setting=MLAB_USB_$name value
    value=$(xml "${!setting}")
    text=${text//"@$name@"/"$value"}
  done
  printf '%s\n' "$text"
}

wifi_profile() {
  local ssid hex
  ssid=$(xml "$MLAB_USB_WIFI_SSID")
  hex=$(printf %s "$MLAB_USB_WIFI_SSID" | od -An -tx1 | tr -d ' \n' | tr a-f A-F)
  cat <<XML
<?xml version="1.0" encoding="utf-8"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>$ssid</name>
  <SSIDConfig><SSID><hex>$hex</hex><name>$ssid</name></SSID></SSIDConfig>
  <connectionType>ESS</connectionType>
  <connectionMode>auto</connectionMode>
  <MSM><security>
    <authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
    <sharedKey><keyType>passPhrase</keyType><protected>false</protected><keyMaterial>$(xml "$MLAB_USB_WIFI_KEY")</keyMaterial></sharedKey>
  </security></MSM>
</WLANProfile>
XML
}

build() {
  local iso=$1 settings=$2 agent=$3 out=$4 tool
  for tool in 7z wimlib-imagex mcopy mkfs.vfat sfdisk; do
    command -v "$tool" >/dev/null || die "$tool is missing (packages: 7zip, wimlib or wimtools, mtools, dosfstools, fdisk)"
  done
  [ -f "$iso" ] || die "no such ISO: $iso"
  [ -f "$agent" ] || die "no agent at $agent: copy /var/lib/mlab/usb/mlab-agent.exe from the server, or build it"
  [ ! -e "$out" ] || die "$out exists already"

  local MLAB_USB_EDITION='Windows 11 Education' MLAB_USB_SETUP_KEY='' MLAB_USB_ADMIN=mlabadmin MLAB_USB_ADMIN_PASSWORD='' \
    MLAB_USB_REGION=tr-TR MLAB_USB_KEYBOARD=041f:0000041f MLAB_USB_TIMEZONE='Turkey Standard Time' \
    MLAB_USB_WIFI_SSID='' MLAB_USB_WIFI_KEY='' MLAB_USB_DOMAIN='' MLAB_USB_SERVER='' MLAB_USB_LANGUAGE=''
  load_settings "$settings"
  [ ${#MLAB_USB_ADMIN_PASSWORD} -ge 12 ] || die "MLAB_USB_ADMIN_PASSWORD needs at least 12 characters"
  [[ $MLAB_USB_SETUP_KEY =~ ^([A-Z0-9]{5}-){4}[A-Z0-9]{5}$ ]] || die "MLAB_USB_SETUP_KEY isn't a product key"
  [[ $MLAB_USB_ADMIN =~ ^[A-Za-z][A-Za-z0-9._-]{0,19}$ ]] || die "MLAB_USB_ADMIN isn't a usable account name"
  [[ $MLAB_USB_DOMAIN =~ ^([a-z0-9-]+(\.[a-z0-9-]+)+)?$ ]] || die "MLAB_USB_DOMAIN isn't a domain name"
  [[ $MLAB_USB_SERVER =~ ^([0-9]+(\.[0-9]+){3})?$ ]] || die "MLAB_USB_SERVER isn't an IPv4 address"
  if [ -n "$MLAB_USB_WIFI_SSID" ]; then
    [ ${#MLAB_USB_WIFI_KEY} -ge 8 ] && [ ${#MLAB_USB_WIFI_KEY} -le 63 ] || die "MLAB_USB_WIFI_KEY needs 8 to 63 characters"
  fi

  WORK=$(mktemp -d "$(dirname "$(readlink -m "$out")")/.make-usb.XXXXXX")
  trap 'rm -rf "$WORK"' EXIT
  local files=$WORK/files source index
  step "Unpacking the ISO"
  7z x -y -bso0 -bsp0 -o"$files" "$iso"
  source=$files/sources/install.wim
  [ -f "$source" ] || source=$files/sources/install.esd
  [ -f "$source" ] && [ -f "$files/efi/boot/bootx64.efi" ] || die "$iso isn't a Windows setup ISO for 64-bit PCs"

  # An evaluation can't be activated later, only installed again.
  wimlib-imagex info "$source" "$MLAB_USB_EDITION" > "$WORK/image" 2>/dev/null \
    || die "no '$MLAB_USB_EDITION' in the ISO. It has: $(wimlib-imagex info "$source" | sed -n 's/^Name: *//p' | paste -sd, | sed 's/,/, /g')"
  ! grep -qE '^Edition ID: *.*Eval$' "$WORK/image" || die "this is an evaluation ISO: Windows from it can never be activated. Use the normal one"
  index=$(sed -n 's/^Index: *//p' "$WORK/image")
  MLAB_USB_LANGUAGE=$(sed -n 's/^Default Language: *//p' "$WORK/image")
  [ -n "$MLAB_USB_LANGUAGE" ] || die "can't tell the ISO's language"
  note "$MLAB_USB_EDITION, $MLAB_USB_LANGUAGE, build $(sed -n 's/^Build: *//p' "$WORK/image").$(sed -n 's/^Service Pack Build: *//p' "$WORK/image")"

  step "Taking out that edition, in parts FAT32 can hold"
  wimlib-imagex export "$source" "$index" "$WORK/install.wim" --quiet
  rm "$source"
  wimlib-imagex split "$WORK/install.wim" "$files/sources/install.swm" 3800 --quiet
  rm "$WORK/install.wim"

  step "Adding the answers and the domain kit"
  answers > "$files/autounattend.xml"
  mkdir "$files/mlab"
  cp "$HERE/usb/first-logon.ps1" "$HERE/usb/join.ps1" "$HERE/join-pc.ps1" "$files/mlab/"
  cp "$agent" "$files/mlab/mlab-agent.exe"
  printf '{"domain": "%s", "server": "%s"}\n' "$MLAB_USB_DOMAIN" "$MLAB_USB_SERVER" > "$files/mlab/kit.json"
  [ -z "$MLAB_USB_WIFI_SSID" ] || wifi_profile > "$files/mlab/wifi.xml"

  step "Making the image"
  local mb
  mb=$(( $(du -sm --apparent-size "$files" | cut -f1) * 102 / 100 + 200 ))
  truncate -s "$((mb + 1))M" "$WORK/usb.img"
  printf 'label: dos\nstart=2048, size=%s, type=c, bootable\n' "$((mb * 2048))" | sfdisk -q "$WORK/usb.img"
  mkfs.vfat -F 32 -s 32 -n "$LABEL" --offset 2048 "$WORK/usb.img" "$((mb * 1024))" >/dev/null
  MTOOLS_SKIP_CHECK=1 mcopy -s -i "$WORK/usb.img@@1M" "$files"/* ::/
  mv "$WORK/usb.img" "$out"
  note "$out ($(du -h --apparent-size "$out" | cut -f1)). It holds passwords: delete it when the sticks are made."
  note "Next: $0 --write $out /dev/sdX"
}

iso='' settings=$HERE/usb/usb.env agent=$HERE/../../apps/lab-pcs/agent/dist/mlab-agent.exe out=mlab-usb.img
[ $# -gt 0 ] || usage 1
while [ $# -gt 0 ]; do
  case $1 in
    --write) [ $# -eq 3 ] || usage 1; write_stick "$2" "$3"; exit ;;
    --iso|--env|--agent|--out)
      [ $# -ge 2 ] || usage 1
      case $1 in --iso) iso=$2 ;; --env) settings=$2 ;; --agent) agent=$2 ;; --out) out=$2 ;; esac
      shift 2 ;;
    -h|--help) usage ;;
    *) usage 1 ;;
  esac
done
[ -n "$iso" ] || usage 1
build "$iso" "$settings" "$agent" "$out"
