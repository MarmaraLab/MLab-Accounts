# The desktop shortcut "MLab - Wi-Fi" on a PC installed from the MLab USB stick (ADR 0023). Saves this
# PC's name and network addresses to a USB drive, checks them against the list the network's owner has
# entered, and only then turns the school Wi-Fi on. The shortcut starts it as an administrator.
$ErrorActionPreference = 'Stop'
trap { Write-Host "Hata: $_" -ForegroundColor Red; Read-Host 'Kapatmak için Enter tuşuna basın' | Out-Null; exit 1 }
$kit = $PSScriptRoot
function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Note([string] $text) { Write-Host "    $text" }
function Stop-Here([string] $why) {
    Write-Host "Bağlanmadı: $why" -ForegroundColor Red
    Read-Host 'Kapatmak için Enter tuşuna basın' | Out-Null
    exit 1
}
. (Join-Path $kit 'network.ps1')
$settings = Get-Content (Join-Path $kit 'kit.json') -Raw | ConvertFrom-Json

# The newest list wins: one on a USB drive over the one the stick came with.
$approved = Find-Pc (@(Get-UsbFolders | ForEach-Object { "$_\pcs.csv" }) + (Join-Path $kit 'pc.txt'))
$wifi = Get-WifiAdapter
if ($settings.setMac -and $wifi -and $approved.Mac -and (Format-Mac $wifi.MacAddress) -ne $approved.Mac) {
    Step 'Listedeki ağ adresi veriliyor'
    Set-AdapterMac $wifi $approved.Mac
    $wifi = Get-WifiAdapter
}

Step 'Bu bilgisayar'
Save-Pc $env:COMPUTERNAME
if (-not $wifi) { Stop-Here 'Windows burada Wi-Fi bağdaştırıcısı bulamadı. Sürücüsü eksik olabilir.' }

Step 'Liste'
if ($approved -and $approved.Name -ne $env:COMPUTERNAME) {
    Stop-Here "bu bilgisayarın adı $env:COMPUTERNAME, ama $($approved.File) içinde $($approved.Name)"
}
if ($approved.Mac) {
    if ($approved.Mac -ne (Format-Mac $wifi.MacAddress)) {
        Stop-Here "listede bu bilgisayarın adresi $($approved.Mac), kendisininki $(Format-Mac $wifi.MacAddress)"
    }
    Note "Ad ve adres $($approved.File) ile aynı"
} else {
    Note 'Hiçbir listede bu bilgisayarın adresi yok. Yalnızca ağ yöneticisi yukarıdaki adı ve adresi'
    Note 'aynen kaydettiyse bağlanın.'
    $typed = Read-Host '    Bağlanmak için bu bilgisayarın adını yazın, vazgeçmek için Enter tuşuna basın'
    if ("$typed".Trim() -ne $env:COMPUTERNAME) {
        Stop-Here 'hiçbir şey değişmedi'
    }
}

Step 'Wi-Fi'
$file = Join-Path $kit 'wifi.xml'
if (Test-Path $file) {
    Start-Service WlanSvc
    & netsh.exe wlan add profile "filename=$file" user=all
    if ($LASTEXITCODE -ne 0) { Stop-Here 'Windows, Wi-Fi ayarlarını kabul etmedi' }
    Remove-Item $file   # it has the password in it; Windows keeps its own copy, encrypted
    Write-Host 'Artık kendiliğinden bağlanır.' -ForegroundColor Green
} else {
    Write-Host 'USB bellekte Wi-Fi şifresi yoktu: ağı elle seçin. Zaten kurulduysa bir şey yapmanız gerekmez.' -ForegroundColor Green
}
Read-Host 'Kapatmak için Enter tuşuna basın' | Out-Null
