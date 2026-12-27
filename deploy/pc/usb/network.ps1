# What first-logon.ps1 and connect.ps1 share (ADR 0023): this PC as the network sees it, its line in the
# list of PCs, and the copy of both on a USB drive.

function Format-Mac([string] $mac) {
    $hex = ($mac -replace '[^0-9A-Fa-f]').ToUpperInvariant()
    if ($hex.Length -ne 12) { return '' }
    ($hex -split '(..)' -ne '') -join '-'
}

function Get-Serial { "$((Get-CimInstance Win32_BIOS).SerialNumber)".ToUpperInvariant() -replace '[^A-Z0-9]' }

# The built-in Wi-Fi adapter. Not one on USB: that would move between PCs, with its address.
function Get-WifiAdapter {
    Get-NetAdapter -Physical | Where-Object { $_.PhysicalMediaType -eq 'Native 802.11' -and $_.PnPDeviceID -notlike 'USB*' } |
        Select-Object -First 1
}

function Get-WiredAdapter {
    Get-NetAdapter -Physical | Where-Object { $_.PhysicalMediaType -eq '802.3' -and $_.PnPDeviceID -notlike 'USB*' } |
        Select-Object -First 1
}

function Get-UsbFolders {
    Get-Disk | Where-Object BusType -eq 'USB' | Get-Partition -ErrorAction SilentlyContinue |
        Where-Object DriveLetter | ForEach-Object { "$($_.DriveLetter):\MLab-PCs" }
}

# "SERIAL,NAME[,MAC[,...]]" lines (or with semicolons or spaces): this PC's, or nothing.
function Find-Pc([string[]] $files) {
    $serial = Get-Serial
    foreach ($file in $files) {
        if (-not $serial -or -not (Test-Path $file)) { continue }
        foreach ($line in Get-Content $file) {
            $part = @(($line -replace '["\t\uFEFF]') -split '[,; ]' | ForEach-Object Trim)
            if ($part.Count -ge 2 -and ($part[0].ToUpperInvariant() -replace '[^A-Z0-9]') -eq $serial) {
                return [pscustomobject]@{ Name = $part[1].ToUpperInvariant(); Mac = Format-Mac "$($part[2])"; File = $file }
            }
        }
    }
}

# Gives the adapter another address. Windows keeps it in the adapter's settings, for administrators only.
function Set-AdapterMac($adapter, [string] $mac) {
    $class = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}'
    $key = Get-ChildItem $class -ErrorAction SilentlyContinue |
        Where-Object { $_.GetValue('NetCfgInstanceId') -eq $adapter.InterfaceGuid } | Select-Object -First 1
    if (-not $key) { throw "$($adapter.InterfaceDescription) için ayar bulunamadı" }
    Set-ItemProperty $key.PSPath -Name NetworkAddress -Value ($mac -replace '-') -Type String
    Restart-NetAdapter -Name $adapter.Name -Confirm:$false
    foreach ($try in 1..15) {
        Start-Sleep 1
        $now = Get-NetAdapter -Name $adapter.Name -ErrorAction SilentlyContinue
        if ($now -and (Format-Mac $now.MacAddress) -eq $mac) { return }
    }
    throw "$($adapter.InterfaceDescription) $mac adresini almadı"
}

# This PC's line, for pcs.csv: serial number, name, Wi-Fi address, then for information the Wi-Fi
# adapter's own address and the wired one's.
function Get-PcLine([string] $name) {
    $wifi = Get-WifiAdapter; $wired = Get-WiredAdapter
    (Get-Serial), $name, (Format-Mac "$($wifi.MacAddress)"), (Format-Mac "$($wifi.PermanentAddress)"),
        (Format-Mac "$($wired.PermanentAddress)") -join ','
}

# Shows this PC's line, and saves it on every USB drive that's in, a file for each PC.
function Save-Pc([string] $name) {
    $line = Get-PcLine $name
    $part = $line -split ','
    Note "Ad:             $($part[1])"
    Note "Seri numarası:  $($part[0])"
    Note "Wi-Fi adresi:   $(if ($part[2]) { $part[2] } else { 'Wi-Fi bağdaştırıcısı yok' })"
    if ($part[2] -ne $part[3]) { Note "  (kendi adresi: $($part[3]))" }
    if ($part[4]) { Note "Kablolu adresi: $($part[4])" }
    if (-not $part[0]) { Note 'Kaydedilmedi: bu bilgisayar seri numarası vermiyor. Yukarıdaki satırları not alın.'; return }
    foreach ($folder in Get-UsbFolders) {
        try {
            New-Item -ItemType Directory -Force $folder -ErrorAction Stop | Out-Null
            [IO.File]::WriteAllText("$folder\$($part[0]).csv", "$line`r`n")
            Write-Host "    Kaydedildi: $folder" -ForegroundColor Green
        } catch { Note "${folder} klasörüne yazılamadı: $($_.Exception.Message)" }
    }
}
