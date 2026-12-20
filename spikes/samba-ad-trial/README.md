# Samba AD + Authelia trial

Spike for ADR 0002 after lab PCs (Windows 11 Pro) and personal network drives came into scope.
The Samba AD DC is built from Ubuntu 26.04 LTS packages (Samba 4.23.6). Authelia is 4.39.28. Each
is capped at 1 CPU. All services use host networking, so LAN clients reach the DC at `DC_IP`
the way they would reach a natively installed DC.

```sh
./setup.sh                                  # .env + secrets/ (gitignored): passwords, trial CA, DC cert, OIDC key
docker compose up -d --build --wait
docker compose run --rm -v "$OUT":/out tester python /work/trial.py provision "$ADMIN_PW" /out/ad-slips.csv
./homes.sh "$OUT/ad-slips.csv"              # H: folders + SMB tests as a student
./quotas.sh 1g 1409=100m                    # per-student quotas: default, then overrides
```

The DC container is **privileged** (trial only). It loop-mounts a `HOMES_IMG_SIZE` (default
2G) XFS image from the `samba-homes` volume at `/srv/users`, standing in for a real home-folder
partition.

The domain is `AD.MLAB.TEST` (NetBIOS `MLAB`); the DC is `dc1.ad.mlab.test`. Students come from
`../idp-trial/fixtures/students.csv`.

## Results (2026-12-11)

| Check | Result |
| --- | --- |
| Registry creates 30 students over LDAPS | **0.8 s**, no failures. Slip password, "must change at next logon", `employeeID`, `department`, `H:` home drive and class group all set in one LDAP add. |
| Slip format `kalem-deniz-47` vs AD default complexity | Accepted (lowercase + digit + symbol is 3 of the 4 categories) |
| Bare student number as username (`1409`) | OK |
| Turkish names | `displayName "Ayşe Nur Yılmaz"` round-trips |
| Per-student `H:` folders with private ACLs | 30 folders in 9.6 s (done over SMB, as the registry would) |
| First use of slip password over SMB | `NT_STATUS_PASSWORD_MUST_CHANGE` |
| Password change, then own folder | Write and list OK |
| Another student's folder / listing the share root | `ACCESS_DENIED` / `ACCESS_DENIED` |
| Web app login via Authelia (OIDC code + PKCE) | Works. Plain claims: `name`, `preferred_username "1409"`, `groups ["class-9-A"]`, `student_number "1409"`, `class "9-A"`. No decode helper needed. |
| 28 simultaneous logins via Authelia | **0.96 s** in total |
| RAM after tests | DC ~227 MiB, Authelia ~80 MiB (**~307 MiB** in total) |
| Windows 11 Pro domain join | **Joined** (`Add-Computer`, computer account created) |
| Windows logon as student `MLAB\663` with the slip password | Forced to change it at the logon screen. The change went to the DC over Kerberos `kpasswd`. |
| `H:` drive at Windows logon | Mapped automatically (SMB 3.1.1, signed). A file saved in Explorer arrived in `/srv/users/663`, owned by `MLAB\663`. |
| Group Policy | Computer boot policy and user logon policy (1 s) processed against the DC |
| RAM after the Windows logon | DC ~244 MiB, Authelia ~46 MiB |

## Problems found and fixed

- **Samba's auto-generated TLS cert has a negative serial**, which Go clients (Authelia) reject.
  Fix: issue the DC a proper certificate from a CA (`setup.sh` makes a trial CA). Production needs
  this anyway.
- **IPv6 broke the domain join.** Windows asked the router's IPv6 DNS server first, got
  "name does not exist" for the AD zone, and gave up. The DC had also published an IPv6 (AAAA)
  record that the host firewall didn't allow. Fixes: bind the DC to its IPv4 address only, and
  make AD-zone lookups go to the DC. In the trial that's a Windows NRPT rule for `ad.mlab.test`;
  at school it should be the DC as the DNS server for both IPv4 and IPv6, or the same NRPT rule
  in the image. **Lab PC DNS must be designed with IPv6 in mind.**
- `docker compose exec` swallows a shell loop's stdin. Use `</dev/null`.
- Python's `csv` writes CRLF by default. It broke password parsing here, as it did class
  matching in the earlier trial.

## Windows-side behaviour to expect

- After the join, the sign-in screen defaults to the domain. Local accounts need `.\name`, and
  `MLAB/663` (forward slash) fails with "network path not found".
- PIN / Windows Hello sign-in is off by default on domain-joined PCs.
- The network switches to the **DomainAuthenticated** firewall profile. Inbound rules created for
  Private/Public (e.g. OpenSSH) stop applying, so management tools must allow the Domain profile.
- PCs register their own DNS names in the AD zone only if the DC is their DNS server. That is
  needed for tools that find PCs by name (screen monitoring, management).

## Group Policy from the command line (tested 2026-12-11)

