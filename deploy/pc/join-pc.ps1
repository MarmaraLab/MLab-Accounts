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
   may join PCs (MLAB\Administrator; its password is in /var/lib/mlab/secrets/admin.pw on the server).
   If the domain already has a PC of this name, it stops, unless -Rejoin says this is that PC
   reinstalled.
5. Restarts, if -Restart is given, unless Windows Update is installing: cutting that off can leave
   the PC unable to boot. The join, the GPOs and the internal CA (by GPO) take effect at the
   restart; the agent checks in once the CA is there.

Let Windows Update finish (and restart until it has nothing left) before running this.

Running it again is safe: what's already done is left as it is. leave-pc.ps1 undoes it.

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
    [pscredential] $Credential,
    [switch] $Rejoin,   # reuse the domain's existing account for this PC's name (a reinstalled PC)
    [switch] $Restart
)
$ErrorActionPreference = 'Stop'

function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Fail([string] $text) { Write-Host "error: $text" -ForegroundColor Red; exit 1 }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail 'run this from an administrator PowerShell'
}
$Domain = $Domain.Trim().ToLowerInvariant()
if ($Domain -notmatch '^[a-z0-9-]+(\.[a-z0-9-]+)+$') { Fail "not a domain name: $Domain" }
$ip = $null
if (-not [Net.IPAddress]::TryParse($Server, [ref] $ip) -or $ip.AddressFamily -ne 'InterNetwork') {
    Fail "-Server must be the server's IPv4 address: $Server"
}
if (-not (Test-Path $Agent)) { Fail "mlab-agent.exe not found: $Agent" }
$edition = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion').EditionID
if ($edition -like 'Core*') { Fail "Windows Home ($edition) can't join a domain: this PC needs Pro or Education" }
$computer = Get-CimInstance Win32_ComputerSystem
if ($computer.PartOfDomain -and $computer.Domain -ine $Domain) {
    Fail "this PC is in another domain ($($computer.Domain)): take it out first"
}

Step "DNS: $Domain names go to $Server"
Get-DnsClientNrptRule | Where-Object Comment -eq 'MLab' | Remove-DnsClientNrptRule -Force
Add-DnsClientNrptRule -Namespace ".$Domain", $Domain -NameServers $Server -Comment 'MLab' | Out-Null
Clear-DnsClientCache

Step 'Looking for the domain controller'
try {
    $dc = Resolve-DnsName -Type SRV "_ldap._tcp.dc._msdcs.$Domain" -DnsOnly |
        Where-Object Type -eq 'SRV' | Select-Object -First 1
} catch { $dc = $null }
if (-not $dc) { Fail "no domain controller for $Domain at $Server (is the server up, and its firewall open to this PC?)" }
foreach ($port in 88, 389, 445) {
    $tcp = New-Object Net.Sockets.TcpClient
    try {
        if (-not $tcp.ConnectAsync($Server, $port).Wait(3000)) { Fail "port $port on $Server doesn't answer" }
    } catch { Fail "port $port on $Server doesn't answer" } finally { $tcp.Dispose() }
}
Write-Host "    found $($dc.NameTarget)"

Step 'Installing the agent'
& $Agent install --server "https://pcs.${Domain}:8443"
if ($LASTEXITCODE -ne 0) { Fail "mlab-agent install failed ($LASTEXITCODE)" }

if ($computer.PartOfDomain) {
    Step "Already in $Domain"
} else {
    $ou = @{ lab = 'LabPCs'; general = 'GeneralPCs'; teacher = 'TeacherPCs' }[$Role]
    $dn = "OU=$ou,OU=MLab," + (($Domain.Split('.') | ForEach-Object { "DC=$_" }) -join ',')
    Step "Joining $Domain, into $dn"
    if (-not $Credential) {
        $Credential = Get-Credential -Message "A domain account that may join PCs (e.g. MLAB\Administrator)" -UserName "MLAB\Administrator"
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
        } else { 'never' }
        if (-not $Rejoin) {
            Fail ("the domain already has a PC named $env:COMPUTERNAME ($where, last signed in: $seen). " +
                'If this is that PC reinstalled, run again and say so (-Rejoin); otherwise give this PC another name.')
        }
        if ($where -notlike "*,$dn") {
            (Ldap $where).MoveTo((Ldap $dn))
            Write-Host "    moved its existing account into $dn"
        }
    }
    Add-Computer -DomainName $Domain -OUPath $dn -Credential $Credential -Server $dc.NameTarget
}

if ($Role -ne 'lab') {
    Write-Host "    Before the restart, make it a $Role PC on the server: mlab pcs role $Role $env:COMPUTERNAME"
}
# A restart that cuts Windows Update off while it installs can leave the PC unable to boot (seen
# on a test VM): leave that restart to Windows.
$installing = Get-Process TiWorker -ErrorAction SilentlyContinue
if ($Restart -and -not $installing) {
    Step 'Restarting'
    Restart-Computer -Force
} elseif ($installing) {
    Write-Host 'Done, but Windows is installing updates: let them finish, then restart from the Start menu.' -ForegroundColor Yellow
} else {
    Write-Host 'Done. Restart the PC to finish.' -ForegroundColor Green
}
