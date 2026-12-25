<#
.SYNOPSIS
Undoes join-pc.ps1: takes a PC off the MLab domain, as an administrator (or double-click leave.cmd).

.DESCRIPTION
1. Checks that a local administrator can sign in afterwards: domain accounts can't any more.
2. Removes the agent (mlab-agent uninstall), which lifts what it had closed or turned off.
3. Leaves the domain. It needs neither the server nor a password, so the PC's account stays there:
   to put this PC back, say yes to join.ps1's question about a reinstalled PC (-Rejoin).
4. Removes the DNS rule.
5. Restarts, if -Restart is given, unless Windows Update is installing.

What stays: Windows' language, programs the agent installed (Veyon too), the disabled offline
account, and domain users' folders under C:\Users.
#>
param([switch] $Restart)
$ErrorActionPreference = 'Stop'

function Step([string] $text) { Write-Host "==> $text" -ForegroundColor Cyan }
# Started by leave.cmd, the window closes when the script ends.
function Finish([int] $code) { if (-not $Restart) { Read-Host 'Press Enter to close' | Out-Null }; exit $code }
function Fail([string] $text) { Write-Host "error: $text" -ForegroundColor Red; Finish 1 }
trap { Fail "$_" }

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Fail 'run this from an administrator PowerShell'
}
$computer = Get-CimInstance Win32_ComputerSystem

if ($computer.PartOfDomain) {
    # The group's name depends on Windows' language, and Get-LocalGroupMember fails when a member's
    # domain can't be reached.
    $group = (New-Object Security.Principal.SecurityIdentifier 'S-1-5-32-544').Translate([Security.Principal.NTAccount]).Value.Split('\')[-1]
    $members = @(([ADSI] "WinNT://$env:COMPUTERNAME/$group,group").Invoke('Members')) |
        ForEach-Object { $_.GetType().InvokeMember('ADsPath', 'GetProperty', $null, $_, $null) }
    $admins = @(Get-LocalUser | Where-Object Enabled | Where-Object { $members -like "*/$env:COMPUTERNAME/$($_.Name)" })
    if (-not $admins) { Fail 'no local administrator account is enabled: nobody could sign in afterwards. Make one first.' }
    Write-Host "This PC, $env:COMPUTERNAME, leaves $($computer.Domain). After that, only local accounts can sign in."
    Write-Host "Local administrators: $($admins.Name -join ', ')" -ForegroundColor Yellow
    if (-not $Restart -and (Read-Host "Do you know one's password? (y/N)") -notmatch '^[yYeE]') { Fail 'stopped, nothing changed' }
}

$agent = Join-Path $env:ProgramFiles 'MLab\Agent\mlab-agent.exe'
if (Test-Path $agent) {
    Step 'Removing the agent'
    & $agent uninstall
    if ($LASTEXITCODE -ne 0) { Fail "mlab-agent uninstall failed ($LASTEXITCODE): run this again" }
    Remove-Item (Split-Path $agent) -Recurse -Force
    Remove-Item 'HKLM:\SOFTWARE\MLab\Agent' -Recurse -Force -ErrorAction SilentlyContinue
}

if ($computer.PartOfDomain) {
    Step "Leaving $($computer.Domain)"
    # Not Remove-Computer: it wants a domain account, to disable the PC's account there.
    $r = Invoke-CimMethod $computer -MethodName UnjoinDomainOrWorkgroup -Arguments @{ FUnjoinOptions = [uint32] 0 }
    if ($r.ReturnValue -ne 0) { Fail "Windows couldn't leave the domain (error $($r.ReturnValue))" }
}

Step 'Removing the DNS rule'
Get-DnsClientNrptRule | Where-Object Comment -eq 'MLab' | Remove-DnsClientNrptRule -Force
Clear-DnsClientCache

# As in join-pc.ps1: a restart that cuts an update off can leave the PC unable to boot.
if (Get-Process TiWorker -ErrorAction SilentlyContinue) {
    Write-Host 'Done, but Windows is installing updates: let them finish, then restart from the Start menu.' -ForegroundColor Yellow
} elseif ($Restart) {
    Step 'Restarting'
    Restart-Computer -Force
} else {
    Write-Host 'Done. Restart the PC to finish.' -ForegroundColor Green
}
Finish 0