The policy is kept as code in `gpo/lab-pc-signin.json` and applied with `samba-tool` alone, with
no Windows admin tools:

```sh
samba-tool ou create "OU=LabPCs,OU=MLab"
samba-tool computer move <PC-NAME> "OU=LabPCs,OU=MLab,DC=ad,DC=mlab,DC=test"
samba-tool gpo create "MLab Lab PC sign-in"        # prints the GPO GUID
samba-tool gpo load <GUID> < gpo/lab-pc-signin.json
samba-tool gpo setlink "OU=LabPCs,OU=MLab,DC=ad,DC=mlab,DC=test" <GUID>
```

After `gpupdate`, the laptop listed "MLab Lab PC sign-in" among its applied GPOs, its DN was in
`OU=LabPCs`, and both registry values were set. `samba-tool gpo` needs the DC to resolve through
its own DNS (`nameserver 127.0.0.1`); the entrypoint now does that.

### Admins, folder redirection and time (2026-12-13)

**Admins skip the lockdown.** Loopback processing applies the lockdown GPO's user setting
(Quick Settings removed) to everyone who signs in on a lab PC. Denying Domain Admins the "Apply
Group Policy" right takes them out. Machine settings are unaffected: those are checked against
the computer.

```sh
samba-tool dsacl set -H /var/lib/samba/private/sam.ldb \
  --objectdn="CN={<GUID>},CN=Policies,CN=System,DC=ad,DC=mlab,DC=test" \
  --sddl="(OD;;CR;edacfd8f-ffb3-11d1-b41d-00a0c968f939;;DA)"   # deny Apply Group Policy
```

