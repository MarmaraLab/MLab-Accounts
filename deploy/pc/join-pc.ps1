<#
.SYNOPSIS
Puts a school PC on the MLab domain (ADR 0011): run once on each PC, as an
administrator, from a folder that also holds mlab-agent.exe.

.DESCRIPTION
1. A Name Resolution Policy rule sends the domain's names (ad.<domain>) to the server. The PC
   keeps the school's own DNS server for everything else, so the internet still works on it while
   the server is down. After the join, the "MLab domain DNS" GPO keeps the same rule.
2. Checks that the domain controller answers.
3. Installs the agent (mlab-agent install). It waits, doing nothing, until it can reach the server.
4. Joins the domain, into OU=LabPCs, OU=GeneralPCs or OU=TeacherPCs under OU=MLab. Asks for a domain account that
   may join PCs: MLAB\kurulum (ADR 0033; its password is MLAB_JOIN_PASSWORD in deploy/.env), or for -Rejoin
   MLAB\Administrator (its password is in /var/lib/mlab/secrets/admin.pw on the server). If the domain already has a PC of this name, it stops, unless -Rejoin says this is that PC
   reinstalled.
5. Restarts, if -Restart is given, unless Windows Update is installing: cutting that off can leave
   the PC unable to boot. The join, the GPOs and the internal CA (by GPO) take effect at the
   restart; the agent checks in once the CA is there.

Let Windows Update finish (and restart until it has nothing left) before running this.

Running it again is safe: what's already done is left as it is. leave-pc.ps1 undoes it.

The messages are Turkish. The scripts for PCs are UTF-8 with a byte order mark: without it Windows
PowerShell reads them in the old encoding of Windows' language.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File join-pc.ps1 -Domain ad.example.org -Server 10.0.0.10 -Restart

.EXAMPLE
powershell -ExecutionPolicy Bypass -File join-pc.ps1 -Domain ad.example.org -Server 10.0.0.10 -Role teacher
#>
param(
    [Parameter(Mandatory)] [string] $Domain,   # the AD realm: ad.<domain>
    [Parameter(Mandatory)] [string] $Server,   # the server's IPv4 address (MLAB_SERVER_IP)
    [ValidateSet('lab', 'general', 'teacher')] [string] $Role = 'lab',
    [string] $Agent = (Join-Path $PSScriptRoot 'mlab-agent.exe'),
    [string] $Account = 'Administrator',   # what the question for the domain account starts with
    [pscredential] $Credential,
    [switch] $Rejoin,   # reuse the domain's existing account for this PC's name (a reinstalled PC)
    [switch] $Restart
)
$ErrorActionPreference = 'Stop'

function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Fail([string] $text) { Write-Host "Hata: $text" -ForegroundColor Red; exit 1 }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail 'bunu yönetici olarak açılmış PowerShell ile çalıştırın'
}
$Domain = $Domain.Trim().ToLowerInvariant()
if ($Domain -notmatch '^[a-z0-9-]+(\.[a-z0-9-]+)+$') { Fail "etki alanı adı değil: $Domain" }
$ip = $null
if (-not [Net.IPAddress]::TryParse($Server, [ref] $ip) -or $ip.AddressFamily -ne 'InterNetwork') {
    Fail "sunucunun IPv4 adresi olmalı: $Server"
}
if (-not (Test-Path $Agent)) { Fail "mlab-agent.exe bulunamadı: $Agent" }
$edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
if ($edition -like 'Core*') { Fail "Windows Home ($edition) etki alanına katılamaz: Pro veya Education gerekli" }
$computer = Get-CimInstance Win32_ComputerSystem
if ($computer.PartOfDomain -and $computer.Domain -ine $Domain) {
    Fail "bu bilgisayar başka bir etki alanında ($($computer.Domain)): önce oradan çıkarın"
}

Step "DNS: $Domain adları $Server adresine sorulacak"
Get-DnsClientNrptRule | Where-Object Comment -eq 'MLab' | Remove-DnsClientNrptRule -Force
Add-DnsClientNrptRule -Namespace ".$Domain", $Domain -NameServers $Server -Comment 'MLab' | Out-Null
Clear-DnsClientCache

