# deploy/

The MLab server, set up by one script from one settings file (ADR 0011). It runs the domain
controller, the school registry, the PC server with the dashboard, Authelia for password sign-in
and, if wanted, Veyon's WebAPI for screens, as Docker containers built from this checkout.

## What you need

- A machine running Ubuntu LTS or Debian (other Linux: install the packages in
  `lib/packages.sh` yourself and pass `--no-packages`; an installed docker-ce is kept), with about 2 GB of RAM or more for the
  stack (6 GB is comfortable), and a fixed address on the school network.
- A second disk or partition for the home folders (`H:`), and somewhere for backups: a USB disk,
  or another machine the school controls.
- From the school: its subnets (and which are guest networks), the server's static address or
  DHCP reservation. The school's DHCP and DNS stay as they are (ADR 0015).

## Install

```sh
git clone <this repository> /opt/mlab && cd /opt/mlab
cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
$EDITOR deploy/.env                      # every setting is explained there
sudo deploy/bootstrap.sh --format-homes /dev/disk/by-id/<the homes disk>
```

If the server has one big disk or a RAID array beside its system disk, let it hold all the data, not
only the home folders (ADR 0021):

```sh
sudo deploy/make-volumes.sh /dev/md0     # erases it; refuses if it holds any file
# in deploy/.env: MLAB_HOMES_DEVICE=/dev/mlab/homes and MLAB_STATE_DEVICE=/dev/mlab/state
sudo deploy/bootstrap.sh --format-homes /dev/mlab/homes --format-state /dev/mlab/state
```

The first run takes a while: it builds the images (the dashboard needs about 1.5 GB of free
memory while it builds). At the end it prints what's left by hand: putting the PCs on the domain,
and the first admin:

```sh
sudo mlab first-admin ayse.yilmaz "Ayşe Yılmaz"   # prints a one-time password
```

Keep a copy of `deploy/.env` away from the server: it holds the backup password.

## Installing Windows on the PCs

`pc/make-usb.sh` makes a USB stick that installs Windows 11 Education with the answers filled in
(ADR 0019). It runs on any Linux machine with `7z`, `wimlib`, `mtools` and `dosfstools`, and 20 GB free:

1. Download the normal Windows 11 ISO (x64, Turkish) from microsoft.com/software-download/windows11.
   Not the evaluation one: it can never be activated.
2. Copy `pc/usb/usb.env.example` to `pc/usb/usb.env` and fill it in. Get `mlab-agent.exe` from
   `/var/lib/mlab/usb/files/` on the server, or build it.
3. Optional, for a whole room (ADR 0020):
   - Names, given out by the stick (ADR 0031): `pc/make-usb.sh --pairs pc/usb/pcs.csv LAB1-PC 1-10` makes a list
     of names with made-up Wi-Fi addresses, and `MLAB_USB_SET_MAC=true` puts them on. The first PC gets the first
     name, and a PC installed again with the same stick keeps its own. **Every stick needs its own list and image**
     (`11-20` for the next). Without the addresses' column the PCs keep their own.
   - Names by serial number (ADR 0020), when it matters which PC gets which: see `pcs.csv.example`.
   - No disk page: set `MLAB_USB_ERASE_MODEL` in `usb.env` to the PCs' exact model. **A PC of that
     model started from the stick is then erased after 60 seconds**, unless someone presses Enter or
     Esc. With a list, only the PCs already on it go ahead by themselves, so use both.
4. `pc/make-usb.sh --iso Win11.iso --agent mlab-agent.exe --out usb.img`
5. `pc/make-usb.sh --write usb.img /dev/sdX`, for each stick (16 GB or more). It writes only to USB
   disks and asks first. Then delete `usb.img`: it holds passwords.

On each PC:

