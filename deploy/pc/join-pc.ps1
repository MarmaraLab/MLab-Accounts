<#
.SYNOPSIS
Puts a school PC on the MLab domain (ADR 0011): run once on each lab or teacher PC, as an
administrator, from a folder that also holds mlab-agent.exe.

.DESCRIPTION
1. A Name Resolution Policy rule sends the domain's names (ad.<domain>) to the server. The PC
   keeps the school's own DNS server for everything else, so the internet still works on it while
   the server is down. After the join, the "MLab domain DNS" GPO keeps the same rule.
2. Checks that the domain controller answers.
3. Installs the agent (mlab-agent install). It waits, doing nothing, until it can reach the server.
4. Joins the domain, into OU=LabPCs or OU=TeacherPCs under OU=MLab. Asks for a domain account that
   may join PCs (MLAB\Administrator; its password is in /var/lib/mlab/secrets/admin.pw on the server).
5. Restarts, if -Restart is given. The join, the GPOs and the internal CA (by GPO) take effect then;
   the agent checks in once the CA is there.

Running it again is safe: what's already done is left as it is.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File join-pc.ps1 -Domain ad.example.org -Server 10.0.0.10 -Restart

.EXAMPLE
powershell -ExecutionPolicy Bypass -File join-pc.ps1 -Domain ad.example.org -Server 10.0.0.10 -Role teacher
#>
param(
    [Parameter(Mandatory)] [string] $Domain,   # the AD realm: ad.<domain>
    [Parameter(Mandatory)] [string] $Server,   # the server's IPv4 address (MLAB_SERVER_IP)
    [ValidateSet('lab', 'teacher')] [string] $Role = 'lab',
    [string] $Agent = (Join-Path $PSScriptRoot 'mlab-agent.exe'),
    [pscredential] $Credential,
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

$computer = Get-CimInstance Win32_ComputerSystem
if ($computer.PartOfDomain -and $computer.Domain -ieq $Domain) {
    Step "Already in $Domain"
} elseif ($computer.PartOfDomain) {
    Fail "this PC is in another domain ($($computer.Domain)): take it out first"
} else {
    $ou = if ($Role -eq 'teacher') { 'TeacherPCs' } else { 'LabPCs' }
    $dn = "OU=$ou,OU=MLab," + (($Domain.Split('.') | ForEach-Object { "DC=$_" }) -join ',')
    Step "Joining $Domain, into $dn"
    if (-not $Credential) {
        $Credential = Get-Credential -Message "A domain account that may join PCs (e.g. MLAB\Administrator)" -UserName "MLAB\Administrator"
    }
    Add-Computer -DomainName $Domain -OUPath $dn -Credential $Credential -Server $dc.NameTarget
}

if ($Role -eq 'teacher') {
    Write-Host "    On the server, make it a teacher PC: mlab pcs role teacher $env:COMPUTERNAME"
}
if ($Restart) {
    Step 'Restarting'
    Restart-Computer -Force
} else {
    Write-Host 'Done. Restart the PC to finish.' -ForegroundColor Green
}
