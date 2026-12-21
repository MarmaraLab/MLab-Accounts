# mlab-teacher

The teacher program (ADR 0014): the dashboard in a Windows window of its own, which can open stock
Veyon's remote-control window for a PC from the live view ("Veyon'da kontrol et"). Veyon decides
which PCs that reaches: a teacher PC holds its own room's key only (ADR 0006). Where Veyon Master
is installed (teacher PCs), Ekranlar also gets a "Veyon Master" button that starts it, for what the
dashboard can't do, such as screen broadcast (0.3.0, ADR 0016).

| Path | What |
| --- | --- |
| `src/MLab.Teacher.Core/` | Settings, which pages may open, the messages from the dashboard, starting veyon-cli, the log. No Windows APIs. |
| `src/MLab.Teacher/` | The window: Windows Forms and WebView2. |
| `tests/MLab.Teacher.Tests/` | Tests of the core; they run on Linux. |

## Build and test

```sh
DOTNET_ROLL_FORWARD=Major dotnet test tests/MLab.Teacher.Tests   # on Linux, with only a newer runtime
dotnet publish src/MLab.Teacher -c Release -o dist               # dist/mlab-teacher-<version>.exe, self-contained
```

The version in the file name is what the server reads (`MLAB_PCS_TEACHER_APP`); a build on Linux
can't stamp it into the exe. Raise `<Version>` in `Directory.Build.props` for each release.

## Server address

`--server`, then `MLAB_SERVER_URL`, then the agent's address (Group Policy, then the agent's
registry key). On a PC without the agent, the first start asks for it, filled in from where the
program was downloaded if that was the dashboard's "Programı indir"; the answer is kept in
`%LOCALAPPDATA%\MLab\Teacher\server.txt` and asked again when it stops answering.

## Install

The agent installs it on teacher PCs (ADR 0014). By hand, from an administrator prompt:

```
mlab-teacher-0.1.0.exe install     & rem C:\Program Files\MLab\Teacher, Start menu and desktop shortcuts, uninstall entry
"C:\Program Files\MLab\Teacher\mlab-teacher.exe" uninstall
```

Both write nothing on screen: the exit code says how it went (0 done, 740 not an administrator, 1
failed).

## Run

```
mlab-teacher.exe [--server https://pcs.ad.example.org:8443] [--veyon-cli PATH] [--devtools]
```

- Without `--server` (or `MLAB_SERVER_URL`), it uses the address the agent was installed with, so
  on a PC with the agent it needs nothing.
- It needs WebView2, which Windows 11 has.
- Its data (the dashboard's cookies) and log are in `%LOCALAPPDATA%\MLab\Teacher`.

## Testing it remotely

A window started over SSH has no desktop to draw on, and WebView2 never loads. To run it in the
signed-in user's session, register a scheduled task with an interactive logon. Tasks don't start
on battery power by default (they wait in "Queued"), so allow that:

```powershell
$action = New-ScheduledTaskAction -Execute powershell.exe -Argument '-File C:\path\start.ps1'
$principal = New-ScheduledTaskPrincipal -UserId 'DOMAIN\user' -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName MLabTeacherTest -Action $action -Principal $principal -Settings $settings
Start-ScheduledTask MLabTeacherTest
```

`start.ps1` sets `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--remote-debugging-port=9333
--auth-server-allowlist=<server host>` before starting the program, so that Playwright's
`connect_over_cdp` can drive it through an SSH tunnel. Delete the task, and the user's
`%LOCALAPPDATA%\MLab\Teacher`, afterwards.
