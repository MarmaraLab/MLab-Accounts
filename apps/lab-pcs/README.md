# Lab PCs

Management of the Windows 11 Pro lab PCs (ADR 0006). Veyon handles room control and screen
monitoring. Our agent handles the rest:
- **Profile wipe:** at startup and after each logoff, deletes the profiles of domain accounts that
  aren't signed in, and the offline account's profile.
- **Shared-folder cleanup:** closes the top level of `C:\`, `ProgramData` and `Public` to
  students. After each wipe, it deletes what students own wherever they can still write, and their
  scheduled tasks.
- **Offline classroom unlock (ADR 0005):** when the DC has been unreachable for 2 minutes, enables
  a shared local account. Its password is `Lab` plus a TOTP code with a 10-minute step.
- **Clock:** asks Windows to sync with the DC whenever the DC answers after start or an outage.
  Windows tries once at boot, usually before the Wi-Fi is up, and then waits 15 minutes.
- **Wi-Fi lock:**
  - an all-user profile for the school network, with MAC randomization off
  - a WLAN filter that allows only that network
  - a watchdog that turns the radio back on and reconnects

  The filter is applied only after the PC has been seen on an allowed network, so a wrong network
  name can't cut a PC off.
- **Veyon configuration:** applies the config and teacher keys sent by the server. The server's
  keys are the whole set, so a key it drops is removed from every PC.
- **Wallpaper:** downloads the school wallpaper set on the server and keeps it where the lab PC
  GPO's wallpaper policy points (`C:\ProgramData\MLab\Wallpaper\wallpaper.jpg`). Without one,
  it puts Windows' default image there.
- **Status:** reports sessions, Wi-Fi state and events to the server every 30 s.

| Path      | What                                                                            |
| --------- | ------------------------------------------------------------------------------- |
| `agent/`  | `mlab-agent`, a C#/.NET 10 Windows service. `MLab.Agent.Core` holds the logic and runs anywhere. `MLab.Agent` is the Windows side. |
| `server/` | `mlab-pcs`, the Python server agents check in with: rooms and offline secrets, PC status, events, commands. |

## Status

- **Agent:** unit-tested on Linux, including contract tests against the server's JSON.
  - **Tested on Windows 11 Pro (2026-12-13):** Kerberos check-in, profile wipe, the full
    offline-unlock cycle, the Wi-Fi lock, restarts, the shared-folder cleanup, the clock sync
    at boot, the Veyon config and key import, and the wallpaper. Results are in
    `spikes/samba-ad-trial/README.md`.
- **Server:** written and tested. Its Kerberos check-in was checked against the trial DC with a
  real computer ticket (see `spikes/samba-ad-trial/README.md`).

## Build and test

```sh
(cd server && uv sync && uv run pytest)           # server, synthetic data
cd agent
dotnet test                                        # core logic, synthetic data, runs on Linux
dotnet publish src/MLab.Agent -c Release -o dist   # dist/mlab-agent.exe, self-contained win-x64
```

## Install on a PC

From an administrator prompt (or a GPO startup script, since `install` is idempotent):

```bat
mlab-agent.exe install --server https://pcs.ad.example.org
mlab-agent.exe status
mlab-agent.exe code        & rem this room's current offline code
mlab-agent.exe sweep       & rem what the shared-folder cleanup would delete; deletes nothing
mlab-agent.exe uninstall   & rem also lifts the Wi-Fi filter, disables the offline account
                           & rem and reopens the closed folders
```

A GPO can set the server URL instead, at `HKLM\SOFTWARE\Policies\MLab\Agent\ServerUrl`. State is
kept in `C:\ProgramData\MLab\Agent`, readable only by SYSTEM and Administrators, and encrypted with
machine-scope DPAPI. Logs go to the Windows Application event log under the source `MLabAgent`.
