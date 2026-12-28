# Asks what's needed, then runs join-pc.ps1. Started as an administrator by the desktop shortcut
# "MLab - Kurulum" on a PC installed from the MLab USB stick (ADR 0019), or by join.cmd in the folder
# bootstrap.sh makes, for a PC that keeps its Windows.
$ErrorActionPreference = 'Stop'
trap { Write-Host "Hata: $_" -ForegroundColor Red; Read-Host 'Kapatmak için Enter tuşuna basın' | Out-Null; exit 1 }
$kit = Get-Content (Join-Path $PSScriptRoot 'kit.json') -Raw | ConvertFrom-Json
Write-Host "Bu bilgisayar: $env:COMPUTERNAME" -ForegroundColor Cyan
$domain = if ($kit.domain) { $kit.domain } else { Read-Host 'Etki alanı (ad.example.org)' }
$server = if ($kit.server) { $kit.server } else { Read-Host 'Sunucunun IP adresi' }
$role = switch -Regex (Read-Host 'Lab, genel veya öğretmen bilgisayarı? (L/g/ö)') { '^[öÖoOtT]' { 'teacher' } '^[gG]' { 'general' } default { 'lab' } }
$rejoin = (Read-Host 'Bu adda bir bilgisayar daha önce etki alanındaydı ve bu, onun yeniden kurulmuş hali mi? (e/H)') -match '^[eEyY]'
# Taking over an account that's already there is for administrators only (ADR 0033).
$account = if ($kit.account -and -not $rejoin) { $kit.account } else { 'Administrator' }
& (Join-Path $PSScriptRoot 'join-pc.ps1') -Domain $domain -Server $server -Role $role -Rejoin:$rejoin -Account $account
Read-Host 'Kapatmak için Enter tuşuna basın' | Out-Null
