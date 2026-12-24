# Connects the school Wi-Fi at the first start under the PC's final name (ADR 0019). first-logon.ps1
# schedules it. The school's network ties each hardware address to one device name, so the PC must never
# show up there under the temporary name Windows gives it.
param([Parameter(Mandatory)] [string] $Name)
$ErrorActionPreference = 'Stop'
if ($env:COMPUTERNAME -ne $Name) { exit }   # not renamed yet: at the next start
Start-Transcript -Path (Join-Path $PSScriptRoot 'wifi.log') -Append | Out-Null
$profileFile = Join-Path $PSScriptRoot 'wifi.xml'
# The adapter can take a while to come up.
foreach ($try in 1..18) {
    Start-Service WlanSvc -ErrorAction SilentlyContinue
    & netsh.exe wlan add profile "filename=$profileFile" user=all
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep 10
}
if ($LASTEXITCODE -ne 0) { Write-Host 'Windows did not take the Wi-Fi profile: connect by hand.' }
Remove-Item $profileFile   # it has the password in it; Windows keeps its own copy, encrypted
Unregister-ScheduledTask -TaskName 'MLab Wi-Fi' -Confirm:$false
Stop-Transcript | Out-Null
