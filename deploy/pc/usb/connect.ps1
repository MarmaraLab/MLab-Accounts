# The desktop shortcut "MLab - Connect" on a PC installed from the MLab USB stick (ADR 0023). Saves this
# PC's name and network addresses to a USB drive, checks them against the list the network's owner has
# entered, and only then turns the school Wi-Fi on. The shortcut starts it as an administrator.
$ErrorActionPreference = 'Stop'
trap { Write-Host "error: $_" -ForegroundColor Red; Read-Host 'Press Enter to close' | Out-Null; exit 1 }
$kit = $PSScriptRoot
function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Note([string] $text) { Write-Host "    $text" }
function Stop-Here([string] $why) {
    Write-Host "Not connected: $why" -ForegroundColor Red
    Read-Host 'Press Enter to close' | Out-Null
    exit 1
}
. (Join-Path $kit 'network.ps1')
$settings = Get-Content (Join-Path $kit 'kit.json') -Raw | ConvertFrom-Json

# The newest list wins: one on a USB drive over the one the stick came with.
$approved = Find-Pc (@(Get-UsbFolders | ForEach-Object { "$_\pcs.csv" }) + (Join-Path $kit 'pc.txt'))
$wifi = Get-WifiAdapter
if ($settings.setMac -and $wifi -and $approved.Mac -and (Format-Mac $wifi.MacAddress) -ne $approved.Mac) {
    Step 'Network address from the list'
    Set-AdapterMac $wifi $approved.Mac
    $wifi = Get-WifiAdapter
}

Step 'This PC'
Save-Pc $env:COMPUTERNAME
if (-not $wifi) { Stop-Here 'Windows has no Wi-Fi adapter here. Its driver may be missing.' }

Step 'The list'
if ($approved -and $approved.Name -ne $env:COMPUTERNAME) {
    Stop-Here "this PC is called $env:COMPUTERNAME, but it's $($approved.Name) in $($approved.File)"
}
if ($approved.Mac) {
    if ($approved.Mac -ne (Format-Mac $wifi.MacAddress)) {
        Stop-Here "the list has the address $($approved.Mac) for this PC, not $(Format-Mac $wifi.MacAddress)"
    }
    Note "Name and address are as in $($approved.File)"
} else {
    Note 'There is no address for this PC in a list. Connect only if the network''s owner has entered'
    Note 'exactly the name and address above.'
    $typed = Read-Host "    Type this PC's name to connect, or press Enter to leave it off"
    if ("$typed".Trim() -ne $env:COMPUTERNAME) {
        Stop-Here 'nothing was changed'
    }
}

Step 'Wi-Fi'
$file = Join-Path $kit 'wifi.xml'
if (Test-Path $file) {
    Start-Service WlanSvc
    & netsh.exe wlan add profile "filename=$file" user=all
    if ($LASTEXITCODE -ne 0) { Stop-Here 'Windows did not take the Wi-Fi settings' }
    Remove-Item $file   # it has the password in it; Windows keeps its own copy, encrypted
    Write-Host 'It connects by itself now.' -ForegroundColor Green
} else {
    Write-Host 'The stick had no Wi-Fi password: choose the network by hand, or it is set up already.' -ForegroundColor Green
}
Read-Host 'Press Enter to close' | Out-Null