**Desktop and Documents go to `H:`.** The "MLab Lab PC folders" GPO, linked to `OU=LabPCs`:
- [`gpo/fdeploy1.ini`](gpo/fdeploy1.ini) redirects both folders to the student's home folder
  (`Flags=1000`: redirect to the full path; no moving, since profiles start empty; no special
  ACL, so the folders inherit the home folder's). There is no `samba-tool` command for folder
  redirection, so the file is written into SYSVOL by hand, as UTF-16 like Windows' own editor:
  - to `Policies/{<GUID>}/User/Documents & Settings/fdeploy1.ini`;
  - the GPO's `gPCUserExtensionNames` gets the Folder Redirection extension
    `[{25537BA6-77A8-11D2-9B6C-0000F8080861}{88E729D6-BDC1-11D1-BD2A-00C04FB9603F}]`;
  - the user half of `versionNumber` and of `GPT.INI`'s version is raised (65536 per step);
  - `samba-tool ntacl sysvolreset` fixes the new files' permissions.
- **The `users` share has `csc policy = disable`** (`samba/entrypoint.sh`), so PCs don't cache
  it. Without it, Windows kept an Offline Files copy of the redirected folders under
  `C:\Windows\CSC`, outside the profile, where the wipe doesn't reach. The Group Policy that
  turns Offline Files off (`NetCache\Enabled=0`) didn't stop that, even after two restarts, so
  it was dropped.
- Domain Admins are denied it too: admins have no home folder here.
- Pitfall: after `samba-tool gpo remove` took out the GPO's last machine setting, it left
  `gPCMachineExtensionNames: []`. Windows then failed to download any machine policy ("Downloaded
  policies with error", event 7257), the lockdown GPO's included. Deleting the attribute fixed it.
- Every sign-in on a lab PC is a first sign-in, since profiles are wiped. Windows always applies
  policy synchronously then, which folder redirection needs.

**Signed time.** The DC container runs chrony with `ntpsigndsocket`, so Samba signs its replies
(`samba/entrypoint.sh`). chronyd serves the host's clock and leaves it alone (`-x`).

| Tested | Result |
| --- | --- |
| Laptop's time source before | `Local CMOS Clock`, not synchronized, 53.6 s fast; the DC didn't answer on port 123 |
| After chrony on the DC | `w32tm /resync /rediscover` made `dc1.ad.mlab.test` the source at once (stratum 11). Windows started slewing about 5 minutes later, at about 0.18 s per second. |
| After a restart | Windows looked for the DC at boot before the Wi-Fi was up, failed, and set a 15-minute retry. Agent 0.3.1 asks for a sync when the DC first answers: the laptop synced 55 s after boot. |

| Tested on the laptop | Result |
| --- | --- |
| `MLAB\Administrator` signs in | All three MLab GPOs filtered out for the user (event 5313); the machine settings still apply. |
| `DisableControlCenter=1` set machine-wide (`HKLM`), local standard user signs in | Quick Settings still opens. Windows defines the setting as user policy only, so it never reads `HKLM`. Value removed. |
| `MLAB\25-9001` signs in | Desktop and Documents redirected to `\\dc1.ad.mlab.test\users\25-9001\…` (event 501). |
| Saves `test.txt` on the Desktop, signs out, signs in again | The profile was wiped at sign-out; the file was on the server and back on the Desktop. |
| Offline Files cache, before `csc policy = disable` | `test.txt` and the rest of the Desktop cached under `C:\Windows\CSC`, with `NetCache\Enabled=0` applied. |
| The same, after it, with the cache reset (`CSC\Parameters\FormatDatabase=1`, restart) | Nothing cached during the session. |

## Registry on the trial (2026-12-11)

`registry/` (ADR 0004) now manages students here, with `{yy}-{number}` accounts in `OU=Students`.
It owns the `class-*` groups. The bare-number accounts created by `trial.py` (`1409`, `663`, ...)
are left as legacy test accounts outside the class groups.

## mlab-pcs check-in over Kerberos (2026-12-13)

- **Setup:** the service account `mlab-pcs-svc` (random password, no expiry) holds the SPN
  `HTTP/pcs.ad.mlab.test`. To export its keytab again:
  `samba-tool domain exportkeytab pcs.keytab --principal=HTTP/pcs.ad.mlab.test`.
- **Test:** done from Linux, without Windows. A test computer, `TESTPC01$` (since deleted), got a
  ticket with `kinit -k`. `curl --negotiate` then checked in with `mlab-pcs serve`, which used a
  TLS certificate from the trial CA.
- **Result:**
  - Without a ticket: 401 `Negotiate`.
  - With the computer's ticket: 200, the room's config, and a mutual-authentication token.
  - A second check-in got only the queued maintenance command. The config was already current.
- **Pitfalls:**
  - `samba-tool computer create` makes an account with no keys. Set a password before exporting
    a keytab.
  - In MIT `krb5.conf`, a realm's `{ kdc = ... }` block must span several lines.
- **DNS:** `pcs.ad.mlab.test` is an A record for the DC host. It was added with
  `samba-tool dns add localhost ad.mlab.test pcs A <ip> -P`.

## mlab-agent on the Windows laptop (2026-12-13)

**Setup:**
- The server ran from this machine: `mlab-pcs serve`, with a certificate from the trial CA. The CA
  was imported into the laptop's `LocalMachine\Root`.
- The agent was installed with `mlab-agent install --server https://pcs.ad.mlab.test:8443`.
- Round 1 sent no Wi-Fi settings. Round 2, below, tested the Wi-Fi lock.

| Tested | Result |
| --- | --- |
| Check-in with Kerberos as the computer account (LocalSystem, Negotiate) | Works. Each check-in is a 401 challenge, then a 200. |
| Status: signed-in user, Wi-Fi, agent version | Works |
| Profile wipe at the first config | Deleted the 2 trial-student profiles. Kept the local accounts and leftover local profiles. |
| DC stopped: `ogrenci` opens with the room code | Opened about 2½ min later (120 s plus probes). The password is `Lab` + code. |
| Code rotation; server and PC agree | Works. The old code is refused. |
| Real sign-in as `.\ogrenci` at the sign-in screen | Works |
| DC back during the session | The account stays open |
| Sign out | Within seconds: account disabled, password randomized, profile deleted |
| Events queued while the server was unreachable | Delivered once check-ins resumed |

**Findings:**
- **No domain time sync.** The laptop's time source was `Local CMOS Clock`, and it ran 51 s fast.
  - Cause: Windows members only accept *signed* NTP from a DC, and the trial has no NTP server
    using Samba's signing socket.
  - Production needs chrony with `ntpsigndsocket` next to Samba. Offline codes and Kerberos both
    depend on it.
- **The domain password policy doesn't reach local accounts.**
  - Samba creates the Default Domain Policy GPO empty. `gpresult` shows it as
    "Not Applied (Empty)".
  - The domain's rules (complexity on, minimum 7) live on the domain object, so they only cover
    domain accounts. The laptop's local policy stayed at length 0 with complexity off.
  - The `Lab` prefix is kept anyway (ADR 0005).
- **With the DC down, check-ins fail too.** The server's name is only in the DC's DNS.
  - In production the DC and the server share one host, so this mostly overlaps with a full outage.
  - Events wait in the agent's queue meanwhile.
- **Switch user is not sign out.** A *disconnected* `ogrenci` session keeps the account open, by
  design. Teachers should tell students to sign out.
- **SSH to the laptop slowed to about 10 s per connection** while the DC was down, probably from
  name lookups to it. Logons and the agent were unaffected.

### Round 2: Wi-Fi lock and lockdown GPO

The server sent the trial network's name and key. The lockdown GPO is
[`gpo/lab-pc-lockdown.json`](gpo/lab-pc-lockdown.json), linked to `OU=LabPCs` with loopback
processing.

| Tested | Result |
| --- | --- |
| Profile and WLAN filters from the server | Applied within 6 s. The filters allow the school network and deny every other infrastructure and ad-hoc network, so only the school network is listed. SSH over the Wi-Fi survived. |
| Radio off from Quick Settings (agent 0.1, 30 s poll) | Back after 5–7 s, and 18–19 s when the agent and Windows both acted |
| Radio off from Quick Settings (0.2, WLAN notifications) | Radio back on in about 0.8 s, connected about 4 s after; the rest is Windows reconnecting |
| `netsh wlan disconnect` | Reconnected in 0.8 s, and in 1.5 s just after a cold boot |
| Lockdown GPO, signed in as a trial student | Quick Settings gone (`DisableControlCenter`), the Wi-Fi and airplane-mode pages hidden in Settings, and no network button on the sign-in screen |

- On 24H2, `netsh wlan show networks` needs admin (location privacy).
- `DisableControlCenter` is user policy, so it doesn't reach local accounts such as `ogrenci`.
  Whether its HKLM form covers them is to test.

### Round 3: restarts (agent 0.2.1 and 0.2.2)

With the DC stopped and offline mode on, the laptop was restarted from SSH, once with an
`ogrenci` session open and a file on its desktop, and then several more times. Windows Update
installed during one restart and restarted a second time.

| Tested | Result |
| --- | --- |
| Profile wipe at shutdown, with an `ogrenci` session open | Windows signs sessions out first. The agent wiped the profile, file included, before power-off. |
| Agent start at boot (automatic, no longer delayed) | Running about 15 s after the kernel and 1.5 s after the sign-in screen appears |
| Offline account at shutdown, 0.2.1 | Stayed enabled until the agent's next start, which closed it about 5 s after the sign-in screen appeared |
| Offline account at shutdown, 0.2.2 | Closed 1 s after the restart began. Shutdown took no longer (12 s). |
| Wi-Fi watch after a cold boot | Works |

**Findings:**
- **Windows' shutdown notice comes too late to clean up in.**
  - `SERVICE_CONTROL_SHUTDOWN` reached the agent about 14 s after the restart began, at the moment
    the event log stopped.
  - First failure: the .NET event log provider threw ("The interface is unknown"), and that ended
    the agent's stop routine.
  - With logging fixed to never throw, disabling the account failed with `NERR_NotPrimary` ("only
    allowed on the primary domain controller"), because the services behind local account
    changes were stopping too.
  - Fix: the agent takes the *pre-shutdown* notice. Windows sends it first, while every service
    still runs, and waits for the services that take it. .NET's `ServiceBase` has no switch for
    it, so the agent sets the bit in its private accepted-controls field.
- **A service reports Stopped a moment before its process exits.** The installer's copy over the
  old exe failed once on that; it now retries for up to 10 s.
- **With the DC down but the network up, looking up the keep list takes about 12 s** to fail, which
  held up the agent's first step after an update. Until its first DC probe answers, the agent
  now uses the SIDs it cached.

### Round 4: shared folders (agent 0.3.0)

A survey of the laptop found 101 folders, out of 13,983, where a standard user can create files
or folders (see ADR 0006, "Shared folders"). Test leftovers were planted, each owned by the
trial student through `icacls /setowner`:
- folders and files at the top of `C:\`, in `ProgramData`, `Public\Documents` and `Windows\Temp`
- a hidden, read-only file
- a folder that shuts out SYSTEM and the admins
- a junction to a folder an admin owns, holding a canary file

| Tested | Result |
| --- | --- |
| `mlab-agent sweep` (dry run) | Walked 13,797 folders in 5.2 s (3.8 s once handle-based). Listed 60 entries and 13 tasks, all owned by trial accounts. |
| First real sweep | 60 deleted, 0 failed, 13 tasks removed, 5 s after the agent started. The planted items were gone, the junction too, and the canary was intact. |
| What else it found | What Windows and apps leave outside the profile for each account: AppX deployment logs in `Windows\Temp`, WER temp files, per-user recycle bins, Lenovo Power Manager files in `ProgramData`, and three OneDrive tasks per account |
| Closing | Students can no longer create at the top of `C:\`, `ProgramData` or `Public`. A basic-user token (`runas /trustlevel:0x20000`) was refused at `C:\` and `ProgramData`, could still create in `Windows\Temp`, and could create in both before the close. |
| Turning the cleanup off, and `uninstall` | All three folders' permissions came back identical to the saved originals |
| Turning it back on | Nothing changed until the next wipe, which closed and swept |
| Handle-based delete (second plant) | A student folder with a 300-level tree, a junction and a directory symlink to a canary, a folder shutting out SYSTEM, and a read-only hidden file: deleted, 0 failures, no ownership taken. The canary was intact. |
| A student's file behind an admin's junction | Its folder is closed to students; the junction sits in a writable folder. Neither the file nor the junction was touched. |
| A real session as the trial student | Creating a folder at the top of `C:\` was refused, and a file saved in `Public\Documents` was there until sign-out. At sign-out the profile was wiped, and 5 s later the sweep deleted 3 entries and 4 tasks with 0 failures. Nothing the student owned was left. |
| `OBJ_DONT_REPARSE` on 24H2 | A file opens by its direct NT path. The same file through a junction is refused with `STATUS_REPARSE_POINT_ENCOUNTERED`; without the flag, the junction is followed. |

**Findings:**
- **`SetFileSecurity` drops the auto-inherited flag** (the `AI` in `D:PAI`) unless the descriptor
  asks for it with `SE_DACL_AUTO_INHERIT_REQ`. Access was unaffected, but a restore must be exact;
  the agent now asks.
- **The first delete went by path, which a student could redirect.** Found by review before
  the commit, not by testing.
  - A student signed in during the sweep could swap a folder inside their leftovers for a junction
    to `System32`, between the sweep's listing and its delete.
  - The delete would follow it, and on "access denied" it took ownership of whatever it found.
    That is a delete-anything primitive for SYSTEM, a known route to full admin.
  - It now opens paths with `OBJ_DONT_REPARSE` and checks the owner again on the handle it deletes
    through. It works through handles from there on, and uses the backup and restore privileges
    instead of taking ownership.
- **A student can deny everyone, SYSTEM included, the right to read their folder's
  permissions.** Opening for backup gets past that.
- **A queued sweep could run with a stale list of who's signed in.** One that came due while the
  cleanup was off ran as soon as it was turned on, possibly during a student's session. It's now
  dropped, and turning the cleanup on waits for the next wipe.
- **Testing as a standard user from SSH is awkward.**
  - An S4U scheduled task with the "Limited" run level still got a full admin token for an admin
    account.
  - Registering an S4U task for a domain account over SSH was refused.
  - `Public` lets only INTERACTIVE, BATCH and SERVICE write, so checking it as a student took a
    real sign-in (in the table above).

### Round 5: Veyon and the wallpaper (agent 0.3.2 and 0.4.0, 2026-12-13)

**Veyon.** The laptop got the Veyon 4.11.7 service only (`veyon-…-win64-setup.exe /S /NoMaster`),
after checking the installer against the SHA-256 GitHub publishes and its Authenticode signature
(Veyon Solutions). The server's `MLAB_PCS_VEYON_CONFIG` is the laptop's own `veyon-cli config
export`, with `Core/InstallationID` removed (it's per install) and key-file authentication set.

Master ran on the Linux dev machine from Veyon's Ubuntu package in Docker
([`veyon-master/`](veyon-master/)), sharing the desktop through XWayland:

```sh
veyon-master/run.sh cli authkeys create teacher
veyon-master/run.sh cli authkeys export teacher/public /out/teacher.pem   # veyon-master/out/; copy to MLAB_PCS_VEYON_KEYS_DIR
veyon-master/run.sh cli networkobjects add location Trial                   # by hand until round 7
veyon-master/run.sh cli networkobjects add computer laptop <laptop address> "" Trial
veyon-master/run.sh                                                         # opens Master
```

| Tested | Result |
| --- | --- |
| Veyon's default config | `Authentication/Method` 0: logon authentication, a Windows password per PC. Key files are 1. |
| `"Method": 1` in the config the agent imports | Veyon left the method empty. Its own export writes `"1"`, a string; with that it took. |
| The agent applies a changed config | **Bug:** `authkeys import` refused the key that was already there ("One or more key files already exist"), so the agent never restarted Veyon. Agent 0.3.2 deletes the PC's public keys, then imports the server's set. |
| Master, room "Trial" ticked | The laptop's screen showed up, and a remote view opened. |

**Wallpaper.** The server's `MLAB_PCS_WALLPAPER` names a JPEG; the config carries its SHA-256; the
agent fetches the image from `GET /api/agent/wallpaper` with Kerberos. The lockdown GPO's user
part sets `Wallpaper` to `C:\ProgramData\MLab\Wallpaper\wallpaper.jpg` and `WallpaperStyle` to
`4` (crop to fit) ([`gpo/lab-pc-lockdown.json`](gpo/lab-pc-lockdown.json)).

| Tested | Result |
| --- | --- |
| Agent 0.4.0, no wallpaper on the server | Windows' `img0.jpg` put in place, byte for byte. Folder owned by Administrators; SYSTEM and Administrators full control, Users read. |
| Wallpaper set on the server | Fetched within a check-in (server log: 401, then 200 with the ticket); the hash matched. |
| File replaced on the server, no restart | The new image was on the laptop within a check-in. |
| `MLAB\25-9001` signs in | The school wallpaper is on the desktop, and Settings won't let them change it. |

### Round 6: Windows 11 Education and apps (agent 0.5.0, 2026-12-14)

The laptop was changed from Windows 11 Pro to **Education** (26H2, build 26300) with a product key.
The domain join, the agent and Veyon all carried on unchanged. Education is the Enterprise-class
edition; "Pro Education" is Pro with school defaults and has none of the following.

A fourth GPO, `gpo/lab-pc-education.json`, holds what only Education/Enterprise honours. It's
linked to `OU=LabPCs` and denied to Domain Admins like the others. `gpo create` failed with
`-H ldap://localhost` (an error looking up the DC); without `-H` it works, as in the first round.

| Setting | Result |
| ------- | ------ |
| `LockScreenImage` = the agent's wallpaper file, `LockScreenOverlaysDisabled` | The lock screen shows the school image, with no tips over it |
| `DisableAcrylicBackgroundOnLogon` | The same image, sharp, behind the sign-in box |
| `AllowTelemetry` = 0 | Diagnostic data off. Pro's minimum is "required" |
| `DisableWindowsConsumerFeatures`, `DisableSoftLanding`, `DisableWindowsSpotlightFeatures` (user) | Set. Microsoft's suggested apps and tips are off |
| `EnableFirstLogonAnimation` = 0, `DisableStatusMessages` | The "Hi" animation is gone; "Preparing Windows" still showed |
| Custom Logon: `HideFirstLogonAnimation`, `AnimationDisabled`, `UIVerbosityLevel` = 1 | After a restart, a first sign-in shows only the school image: no text at all |
| App-V `Enabled` | Not enough on its own: the client stayed disabled until `Enable-Appv` ran |

Custom Logon is an optional Windows feature (Enterprise/Education only). It must be on before its
values do anything, and they're read at boot:

```powershell
dism /online /enable-feature /featurename:Client-DeviceLockdown /featurename:Client-EmbeddedLogon /norestart
Enable-Appv   # only if App-V packages are used
```

This matters because the profile wipe makes every student sign-in a first sign-in. These two
steps were run by hand; the agent should run them on Education PCs. The Custom Logon values sit
outside the Policies keys, so the GPO leaves them in place if it's removed.

Apps (ADR 0007): the laptop reported its installed programs. `mlab-pcs apps add 7-zip --from
<laptop>` upgraded its 7-Zip 26.02 to 26.06 with the same exe installer it had come from, and
`apps add Notepad++.Notepad++` installed the MSI. Each finished about 5 s after the laptop's next
check-in. Details are in ADR 0007.

### Round 7: teacher PCs and the room list (agent 0.6.0, 2026-12-14)

Veyon Master's room list now comes from the server's rooms (ADR 0006, "Teacher PCs and the room
list"), so nobody adds PCs to Master by hand. The server's `MLAB_PCS_VEYON_MASTER_CONFIG` was a
copy of `apps/lab-pcs/server/veyon-master.example.json`.

| Tested | Result |
| --- | --- |
| `mlab-pcs role teacher <laptop>` | One check-in later: the room list (`veyon-cli networkobjects list` showed "lab-1" with the laptop), Turkish UI, Master settings and the disabled features. Offline account, profile wipe, shared-folder cleanup and Wi-Fi lock lifted. |
| `role lab` again, agent 0.6.0 before the fix | The Wi-Fi lock and cleanup came back, but **the room list stayed**, and so did Master's settings: `config import` merges. |
| `role lab` again, with the fix (`config clear` before each import) | The list was emptied and the Master settings and disabled features were gone. `Authentication/Method` was still `1`. Master in Docker still got past key authentication. |
| Master in Docker with `sync-rooms.sh` running, `mlab-pcs assign lab-1 FAKE-PC01` | The made-up PC was in Master's room list within 30 s, without a restart. |

The Docker Master has no agent, so [`veyon-master/sync-rooms.sh`](veyon-master/sync-rooms.sh) plays
its part: every 30 s it imports `mlab-pcs veyon-rooms` into Master's config.
[`run.sh`](veyon-master/run.sh) now keeps Master's per-user settings, including the ticked rooms,
in a third volume.

```sh
veyon-master/sync-rooms.sh <mlab-pcs .env>   # runs until stopped
```

### Round 8: the dashboard (ADR 0009, 2026-12-15)

Made-up staff accounts: `ogretmen1` in "MLab Teachers", `ogretmen2` in "Fen Ogretmenleri" (a group
inside "MLab Teachers"), and `bt-yonetici` in "MLab PC Admins". The server's keytab also holds
`mlab-pcs-svc`'s own principal, for LDAPS.

School PCs' browsers sign in to the dashboard with Windows only if the server is on their
allow-list. That's [`gpo/browser-sign-in.json`](gpo/browser-sign-in.json), linked to `OU=MLab`
so teacher PCs get it too. `gpo create` needs `-U Administrator` here:

```sh
samba-tool gpo create "MLab browser sign-in" -U Administrator
samba-tool gpo load <GUID> -U Administrator < gpo/browser-sign-in.json
samba-tool gpo setlink "OU=MLab,DC=ad,DC=mlab,DC=test" <GUID> -U Administrator
```

After `gpupdate /target:computer /force`, the laptop had `AuthServerAllowlist` for Edge and
Chrome, and Firefox's SPNEGO entry. The agent's browser DNS policies (ADR 0008) remove only their
own values, so the two don't clash.

### Round 9: password sign-in through Authelia (ADR 0012, 2026-12-20)

Authelia now listens on the LAN as `https://auth.ad.mlab.test:9091`, with a certificate from the
trial CA (`setup.sh` makes it), and has a second OIDC client, `mlab-dashboard`, for the PC server.
Other changes to `authelia/configuration.yml`:
- LDAPS is verified against the trial CA, mounted at `/certs`; `skip_verify` is gone.
- Groups are looked up with nesting, so a policy can name "MLab PC Admins" and
  "MLab Account Admins" and ask them for `two_factor`.
- "Remember me" is off, and 5 wrong passwords within 2 minutes block a user for 10 minutes.

The DC needs a DNS record for the new name:

```sh
samba-tool dns add 127.0.0.1 ad.mlab.test auth A "$DC_IP" -U Administrator
```

The PC server's `.env` names Authelia (`MLAB_PCS_OIDC_*`, see `apps/lab-pcs/server/.env.example`),
with `DASHBOARD_OIDC_SECRET` from this `.env` as its client secret.

Results, in headless Chrome without a Kerberos ticket:
- A teacher signed in with a password; signing out also ended Authelia's session.
- An admin was asked for a second factor. Registering an authenticator first needed a one-time
  code "by email". Staff have no email in AD, so it went to `/data/notification.txt` in the
  container. Then a QR code, then a code from the app; the admin was back in the dashboard.
- A student was refused, and Authelia's session ended with it, so the next try could name
  another account.
- Authelia's pages came up in Turkish from the browser's language.
- After several quick tries, Authelia stopped issuing one-time codes for about 8 minutes
  (`Rate Limit Exceeded`). `docker restart` clears it.

A second factor can be removed so the user enrols again:

```sh
docker compose exec authelia authelia storage user totp delete <user> --config /config/configuration.yml
```

### Round 10: screens in the dashboard through Veyon's WebAPI (ADR 0013, 2026-12-20)

[`veyon-master/webapi.sh`](veyon-master/webapi.sh) runs `veyon-cli webapi runserver` from the
same image as Master, on `127.0.0.1:11080` only. The PC server's trial `.env` names it, with the
trial teacher key's private half copied out of the `mlab-veyon-keys` volume into its gitignored
data folder.

What the WebAPI does, seen from `curl`:
- **Sign-in:** `POST /api/v1/authentication/<address>` with the key's name and PEM gives a
  connection UID. Sign-in to a PC that's off fails after 15 s (`408`, "Connection timed out");
  `GET /api/v1/hoststate/<address>` says `down` at once.
- **Pictures:** the first picture comes a moment after sign-in (`503`, "Framebuffer not yet
  available"). Then `GET /api/v1/framebuffer?format=jpeg&width=…` answers in 2–20 ms.
- **The lock:** a screen lock started with `PUT /api/v1/feature/<ScreenLock UID>` shows as
  active in the feature list about a second later.
- **Expiry:** an unknown or expired UID gives `401`, "Invalid connection".

In Chrome (headless), signed in as `ogretmen1` with a password: Ekranlar showed the laptop's
screen and `FAKE-PC01` as off, the live view played, and the lock and unlock worked.

Things learned on the way:
- **Chrome shows a part of an MJPEG stream only once the next part starts.** A stream that skips
  unchanged screens left the first picture invisible, so the server sends each new picture twice.
- **The WebAPI kept the memory of closed connections** (about 17 MB each) until it ran with
  `MALLOC_ARENA_MAX=2`; `webapi.sh` sets it.
- **The laptop at the Windows lock screen** looked the same while Veyon reported its lock on,
  probably because Windows' lock screen is a separate desktop that Veyon doesn't draw over. The
  lock is still to be seen on a signed-in session.

Measurements are in ADR 0013. The laptop shows the school's real logo on its lock screen, so
screenshots from this round stay out of the repository.

### Round 11: a Veyon key pair per room (ADR 0006, agent 0.9.0, 2026-12-20)

The PC server made a key pair for `lab-1` at start, and a second one for a throwaway room. Agent
0.9.0 on the laptop (a lab PC in `lab-1`) imported `room-lab-1/public` next to the trial's
`teacher/public`. Signing in through the WebAPI:
- with lab-1's private key: a picture came back;
- with the other room's key, under its own name or under `room-lab-1`: `401`, "Authentication
  failed".

With `MLAB_PCS_VEYON_KEY_GROUP=MLab Teachers` and the laptop made a teacher PC for a minute:
- the agent imported `room-lab-1/private` and dropped `room-lab-1/public`;
- `C:\ProgramData\Veyon\keys\private\room-lab-1\key` was readable by Administrators (full
  control) and MLab Teachers (read) only. Veyon also made MLab Teachers the file's owner, so a teacher
  could loosen its permissions; they can read the key anyway.
- Back as a lab PC, the private key folder was gone and the public key back.

Master picks the first private key the signed-in user can read (Veyon's source, `VeyonCore.cpp`),
or the one named by `VEYON_AUTH_KEY_NAME`. Master isn't installed on the laptop, so that part wasn't
run.

### Round 12: the teacher program (ADR 0014, 2026-12-20)

`mlab-teacher.exe` ran on the laptop in the signed-in session, started by a scheduled task (see
`apps/lab-pcs/teacher-app/README.md`: the task waited in "Queued" until battery starts were
allowed). Driven over WebView2's debugging port, it:
- opened the dashboard with Windows sign-in;
- answered the page's `hello` (Veyon present);
- showed Authelia's sign-in inside its window and came back to Ekranlar as `ogretmen1`;
- started `veyon-cli remoteaccess control <the laptop's address>` from the live view's button.

The laptop holds no private key as a lab PC, so Veyon's window didn't connect: that needs a second
Windows PC.

Then the agent installing them, with the server's `installers/` holding Veyon's official installer
(its SHA-256 matched the one GitHub lists for the release) and `mlab-teacher-0.1.0.exe`:
- as a lab PC, the laptop kept its Veyon 4.11.7.0;
- made a teacher PC, it installed Veyon with Master and then the program. Veyon's service came back
  with its keys;
- back as a lab PC, Veyon stayed as it was, and `mlab-teacher uninstall` removed the program's
  shortcuts and entry.

Veyon Master stays installed on the laptop.

## Per-student quotas (tested 2026-12-11)

Home folders sit on their own XFS filesystem mounted with `prjquota`. `quotas.sh` makes each
student folder an XFS project numbered by the user's RID, and sets a hard block limit: 1 GB by
default, 100 MB for 1409.

| Check | Result |
| --- | --- |
| Apply quotas to 30 folders | 0.3 s, 30 distinct project IDs; files inherit their folder's ID |
| `df` on a student folder | the student's limit (`100M` / `1.0G`), not the 2 GB filesystem |
| What SMB reports to clients | `102400 blocks of size 1024` for 1409, i.e. 100 MB. No `dfree command` needed: Samba's statvfs on the folder returns the project limit |
| Windows 11 maps `\\dc1.ad.mlab.test\users\1409` | Shows **100.0 MB total**. This is exactly what 1409's `H:` shows |
| smbclient uploads 150 MB as 1409 | `NT_STATUS_DISK_FULL` at 97 MB. smbd was fine; smbclient dropped its own connection |
| Windows writes 120 MB with flush to server | Stops at 99 MB: "There is not enough space on the disk." |
| Existing folders moved onto the new filesystem | `tar --xattrs --xattrs-include='*' --acls --numeric-owner` kept owners, POSIX ACLs and `security.NTACL` |

Pitfalls the registry must handle:
- **Run `xfs_quota` once per folder.** Within one run, `project -s -p <path>` adds the path to
  a list, and every later setup re-tags all listed paths. A single run for 30 students tagged
  all 30 folders with the last student's ID.
- `ldbsearch` returns `objectSid` before `sAMAccountName`. Pair attributes per record (reset on
  `dn:`), not by line order.
- Windows caches writes to the share. Without a flush, the quota error arrives when the file is
  closed, not on the write. Explorer checks free space before copying, so it refuses an
  over-quota copy upfront.
- In a container, a new loop device made by the kernel has no `/dev` node: `losetup -f` prints
  `/dev/loopN (lost)`. The entrypoint creates the node. Production uses a real partition and
  avoids this.

## Lab PC sign-in baseline (to set by GPO)

- **Assign a default domain for logon = `MLAB`.** Students type only `25-1409`. Windows already
  defaults "Other user" to the joined domain, but the policy makes it explicit.
- **Interactive logon: Don't display last signed-in.** On shared PCs, the next student must not
  see the previous student's username. The trial laptop currently shows the last user.
- Local accounts stay reachable as `.\name` for admins.

## Notes for the design

- First login must happen where a password change is possible: the Windows logon screen, or a
  change page we provide (still to build, ADR 0012). Authelia can't log in an account that is still flagged
  "must change", and password reset is disabled because students have no email.
- In production the registry should use a delegated service account limited to the student OUs,
  not Administrator.
- Windows Pro has no built-in reset-on-reboot (UWF is Education/Enterprise only). Reverted PCs
  also need machine-account password changes disabled by GPO.
