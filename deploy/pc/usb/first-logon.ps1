# Runs once on a PC installed from the MLab USB stick (ADR 0019), at the administrator's first
# sign-in: the PC's name and network address, and two desktop shortcuts, to connect the Wi-Fi and to
# join the domain. The Wi-Fi stays off until the first one (ADR 0023). Setup has copied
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

Step 'Settings and the shortcuts'
# Plugged in, a lab PC doesn't sleep: an asleep PC can't be reached or updated.
& powercfg.exe /change standby-timeout-ac 0

$shell = New-Object -ComObject WScript.Shell
foreach ($item in ('MLab - Connect', 'connect.ps1'), ('MLab - Join', 'join.ps1')) {
    $link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) "$($item[0]).lnk"))
    $link.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -File C:\MLab\$($item[1])"
    $link.Save()
    # "Run as administrator", which the shortcut object has no setting for: without it the script can't
    # be read, since only administrators may open C:\MLab.
    $bytes = [IO.File]::ReadAllBytes($link.FullName)
    $bytes[0x15] = $bytes[0x15] -bor 0x20
    [IO.File]::WriteAllBytes($link.FullName, $bytes)
}

Step "This PC's name"
. (Join-Path $kit 'network.ps1')
$serial = Get-Serial
Note "Serial number: $serial"
$name = $entry = $null
$list = Join-Path $kit 'pcs.txt'
if (Test-Path $list) {
    $entry = Find-Pc $list
    if ($entry) {
        $name = $entry.Name
        # Only this PC's line stays, for connect.ps1.
        "$serial $name $($entry.Mac)".Trim() | Set-Content (Join-Path $kit 'pc.txt')
    } else { Note 'Not on the list of PCs.' }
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

Step 'Network addresses'
$settings = Get-Content (Join-Path $kit 'kit.json') -Raw | ConvertFrom-Json
$wifi = Get-WifiAdapter
if ($settings.setMac -and $entry.Mac -and $wifi) {
    try { Set-AdapterMac $wifi $entry.Mac } catch { Note "$_ (MLab - Connect tries again)" }
}
Save-Pc $name

Stop-Transcript | Out-Null
Write-Host ''
Write-Host 'Done. The PC restarts in 15 seconds. If the USB stick is still in, take it out.' -ForegroundColor Green
Write-Host 'Then, on the desktop: "MLab - Connect", let Windows Update finish, "MLab - Join".' -ForegroundColor Green
Start-Sleep 15
Restart-Computer -Force
