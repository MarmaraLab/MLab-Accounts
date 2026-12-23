# Runs once on a PC installed from the MLab USB stick (ADR 0019), at the administrator's first
# sign-in: Wi-Fi, the PC's name, and a desktop shortcut that joins the domain later.
$ErrorActionPreference = 'Stop'
trap { Write-Host "error: $_" -ForegroundColor Red; Read-Host 'Press Enter to close' | Out-Null; exit 1 }
$kit = 'C:\MLab'
New-Item -ItemType Directory -Force $kit | Out-Null
Start-Transcript -Path (Join-Path $kit 'first-logon.log') -Append | Out-Null
function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Note([string] $text) { Write-Host "    $text" }

# Only administrators: what's here runs elevated later.
& icacls.exe $kit /inheritance:r /grant '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' | Out-Null

# First, before anything can stop this script. Setup keeps an untouched copy of the answer file, with
# the administrator's password, where every user can read it, and signs in by itself once more than asked.
Step 'Removing the password Setup left behind'
$answers = 'C:\Windows\Panther', 'C:\Windows.old' | Where-Object { Test-Path $_ } |
    ForEach-Object { Get-ChildItem $_ -Recurse -Force -File -Filter '*unattend*.xml' -ErrorAction SilentlyContinue }
$answers | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
$winlogon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
Set-ItemProperty $winlogon AutoAdminLogon '0'
Remove-ItemProperty $winlogon AutoLogonCount, DefaultPassword -ErrorAction SilentlyContinue

$wifi = Join-Path $PSScriptRoot 'wifi.xml'
if (Test-Path $wifi) {
    Step 'Wi-Fi'
    Start-Service WlanSvc -ErrorAction SilentlyContinue
    & netsh.exe wlan add profile "filename=$wifi" user=all
    if ($LASTEXITCODE -ne 0) { Note 'Windows did not take the Wi-Fi profile: connect by hand.' }
}

Step 'Files for joining the domain'
foreach ($file in 'join-pc.ps1', 'join.ps1', 'mlab-agent.exe', 'kit.json') {
    $from = Join-Path $PSScriptRoot $file
    if (Test-Path $from) { Copy-Item $from $kit -Force }
}
# Plugged in, a lab PC doesn't sleep: an asleep PC can't be reached or updated.
& powercfg.exe /change standby-timeout-ac 0

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'MLab - Join.lnk'))
$link.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$link.Arguments = '-NoProfile -ExecutionPolicy Bypass -File C:\MLab\join.ps1'
$link.Save()
# "Run as administrator", which the shortcut object has no setting for: without it the script can't
# be read, since only administrators may open C:\MLab.
$bytes = [IO.File]::ReadAllBytes($link.FullName)
$bytes[0x15] = $bytes[0x15] -bor 0x20
[IO.File]::WriteAllBytes($link.FullName, $bytes)

Step "This PC's name"
Note "Serial number: $((Get-CimInstance Win32_BIOS).SerialNumber)"
do {
    $name = (Read-Host '    Name, such as LAB1-PC07').Trim().ToUpperInvariant()
    # NetBIOS: 15 characters, and not digits alone.
    $good = $name -match '^[A-Z0-9]([A-Z0-9-]{0,13}[A-Z0-9])?$' -and $name -notmatch '^\d+$'
    if (-not $good) { Note 'Up to 15 letters (no Turkish ones), digits and hyphens.' }
} until ($good)
if ($name -ne $env:COMPUTERNAME) { Rename-Computer -NewName $name -Force -WarningAction SilentlyContinue }
Note "$name, after the restart."

Stop-Transcript | Out-Null
Write-Host ''
Write-Host 'Done. Take the USB stick out and press Enter: the PC restarts.' -ForegroundColor Green
Write-Host 'Then let Windows Update finish, and run "MLab - Join" on the desktop.' -ForegroundColor Green
Read-Host | Out-Null
Restart-Computer -Force
