# Runs once on a PC installed from the MLab USB stick (ADR 0019), at the administrator's first
# sign-in: the PC's name, the Wi-Fi (from the next start), and a desktop shortcut that joins the domain later. Setup has copied
# it to C:\MLab with the rest of the kit, so the stick can be gone by now (ADR 0020).
$ErrorActionPreference = 'Stop'
trap { Write-Host "error: $_" -ForegroundColor Red; Read-Host 'Press Enter to close' | Out-Null; exit 1 }
$kit = $PSScriptRoot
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

Step 'Settings and the shortcut'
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
$serial = (Get-CimInstance Win32_BIOS).SerialNumber
Note "Serial number: $serial"
$name = $null
$list = Join-Path $kit 'pcs.txt'
if (Test-Path $list) {
    $plain = $serial.ToUpperInvariant() -replace '[^A-Z0-9]'
    $name = Get-Content $list | ForEach-Object { , ($_ -split ' ') } | Where-Object { $plain -and $_[0] -eq $plain } |
        ForEach-Object { $_[1] } | Select-Object -First 1
    if (-not $name) { Note 'Not on the list of PCs.' }
    Remove-Item $list
}
while (-not $name) {
    $typed = (Read-Host '    Name, such as LAB1-PC07').Trim().ToUpperInvariant()
    # NetBIOS: 15 characters, and not digits alone.
    if ($typed -match '^[A-Z0-9]([A-Z0-9-]{0,13}[A-Z0-9])?$' -and $typed -notmatch '^\d+$') { $name = $typed }
    else { Note 'Up to 15 letters (no Turkish ones), digits and hyphens.' }
}
if ($name -ne $env:COMPUTERNAME) { Rename-Computer -NewName $name -Force -WarningAction SilentlyContinue }
Note "$name, after the restart."

# Not before the restart: until then the PC would be on the school's network under its temporary name.
if (Test-Path (Join-Path $kit 'wifi.xml')) {
    Step 'Wi-Fi'
    $run = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -ExecutionPolicy Bypass -File $kit\wifi.ps1 -Name $name"
    $limits = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'MLab Wi-Fi' -Action $run -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -User 'S-1-5-18' -RunLevel Highest -Settings $limits -Force | Out-Null
    Note 'It connects by itself after the restart.'
}

Stop-Transcript | Out-Null
Write-Host ''
Write-Host 'Done. The PC restarts in 15 seconds. If the USB stick is still in, take it out.' -ForegroundColor Green
Write-Host 'Then let Windows Update finish, and run "MLab - Join" on the desktop.' -ForegroundColor Green
Start-Sleep 15
Restart-Computer -Force
