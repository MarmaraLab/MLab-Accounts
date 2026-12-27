# Asks what's needed, then runs join-pc.ps1. Started as an administrator by the desktop shortcut
# "MLab - Join" on a PC installed from the MLab USB stick (ADR 0019), or by join.cmd in the folder
# bootstrap.sh makes, for a PC that keeps its Windows.
$ErrorActionPreference = 'Stop'
trap { Write-Host "error: $_" -ForegroundColor Red; Read-Host 'Press Enter to close' | Out-Null; exit 1 }
$kit = Get-Content (Join-Path $PSScriptRoot 'kit.json') -Raw | ConvertFrom-Json
Write-Host "This PC: $env:COMPUTERNAME" -ForegroundColor Cyan
$domain = if ($kit.domain) { $kit.domain } else { Read-Host 'Domain (ad.example.org)' }
$server = if ($kit.server) { $kit.server } else { Read-Host "The server's IP address" }
$role = switch -Regex (Read-Host 'Lab, general or teacher PC? (L/g/t)') { '^[tT]' { 'teacher' } '^[gG]' { 'general' } default { 'lab' } }
$rejoin = (Read-Host 'Was a PC of this name on the domain before, and is this it, reinstalled? (y/N)') -match '^[yYeE]'
& (Join-Path $PSScriptRoot 'join-pc.ps1') -Domain $domain -Server $server -Role $role -Rejoin:$rejoin
Read-Host 'Press Enter to close' | Out-Null
