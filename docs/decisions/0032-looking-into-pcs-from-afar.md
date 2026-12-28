# 0032: Looking into PCs from afar

- Status: Accepted
- Date: 2026-12-28

## Context

- A lab PC dropped off the Wi-Fi while a student was signing in. The server only saw that it stopped checking in. Why it
  did is in Windows' own logs on the PC, and reading them needed someone at the keyboard.
- The dashboard has fixed actions (ADR 0016) and Veyon shows screens, but neither runs a command on a PC. Windows' own ways,
  WinRM and its OpenSSH service, stand open on every PC all the time, to the whole network.
- A PC that goes to sleep looks the same as one that lost its connection, and can't be reached at all.
- Whoever can run commands as SYSTEM on every PC can read and change anything there, students' sessions included. This is
  the most powerful thing the dashboard would have.

## Decision

- **The agent reports what Windows knows** (0.15.0), as events of the PC: Wi-Fi connected, dropped or refused, with the reason
  Windows gives; sleep and waking; and, once it's back, that it had lost the server, for how long, and whether the Wi-Fi was up
  meanwhile. They're read from Windows' logs, so drops from up to three days before the agent came are told too. No user's name
  is in them. Always on.
- **Commands and SSH are off** unless the server has `MLAB_REMOTE=true`. While it's off, the server hands none out and the
  agents refuse them.
- **Only lab admins who signed in with a second factor** may use them, in Bilgisayarlar > a PC > Uzaktan. A Windows sign-in or
  a password alone isn't enough, wherever `MLAB_PCS_OIDC_MFA` stands. On the server itself, `mlab pcs run` and `mlab pcs ssh`
  do the same for whoever has root there.
- **A command** is PowerShell, run by the agent as SYSTEM, one at a time, stopped at its time limit (at most 30 minutes) with
  everything it started. It goes out with the PC's next check-in, since the server can't connect to PCs: at most 30 seconds,
  then 5 while someone is working on that PC. It's handed out once, so a lost connection may mean it never ran, not that it ran
  twice. One that isn't picked up within 10 minutes never runs.
- **SSH** is opened on one PC for a chosen time (at most 8 hours) and one public key. The agent runs Microsoft's OpenSSH
  itself, on port 2222, with a new host key and a temporary local administrator, `mlab-ssh`. Windows' firewall lets only the
  server's address in, so the way there is through the server. The agent closes it by its own clock, also without the server,
  and when it stops, and after a crash at its next start. Closing deletes the account, its profile and the keys. The dashboard
  shows the host key, to check the PC by.
- **OpenSSH comes from the server**: `bootstrap.sh` downloads one pinned version and checks its SHA-256, and the agent checks it
  again. Nothing of it is on a PC before the first use.
- **Everything is recorded** in Değişiklikler before it's sent: who, which PC, and the start of the command. Commands and their
  output are kept 30 days.
- **PCs that are plugged in stay awake**, on by default (`MLAB_PCS_KEEP_AWAKE`). Their screens still turn off, and closing a
  laptop's lid or its power button still puts it to sleep.

## Consequences

- An admin's session with a second factor is now worth every PC. Keep the PC admins few, and lock the screen.
- What's done inside an SSH session isn't recorded, only that it was opened, for how long and by whom.
- A command's output can hold personal data. It stays in the server's database, and its backups, for its 30 days.
- A command can cut the PC off the network or break Windows. There is no undo.
- OpenSSH for Windows is released as a "preview" on GitHub. A new version means changing the pin in `deploy/lib/pcfiles.sh`.
- PCs left on use more power than sleeping ones.
- A PC that's off the network can't be reached by either. The events are what's left to read when it's back.