1. Start it from the stick (F12 on a ThinkPad), with nothing else plugged in: no network cable either, or the
   PC is on the network under a temporary name. If the stick shows a name, label the PC with it and press OK. If the disk page comes
   up, delete every partition of the internal disk, choose the empty space that's left and press
   Next. **Everything on that disk is lost, and Setup deletes without asking again.** Leave the
   stick's own line, `MLAB-USB`, alone.
2. After the first restart, take the stick out: it's free for the next PC. If the PC says Windows was
   already put on it, it started from the stick again: take the stick out, press Cancel, and turn
   the PC on.
3. After 15 to 20 minutes it signs in by itself. If it isn't on the list it asks for its name (press
   Esc if the Start menu covers the window). Then it restarts.
4. If the network has a list of PCs (ADR 0023): plug any USB drive in and run "MLab - Wi-Fi" on the desktop. It
   saves the PC's name and Wi-Fi address there. Leave the question empty for now. After the last PC,
   `pc/make-usb.sh --collect list.csv /run/media/you/DRIVE...` makes one list for the network's owner.
5. Once they've entered it, copy the list as `pcs.csv` into the drive's `MLab-PCs` folder and run "MLab - Wi-Fi" on
   each PC again, with the drive in: it checks the PC against the list and turns the Wi-Fi on.
6. Let Windows Update finish. Then run "MLab - Kurulum" on the desktop: it does what
   the next section describes.

Once the school has its Education key, on each PC as an administrator: `slmgr /ipk <key>`, then
`slmgr /ato`.

## Putting a PC on the domain

Copy `/var/lib/mlab/usb/` from the server to a USB stick: `bootstrap.sh` puts the agent (built from this
checkout), the scripts and this server's address there. On each PC, **double-click `join.cmd`**. It asks, in Turkish:

- for administrator rights;
- whether it's a lab, general (ADR 0029) or teacher PC, and whether it's one of this name reinstalled (the domain has its account already);
- for a domain account that may add PCs: `MLAB\kurulum`, whose password is `MLAB_JOIN_PASSWORD` in `deploy/.env` (ADR 0033). It
  can only add PCs under new names. A reinstalled PC under its old name, or a server without that setting, needs
  `MLAB\Administrator`, whose password is in `/var/lib/mlab/secrets/admin.pw`.

Then restart the PC. The GPOs and the internal CA arrive, and the agent checks in.

The folder can also go to PCs as a zip, for example through "Dosyalar" (ADR 0025): extract it before running `join.cmd`. It
holds no password, but it does name the domain and the server's internal address.

- **Before:** the PC needs Windows Pro or Education, not Home. Let Windows Update finish, restarting until it has
  nothing left: a restart that cuts an update off can leave Windows unable to boot. For a general or teacher PC, run
  `mlab pcs role general <name>` (or `teacher`) on the server before the restart, or it's set up as a lab PC first.
- **What it does:** sends the domain's names to the server (the PC keeps the school's DNS for everything else,
  ADR 0015), installs the agent and joins the PC into `OU=LabPCs`, `OU=GeneralPCs` or `OU=TeacherPCs`.
- **Without questions:** `powershell -ExecutionPolicy Bypass -File files\join-pc.ps1 -Domain ad.example.org -Server
  10.0.0.10 -Restart`, as an administrator (`-Role general` or `teacher`, `-Rejoin`).
- **Before the server exists:** the agent alone can go on a PC (`mlab-agent install --server
  https://pcs.ad.<domain>:8443`). It waits, doing nothing, until it reaches the server.

