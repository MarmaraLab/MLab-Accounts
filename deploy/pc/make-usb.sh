#!/usr/bin/env bash
# Builds the USB stick that installs Windows on a lab PC, ready to join the domain (ADRs 0019, 0020).
#
#   deploy/pc/make-usb.sh --iso Win11.iso [--env usb.env] [--pcs pcs.csv] [--agent mlab-agent.exe] [--out usb.img]
#   deploy/pc/make-usb.sh --write usb.img /dev/sdX
#   deploy/pc/make-usb.sh --pairs pcs.csv LAB1-PC 1-10
#   deploy/pc/make-usb.sh --collect list.csv FOLDER...
#
# The first makes an image file and needs no root. The second writes it to a stick, erasing it. The third makes
# a list of names with made-up network addresses, which the stick gives out by itself (ADR 0031). The fourth puts
# what the PCs saved on USB drives (their names and network addresses) into one list, and checks it (ADR 0023).
# Runs on any Linux with 7z, wimlib, mtools and dosfstools; needs about 20 GB of free disk.
set -euo pipefail
umask 077   # the image holds passwords

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
LABEL=MLAB-USB

step() { printf '\033[1m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die() { printf '\033[31merror: %s\033[0m\n' "$*" >&2; exit 1; }
usage() { sed -n '2,12s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit "${1:-0}"; }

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
  # Two sticks with the same names to give out would give two PCs the same one.
  local once=''
  if MTOOLS_SKIP_CHECK=1 mtype -i "$image@@1M" ::/mlab-names.txt > /dev/null 2>&1; then
    once=$image.written
    [ ! -e "$once" ] || die "this image is on a stick already, and its names are for one stick only. For another stick build an image from another list. If that stick was never used, delete $once and run this again"
  fi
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
  [ -z "$once" ] || : > "$once"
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

# usb/autounattend.xml with the settings filled in. $1: what goes in place of the disk's comment.
answers() {
  local text name
  text=$(<"$HERE/usb/autounattend.xml")
  text=${text/'<!-- @DISK_CHOICE@ -->'/"$1"}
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
  <MacRandomization xmlns="http://www.microsoft.com/networking/WLAN/profile/v3"><enableRandomization>false</enableRandomization></MacRandomization>
</WLANProfile>
XML
}

# The PC list as "SERIAL NAME [MAC]" lines: serials in capitals without hyphens, MACs as 00-00-00-00-00-00.
# More columns are ignored (what a PC saves has five). "*" for a serial: the stick gives that name to a PC it
# hasn't seen (ADR 0031). $2: a MAC is needed and must be made up ("set").
pc_list() {
  local file=$1 set=${2:-} line serial name mac n=0 LC_ALL=C   # or A-Z takes Turkish letters too
  local -A serials=() names=() macs=()
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    line=${line#$'\xef\xbb\xbf'}; line=${line//[$' \t\r"']/}; line=${line//;/,}
    [[ -z ${line//,/} || $line == '#'* ]] && continue
    [[ $line =~ ^([A-Za-z0-9-]+|\*),([A-Za-z0-9-]+)(,([^,]*))?(,.*)?$ ]] || die "$file, line $n: expected a serial number and a name, such as PF-0AAAAA,LAB1-PC01"
    serial=${BASH_REMATCH[1]//-/} name=${BASH_REMATCH[2]} mac=${BASH_REMATCH[4]}
    serial=${serial^^} name=${name^^} mac=${mac//[-:.]/}; mac=${mac^^}
    # NetBIOS: 15 characters, and not digits alone.
    [[ $name =~ ^[A-Z0-9]([A-Z0-9-]{0,13}[A-Z0-9])?$ && ! $name =~ ^[0-9]+$ ]] || die "$file, line $n: $name can't be a PC's name (up to 15 letters, digits and hyphens)"
    [ "$serial" = '*' ] || [ ${#serial} -ge 6 ] || die "$file, line $n: $serial is too short for a serial number"
    [ "$serial" = '*' ] || [ -z "${serials[$serial]:-}" ] || die "$file, line $n: serial number $serial is there twice"
    [ -z "${names[$name]:-}" ] || die "$file, line $n: the name $name is there twice (also ${names[$name]})"
    if [ -n "$mac" ]; then
      [[ $mac =~ ^[0-9A-F]{12}$ && $mac != 000000000000 && $mac != FFFFFFFFFFFF ]] || die "$file, line $n: that isn't a network address: ${BASH_REMATCH[0]:-$mac}"
      [ -z "${macs[$mac]:-}" ] || die "$file, line $n: the network address of $name is also ${macs[$mac]}'s"
      # The second digit says "made up, one device": Windows' Wi-Fi drivers take no other.
      [ "$set" != set ] || [[ $mac =~ ^.[26AE] ]] || die "$file, line $n: MLAB_USB_SET_MAC needs an address whose second digit is 2, 6, A or E, such as 02-00-00-00-01-07"
      macs[$mac]=$name
      mac=" ${mac:0:2}-${mac:2:2}-${mac:4:2}-${mac:6:2}-${mac:8:2}-${mac:10:2}"
    elif [ "$set" = set ]; then
      die "$file, line $n: MLAB_USB_SET_MAC needs a network address for $name"
    fi
    serials[$serial]=1 names[$name]=$serial
    printf '%s %s%s\n' "$serial" "$name" "$mac"
  done < "$file"
}

# A list of names for the stick to give out, each with a made-up address (ADR 0031).
pairs() {
  local out=$1 prefix=${2^^} first last width n b list
  [ ! -e "$out" ] || die "$out exists already"
  [[ $3 =~ ^([0-9]{1,4})-([0-9]{1,4})$ ]] || die "$3: expected numbers such as 1-10"
  first=$((10#${BASH_REMATCH[1]})) last=$((10#${BASH_REMATCH[2]})) width=${#BASH_REMATCH[2]}
  [ "$first" -le "$last" ] || die "$3: the first number is the bigger one"
  [ "$width" -ge 2 ] || width=2
  list=$(echo '# *,Name,Wi-Fi address: the stick gives each PC the next one. Every stick needs its own list.'
    for ((n = first; n <= last; n++)); do
      b=$(od -An -N5 -tx1 /dev/urandom)
      printf '*,%s%0*d,02%s\n' "$prefix" "$width" "$n" "$(tr ' a-f' '-A-F' <<<"$b")"
    done)
  pc_list <(printf '%s\n' "$list") set > /dev/null
  printf '%s\n' "$list" > "$out"
  note "$out: $((last - first + 1)) names. Give this list to the network's owner before any of them is used."
}

# One list from what each PC saved on USB drives (usb/network.ps1): FOLDER is a drive, or its MLab-PCs folder.
collect() {
  local out=$1 folder file serial; shift
  local -A from=()
  [ ! -e "$out" ] || die "$out exists already"
  WORK=$(mktemp -d)
  trap 'rm -rf "$WORK"' EXIT
  for folder in "$@"; do
    [ ! -d "$folder/MLab-PCs" ] || folder=$folder/MLab-PCs
    [ -d "$folder" ] || die "no such folder: $folder"
    for file in "$folder"/*.csv; do
      serial=$(basename "$file" .csv)
      [ -f "$file" ] && [[ $serial =~ ^[A-Z0-9]{6,}$ ]] || continue   # a list, not one PC's file
      if [ -n "${from[$serial]:-}" ] && ! cmp -s "$file" "${from[$serial]}"; then
        note "! $serial was saved twice, differently. Kept the newer:"
        note "    $(tr -d '\r\n' < "$file")"
        note "    $(tr -d '\r\n' < "${from[$serial]}")"
        [ "$file" -nt "${from[$serial]}" ] || continue
      fi
      from[$serial]=$file
    done
  done
  [ ${#from[@]} -gt 0 ] || die "no PCs' files there"
  for serial in "${!from[@]}"; do head -n 1 "${from[$serial]}" | tr -d '\r'; done | sort -t, -k2,2V > "$WORK/list.csv"
  pc_list "$WORK/list.csv" > "$WORK/pcs.txt" || die "fix that on the PC (or in its file) and run this again: nothing written"
  ! grep -vE ' .* ' "$WORK/pcs.txt" | sed 's/^/    ! no Wi-Fi address: /' | grep . || true
  { echo '# Serial number,Name,Wi-Fi address,The Wi-Fi adapter'"'"'s own address,Wired address'; cat "$WORK/list.csv"; } > "$out"
  note "$out: ${#from[@]} PCs, no name or address twice."
}

# Puts usb/boot/ in Setup's boot image, to run before Setup (ADRs 0020, 0031).
add_start() {
  local files=$1 boot=$WORK/boot file index
  mkdir "$boot"
  sed 's/$/\r/' "$HERE/usb/boot/start.cmd" > "$boot/start.cmd"
  # UTF-16 with its mark: cscript would read anything else in the Windows language's own encoding.
  { printf '\xff\xfe'; sed 's/$/\r/' "$HERE/usb/boot/start.js" | iconv -f UTF-8 -t UTF-16LE; } > "$boot/start.js"
  sed 's/$/\r/' "$HERE/usb/boot/winpeshl.ini" > "$WORK/winpeshl.ini"
  [ -z "$MLAB_USB_ERASE_MODEL" ] || printf '%s\n' "$MLAB_USB_ERASE_MODEL" > "$boot/model.txt"
  answers '<ImageInstall><OSImage><InstallTo><DiskID>@DISK@</DiskID><PartitionID>3</PartitionID></InstallTo></OSImage></ImageInstall>' > "$boot/answers-disk.xml"
  index=$(wimlib-imagex info "$files/sources/boot.wim" | sed -n 's/^Boot Index: *//p')
  chmod u+w "$files/sources/boot.wim"
  wimlib-imagex update "$files/sources/boot.wim" "$index" >/dev/null <<CMDS
add '$boot' /mlab
add '$WORK/winpeshl.ini' /Windows/System32/winpeshl.ini
CMDS
}

build() {
  local iso=$1 settings=$2 agent=$3 out=$4 pcs=$5 tool
  for tool in 7z wimlib-imagex mcopy mkfs.vfat sfdisk; do
    command -v "$tool" >/dev/null || die "$tool is missing (packages: 7zip, wimlib or wimtools, mtools, dosfstools, fdisk)"
  done
  [ -f "$iso" ] || die "no such ISO: $iso"
  [ -f "$agent" ] || die "no agent at $agent: copy /var/lib/mlab/usb/files/mlab-agent.exe from the server, or build it"
  [ ! -e "$out" ] || die "$out exists already"

  local MLAB_USB_EDITION='Windows 11 Education' MLAB_USB_SETUP_KEY='' MLAB_USB_ADMIN=mlabadmin MLAB_USB_ADMIN_PASSWORD='' \
    MLAB_USB_REGION=tr-TR MLAB_USB_KEYBOARD=041f:0000041f MLAB_USB_TIMEZONE='Turkey Standard Time' \
    MLAB_USB_WIFI_SSID='' MLAB_USB_WIFI_KEY='' MLAB_USB_DOMAIN='' MLAB_USB_SERVER='' MLAB_USB_LANGUAGE='' \
    MLAB_USB_ERASE_MODEL='' MLAB_USB_SET_MAC=false
  load_settings "$settings"
  [ ${#MLAB_USB_ADMIN_PASSWORD} -ge 12 ] || die "MLAB_USB_ADMIN_PASSWORD needs at least 12 characters"
  [[ $MLAB_USB_SETUP_KEY =~ ^([A-Z0-9]{5}-){4}[A-Z0-9]{5}$ ]] || die "MLAB_USB_SETUP_KEY isn't a product key"
  (LC_ALL=C; [[ $MLAB_USB_ADMIN =~ ^[A-Za-z][A-Za-z0-9._-]{0,19}$ ]]) || die "MLAB_USB_ADMIN isn't a usable account name"
  [[ $MLAB_USB_DOMAIN =~ ^([a-z0-9-]+(\.[a-z0-9-]+)+)?$ ]] || die "MLAB_USB_DOMAIN isn't a domain name"
  [[ $MLAB_USB_SERVER =~ ^([0-9]+(\.[0-9]+){3})?$ ]] || die "MLAB_USB_SERVER isn't an IPv4 address"
  [[ $MLAB_USB_SET_MAC =~ ^(true|false)$ ]] || die "MLAB_USB_SET_MAC must be true or false"
  [ "$MLAB_USB_SET_MAC" = false ] || [ -n "$pcs" ] || die "MLAB_USB_SET_MAC needs a list of PCs (pcs.csv)"
  if [ -n "$MLAB_USB_WIFI_SSID" ]; then
    [ ${#MLAB_USB_WIFI_KEY} -ge 8 ] && [ ${#MLAB_USB_WIFI_KEY} -le 63 ] || die "MLAB_USB_WIFI_KEY needs 8 to 63 characters"
  fi

  WORK=$(mktemp -d "$(dirname "$(readlink -m "$out")")/.make-usb.XXXXXX")
  trap 'rm -rf "$WORK"' EXIT
  if [ -n "$pcs" ]; then
    [ -f "$pcs" ] || die "no such PC list: $pcs"
    pc_list "$pcs" "$([ "$MLAB_USB_SET_MAC" = false ] || echo set)" > "$WORK/list.txt"
    [ -s "$WORK/list.txt" ] || die "$pcs has no PCs in it"
    sed -n 's/^\* //p' "$WORK/list.txt" > "$WORK/names.txt"
    grep -v '^\*' "$WORK/list.txt" > "$WORK/pcs.txt" || true
    # Whose address would it be? Only made-up ones can be on the list before the PC is known.
    [ "$MLAB_USB_SET_MAC" = true ] || ! grep -q ' ' "$WORK/names.txt" || die "$pcs has addresses for PCs without a serial number: that needs MLAB_USB_SET_MAC=true"
    note "$(wc -l < "$WORK/pcs.txt") PCs on the list, $(wc -l < "$WORK/names.txt") names to give out"
  fi
  local files=$WORK/files source index kit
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
  answers '' > "$files/autounattend.xml"
  # Setup copies $OEM$/$1 to C:\ while the stick is still in.
  kit="$files/sources/\$OEM\$/\$1/MLab"
  mkdir -p "$kit"
  cp "$HERE/usb/first-logon.ps1" "$HERE/usb/network.ps1" "$HERE/usb/connect.ps1" "$HERE/usb/join.ps1" "$HERE/join-pc.ps1" "$kit/"
  cp "$agent" "$kit/mlab-agent.exe"
  printf '{"domain": "%s", "server": "%s", "setMac": %s}\n' "$MLAB_USB_DOMAIN" "$MLAB_USB_SERVER" "$MLAB_USB_SET_MAC" > "$kit/kit.json"
  [ -z "$MLAB_USB_WIFI_SSID" ] || wifi_profile > "$kit/wifi.xml"
  [ -z "$pcs" ] || cp "$WORK/pcs.txt" "$kit/"
  if [ -s "$WORK/names.txt" ]; then
    cp "$WORK/names.txt" "$files/mlab-names.txt"
    note "This image is for one stick: another one would give out the same names."
  fi
  if [ -n "$MLAB_USB_ERASE_MODEL" ] || [ -s "$WORK/names.txt" ]; then add_start "$files"; fi
  if [ -n "$MLAB_USB_ERASE_MODEL" ]; then
    note "A \"$MLAB_USB_ERASE_MODEL\" started from this stick is erased without the disk page."
  fi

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

iso='' settings=$HERE/usb/usb.env agent=$HERE/../../apps/lab-pcs/agent/dist/mlab-agent.exe out=mlab-usb.img pcs=''
[ ! -f "$HERE/usb/pcs.csv" ] || pcs=$HERE/usb/pcs.csv
[ $# -gt 0 ] || usage 1
while [ $# -gt 0 ]; do
  case $1 in
    --write) [ $# -eq 3 ] || usage 1; write_stick "$2" "$3"; exit ;;
    --pairs) [ $# -eq 4 ] || usage 1; pairs "$2" "$3" "$4"; exit ;;
    --collect) [ $# -ge 3 ] || usage 1; collect "${@:2}"; exit ;;
    --iso|--env|--pcs|--agent|--out)
      [ $# -ge 2 ] || usage 1
      case $1 in --iso) iso=$2 ;; --env) settings=$2 ;; --pcs) pcs=$2 ;; --agent) agent=$2 ;; --out) out=$2 ;; esac
      shift 2 ;;
    -h|--help) usage ;;
    *) usage 1 ;;
  esac
done
[ -n "$iso" ] || usage 1
build "$iso" "$settings" "$agent" "$out" "$pcs"