Step 'Etki alanı denetleyicisi aranıyor'
try {
    $dc = Resolve-DnsName -Type SRV "_ldap._tcp.dc._msdcs.$Domain" -DnsOnly |
        Where-Object Type -eq 'SRV' | Select-Object -First 1
} catch { $dc = $null }
if (-not $dc) { Fail "$Server adresinde $Domain için etki alanı denetleyicisi yok (sunucu açık mı, güvenlik duvarı bu bilgisayara izin veriyor mu?)" }
foreach ($port in 88, 389, 445) {
    $tcp = New-Object Net.Sockets.TcpClient
    try {
        if (-not $tcp.ConnectAsync($Server, $port).Wait(3000)) { Fail "$Server adresinde $port numaralı bağlantı noktası yanıt vermiyor" }
    } catch { Fail "$Server adresinde $port numaralı bağlantı noktası yanıt vermiyor" } finally { $tcp.Dispose() }
}
Write-Host "    bulundu: $($dc.NameTarget)"

Step 'Ajan kuruluyor'
& $Agent install --server "https://pcs.${Domain}:8443"
if ($LASTEXITCODE -ne 0) { Fail "ajan kurulamadı ($LASTEXITCODE)" }

if ($computer.PartOfDomain) {
    Step "Zaten $Domain etki alanında"
} else {
    $ou = @{ lab = 'LabPCs'; general = 'GeneralPCs'; teacher = 'TeacherPCs' }[$Role]
    $dn = "OU=$ou,OU=MLab," + (($Domain.Split('.') | ForEach-Object { "DC=$_" }) -join ',')
    Step "$Domain etki alanına katılıyor: $dn"
    if (-not $Credential) {
        $Credential = Get-Credential -Message "Bilgisayar ekleme yetkisi olan etki alanı hesabı (MLAB\$Account)" -UserName "MLAB\$Account"
    }
    # Samba refuses LDAP binds that aren't signed and sealed.
    function Ldap([string] $path) {
        New-Object DirectoryServices.DirectoryEntry("LDAP://$($dc.NameTarget)/$path", $Credential.UserName,
            $Credential.GetNetworkCredential().Password, [DirectoryServices.AuthenticationTypes] 'Secure,Signing,Sealing')
    }
    # A computer account with this PC's name: the same PC reinstalled, or another PC given the same
    # name by mistake, which joining would quietly take over. Only -Rejoin reuses it, after moving
    # it into this role's OU (Windows refuses to join an existing account into another OU).
    $base = Ldap ($dn -replace '^OU=[^,]+,OU=MLab,', '')
    $existing = (New-Object DirectoryServices.DirectorySearcher($base, "(&(objectClass=computer)(sAMAccountName=$env:COMPUTERNAME`$))")).FindOne()
    if ($existing) {
        $where = [string] $existing.Properties['distinguishedname'][0]
        $seen = if ($existing.Properties['lastlogontimestamp'].Count) {
            [DateTime]::FromFileTime([int64] $existing.Properties['lastlogontimestamp'][0]).ToString('yyyy-MM-dd')
        } else { 'hiç' }
        if (-not $Rejoin) {
            Fail ("etki alanında $env:COMPUTERNAME adlı bir bilgisayar zaten var ($where, son oturum: $seen). " +
                'Bu, onun yeniden kurulmuş haliyse tekrar çalıştırıp öyle yanıtlayın (-Rejoin); değilse bu bilgisayara başka bir ad verin.')
        }
        if ($where -notlike "*,$dn") {
            (Ldap $where).MoveTo((Ldap $dn))
            Write-Host "    var olan hesabı taşındı: $dn"
        }
    }
    Add-Computer -DomainName $Domain -OUPath $dn -Credential $Credential -Server $dc.NameTarget -WarningAction SilentlyContinue
}

if ($Role -ne 'lab') {
    Write-Host "    Yeniden başlatmadan önce sunucuda görevini ayarlayın: mlab pcs role $Role $env:COMPUTERNAME"
}
# A restart that cuts Windows Update off while it installs can leave the PC unable to boot (seen
# on a test VM): leave that restart to Windows.
$installing = Get-Process TiWorker -ErrorAction SilentlyContinue
if ($Restart -and -not $installing) {
    Step 'Yeniden başlatılıyor'
    Restart-Computer -Force
} elseif ($installing) {
    Write-Host 'Bitti, ama Windows güncelleme kuruyor: bitmesini bekleyin, sonra Başlat menüsünden yeniden başlatın.' -ForegroundColor Yellow
} else {
    Write-Host 'Bitti. Tamamlamak için bilgisayarı yeniden başlatın.' -ForegroundColor Green
}