**A pilot on a PC that keeps its Windows** works the same way. Its files and local accounts stay, but the PC
becomes a lab PC: domain users' profiles are deleted when they sign out, standard users can't add files to `C:\`,
and the language, updates and Wi-Fi settings follow the server. Know a local administrator's password first:
local accounts sign in as `.\name`.

**`leave.cmd` takes a PC off again**: the agent, the domain and the DNS rule go. The language, installed programs
and domain users' folders stay. Take it out of the dashboard with `mlab pcs forget <name>`.

After that the agent updates itself (ADR 0017): `git pull`, run `bootstrap.sh`, and the new version
goes to the test PCs. Release it for the others in the dashboard (Bilgisayarlar > Ajan güncellemesi).

## Day to day

| Command | Does |
| --- | --- |
| `sudo deploy/bootstrap.sh` | applies a changed `.env`; after `git pull`, upgrades |
| `sudo mlab ps`, `sudo mlab logs pcs` | the containers and their logs |
| `sudo mlab registry import /var/lib/mlab/registry/import/<file>.xlsx` | a student list, dry run; add `--apply` |
| `sudo mlab pcs ...`, `sudo mlab samba-tool ...` | the PC server's and Samba's own commands |
| `sudo deploy/bootstrap.sh backup` | a backup now (the timer runs one every night) |

Timers: `mlab-backup` (nightly, when `MLAB_BACKUP_REPO` is set), `mlab-renew` (daily: renews the
internal certificates with fewer than 60 days left) and `mlab-refresh` (weekly: rebuilds the
images on fresh base images). `systemctl list-timers 'mlab-*'` shows them.

What the PCs get from the server, `bootstrap.sh` builds or fetches on every run: the agent and the
teacher program (built from this checkout in a .NET container: a few minutes and about 2 GB of
disk the first time), and, with `MLAB_VEYON=true`, Veyon's installer (downloaded at the pinned
version, checked by SHA-256) and its settings (`apps/lab-pcs/server/veyon.example.json`: key file
sign-in; `veyon-master.example.json` for teacher PCs). With `MLAB_REMOTE=true` it also downloads
Microsoft's OpenSSH for Windows, pinned the same way. A teacher program version already on the
server is kept, since teacher PCs reinstall it when its file changes: raise its `<Version>` to
hand out a new build. Files of your own (a wallpaper, your own Veyon settings) go in
`/var/lib/mlab/pcs/files/`; point the `MLAB_PCS_*` settings at them there, which wins over
what the script sets.

If the containers don't start after a reboot, check `systemctl status docker`: a missing data volume
keeps them off on purpose. `cat /proc/mdstat`, `sudo lvs` and `findmnt /var/lib/mlab` show which part is gone.
Bring the disk back, then `sudo systemctl start docker`. To grow a volume:
`sudo lvextend -r -L +100G /dev/mlab/homes`.

### When a disk in the array fails

The array keeps working on the disks that are left, and lab PC admins see a red warning on every page of the dashboard
(only there: nothing is mailed). It lists the working disks with their serial numbers, which are also on the disks'
labels: **the broken one is the one that's not in that list.** Never pull a listed one: with RAID 5, everything is lost
when a second disk goes.

1. Make a backup: `sudo deploy/bootstrap.sh backup`.
2. Shut the server down (unless its disk bays allow swapping while it runs), swap the broken disk for one at
   least as big, start it.
3. `lsblk -o NAME,SIZE,SERIAL` shows the new disk's name. Names can change with a restart: go by the serial numbers. If the
   array is on partitions (`/proc/mdstat` says `sdb1`, not `sdb`), copy the layout from a **working** disk, named first:

   ```sh
   sudo sgdisk /dev/<working> -R /dev/<new> && sudo sgdisk -G /dev/<new>
   ```
4. `sudo mdadm /dev/md0 --add /dev/<new>1` (no `1` if the array uses whole disks). The dashboard shows how far it is; 1 TB takes a few hours.

## The dashboard from outside the school

ADR 0022. For a server where a tunnel (such as Cloudflare's) already hands `*.<domain>` to nginx on the loopback:

1. Set `MLAB_PUBLIC_WEB=true` in `deploy/.env` and run `bootstrap.sh`.
2. Put the site it wrote into nginx, and reload:

   ```sh
   sudo cp /var/lib/mlab/config/nginx-mlab.conf /etc/nginx/sites-available/mlab
   sudo ln -s ../sites-available/mlab /etc/nginx/sites-enabled/mlab
   sudo nginx -t && sudo systemctl reload nginx
   ```

The dashboard is then at `https://panel.<domain>`, with a password, so admins should have a second factor (below). Its "Windows hesabımla gir"
goes to the inside address, so it works only on school PCs (ADR 0036). To take it off the
internet, remove the link and reload nginx. When an update changes the site, `bootstrap.sh` says so: repeat step 2.

If a site was listening on port 80 of every address before, nginx needs a restart, not a reload.

## The start page

ADR 0037. `https://<domain>` itself: whoever signs in sees the apps they may open, and pins some on top. On school PCs it's
also at `https://pcs.ad.<domain>:8443/ana/`, where the Windows sign-in works.

1. The dashboard's public side has to be up (above). Set `MLAB_HOME=true` in `deploy/.env` and run `bootstrap.sh`.
2. Look for a site that already answers for the domain: `sudo nginx -T | grep -n server_name`. If there is one, whoever runs
   it takes `<domain>` out of its `server_name` first. With two sites for one name, nginx only warns ("conflicting
   server name") and uses the one it read first.
3. Put the site in place, and reload:

   ```sh
   sudo cp /var/lib/mlab/config/nginx-mlab-home.conf /etc/nginx/sites-available/mlab-home
   sudo ln -s ../sites-available/mlab-home /etc/nginx/sites-enabled/mlab-home
   sudo nginx -t && sudo systemctl reload nginx
   ```

The tunnel must hand `<domain>` to nginx; a `*.<domain>` entry doesn't cover it. To take the page down, remove the link,
give the name back to the other site and reload nginx.

## Shared files

ADR 0025. In the dashboard, "Dosyalar": admins upload a file and choose who may have it (anyone with the link, staff, admins)
and for how long. Links that need no sign-in are at `https://files.<domain>`, with the public side on; "okul içi" links work
on the school's network without the internet, on PCs that are in the domain. All files together may take 20 GB
(`MLAB_PCS_FILES_MAX_GB` in `deploy/.env`). They're in `/var/lib/mlab/pcs/shared` and **not in the backup**.

Don't share what holds passwords or people's data, such as a Windows USB image, password slips or student lists: a public
link can be passed on, and Cloudflare sees what goes through it.

## Other apps behind the sign-in

ADR 0028. For an app without accounts of its own, running on this server in its own containers. It listens on `127.0.0.1:<port>`
only, and takes the signed-in person from the header `X-MLab-User`.

1. In `deploy/.env`: `MLAB_APPS="print|3D Print|3100|/api/hook/|printer"` (name, title in the menu, port, paths that need no
   sign-in, icon on the start page; `;` between apps). For students too (ADR 0038), add `|inside` (at the school's address
   only) or `|everywhere` at the end. Then run `bootstrap.sh`.
2. With the public side on, put the new nginx site in place (above, step 2). The tunnel must hand `<name>.<domain>` to nginx too.

The app is at `https://<name>.ad.<domain>:8444` in the school and `https://<name>.<domain>` outside, for teachers and lab
admins, and for students if you let them in: `X-MLab-Role` is `admin`, `teacher` or `student`. Its data isn't in our backup.
Its sign-out address is `/_mlab/signout`.

An app that needs the list of people (names, classes, and an ID that outlives a changed username) asks the registry:
`GET http://127.0.0.1:8450/api/directory/people` with `Authorization: Bearer <token>`. The token is in
`/var/lib/mlab/secrets/directory.token`; give it only to apps that need every student's name. The address is the server's
loopback, so the app's container needs `network_mode: host`. Never give an app `registry.token`: that one changes accounts.

## The sign-in page

ADR 0024. The page at `auth.<domain>` is ours, with Authelia behind it. If it ever misbehaves, Authelia's own page
is at the same address with `/?authelia=1`, and it comes up by itself while the PC server is down. After
changing Authelia's version, turn a second factor on, sign in with it and turn it off on a test server first, and do the same
with a passkey: our pages use its internal API.

A second factor is each person's own choice (ADR 0026), turned on and off in the dashboard under "Hesabım". For a lost
phone, someone who is both a PC admin and an account admin takes it off under "Sunucu işlemleri"; without one,
`mlab second-factor off <username>`. To require it: `MLAB_PCS_OIDC_MFA=admins` (or `everyone`) in `deploy/.env`, then
`bootstrap.sh`. Whoever has none yet adds it at the next sign-in.

Whoever ticks "Bu cihazda oturumum açık kalsın" stays signed in on that device for `MLAB_PCS_KEEP_DAYS` days after its last use
(ADR 0039), without a password or a code; the others for a working day. For a lost device, its owner takes it off the list in
"Hesabım", or an admin ends the sessions under "Sunucu işlemleri". `mlab second-factor off` takes someone's passkeys off too.

## Moving to a new machine

On the new machine, with the same `deploy/.env` and the backup disk attached:

```sh
sudo deploy/bootstrap.sh restore --format-homes /dev/disk/by-id/<the homes disk>
```

This puts back `/var/lib/mlab` and the home folders, unpacks the domain under its old name and
sets the folders' quotas again. The PCs keep their domain membership. If the new machine's address
differs, change `MLAB_SERVER_IP` first, and afterwards run `join-pc.ps1` on each PC again (ADR 0015). If the restore stops partway, fix the cause
and run the same command again: it carries on.

With `MLAB_STATE_DEVICE`, add `--format-state <its volume>` to the restore.

If only the system disk died and the data volumes are intact, there's nothing to restore: install
Ubuntu on a new disk, get this checkout and the saved `deploy/.env`, and run `sudo deploy/bootstrap.sh`
without the `--format` options.

A PC that changed its machine password (every 30 days) after the last backup can't sign anyone in
until an admin runs `Test-ComputerSecureChannel -Repair -Credential MLAB\<admin>` on it.

## Where things are

| Path | Holds |
| --- | --- |
| `/var/lib/mlab/secrets/` | passwords, the internal CA and certificates, Authelia's keys: never copy them elsewhere |
| `/var/lib/mlab/config/` | each service's settings, written by the script from `.env`: edit `.env`, not these |
| `/var/lib/mlab/{samba,registry,pcs,authelia}/` | each service's data |
| `/srv/mlab/homes/` | the home folders (XFS, project quotas) |
| `/etc/systemd/system/docker.service.d/mlab-storage.conf` | keeps Docker off while a data volume is missing |
| `/etc/mlab/firewall.nft` | the firewall, loaded by `mlab-firewall.service` |

## Files here

| Path | |
| --- | --- |
| `bootstrap.sh`, `lib/` | the script, one file per step |
| `make-volumes.sh` | divides a big disk or RAID array into the two data volumes (ADR 0021) |
| `mlab` | the admin command, linked to `/usr/local/sbin/mlab` |
| `compose.yml` | the containers |
| `images/` | their Dockerfiles; `images/dc/domain.py` keeps the domain's OUs, groups, accounts and GPOs in shape |
| `gpo/` | the GPOs, as code |
| `pc/join.cmd`, `pc/join-pc.ps1` | put a school PC on the domain (ADR 0015) |
| `pc/leave.cmd`, `pc/leave-pc.ps1` | take it off again |
| `web/` | the proxy at the sign-in address: our page in front of Authelia (ADR 0024) |
| `nginx/` | the site for the dashboard from outside the school (`MLAB_PUBLIC_WEB`, ADR 0022), and the start page's (`MLAB_HOME`, ADR 0037) |
| `authelia/` | Authelia's own page's text, and the logo of both sign-in pages (`MLAB_LOGO` puts the school's logo there instead) |
