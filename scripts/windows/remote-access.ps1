# Remote access to the lab PC from home, over Tailscale (decision D40; guide: docs/setup/remote-access.md).
# Remote Desktop answers only Tailscale addresses, and Tailscale never carries the robot's traffic.
#
# Report (read-only, no administrator rights):
#   powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\remote-access.ps1
# Turn Remote Desktop on, reachable only from Tailscale (elevated; the coding agent starts it with
# Start-Process -Verb RunAs and reads the log afterwards):
#   ...\remote-access.ps1 -Apply -User <DOMAIN\name> -Log C:\ProgramData\roaas\remote-access.log
# Undo (elevated): ...\remote-access.ps1 -Remove     Tailscale itself is removed from Settings > Apps.
#
# Each line of the report starts with OK, INFO, TODO (a step of the guide is still to do) or STOP (do not go on).

param(
    [switch]$Apply,
    [switch]$Remove,
    [string]$User = '',              # the Windows account that logs in from home; default: the one running this
    [string]$Log = '',               # -Apply and -Remove also write everything here
    [string]$RobotHost = '192.168.5.1'
)

$RuleName = 'ROaaS-RDP-Tailscale'
$TailnetRanges = @('100.64.0.0/10', 'fd7a:115c:a1e0::/48')
$RdpGroup = '@FirewallAPI.dll,-28752'          # Windows' own "Remote Desktop" rules, in any language
$TsExe = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$TermKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$RdpTcpKey = "$TermKey\WinStations\RDP-Tcp"
$WinKey = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$AdminsSid = 'S-1-5-32-544'
$RdpUsersSid = 'S-1-5-32-555'
$AgentPattern = '(?i)roaas(\.exe|\.cli)?"?\s+agent(\s|$)'   # as in start-agent.ps1

$script:Stops = 0
$script:Todos = 0

function Say([string]$Level, [string]$Text) {
    switch ($Level) {
        'STOP' { $script:Stops++; $color = 'Red' }
        'TODO' { $script:Todos++; $color = 'Yellow' }
        'OK' { $color = 'Green' }
        default { $color = 'Gray' }
    }
    Write-Host ('{0,-5} {1}' -f $Level, $Text) -ForegroundColor $color
}

function ConvertTo-IPv4Number([string]$Address) {
    $b = ([Net.IPAddress]::Parse($Address)).GetAddressBytes()
    return ([long]$b[0] -shl 24) + ([long]$b[1] -shl 16) + ([long]$b[2] -shl 8) + [long]$b[3]
}

function Test-InIPv4Cidr([string]$Address, [string]$Cidr) {
    $net, $bits = $Cidr.Split('/')
    if (-not $bits -or $net -notmatch '^\d{1,3}(\.\d{1,3}){3}$') { return $false }
    $mask = ((1L -shl 32) - 1) -bxor ((1L -shl (32 - [int]$bits)) - 1)
    return ((ConvertTo-IPv4Number $Address) -band $mask) -eq ((ConvertTo-IPv4Number $net) -band $mask)
}

function Test-TailnetOnly($Remote) {
    # Windows shows 100.64.0.0/10 as 100.64.0.0/255.192.0.0.
    $items = @($Remote | Where-Object { $_ })
    if ($items.Count -eq 0) { return $false }
    foreach ($a in $items) {
        if ($a -notmatch '^100\.64\.0\.0/(10|255\.192\.0\.0)$' -and $a -notmatch '^fd7a:115c:a1e0::/48$') { return $false }
    }
    return $true
}

function Get-TailscaleState {
    $ErrorActionPreference = 'Continue'
    if (-not (Test-Path $TsExe)) { return $null }
    $state = [ordered]@{ Version = ''; Backend = ''; Name = ''; Ips = @(); Prefs = $null; Peers = @(); Serve = '' }
    $state.Version = (& $TsExe version 2>$null | Select-Object -First 1)
    try {
        $status = (& $TsExe status --json 2>$null | Out-String) | ConvertFrom-Json -ErrorAction Stop
        $state.Backend = $status.BackendState
        if ($status.Self) { $state.Name = $status.Self.DNSName; $state.Ips = @($status.Self.TailscaleIPs) }
        if ($status.Peer) { $state.Peers = @($status.Peer.PSObject.Properties | ForEach-Object { $_.Value }) }
    } catch {}
    try { $state.Prefs = (& $TsExe debug prefs 2>$null | Out-String) | ConvertFrom-Json -ErrorAction Stop } catch {}
    if ($state.Backend -eq 'Running') { $state.Serve = (& $TsExe serve status 2>&1 | Out-String).Trim() }
    return [pscustomobject]$state
}

function Get-Route([string]$Address) {
    try {
        $found = @(Find-NetRoute -RemoteIPAddress $Address -ErrorAction Stop)
        $local = $found | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_NetIPAddress' } | Select-Object -First 1
        return [pscustomobject]@{ Alias = $found[0].InterfaceAlias; Source = $local.IPAddress }
    } catch { return $null }
}

function Test-Tailscale([string]$Alias, [string]$TsAlias) {
    return ($Alias -like 'Tailscale*') -or ($TsAlias -and $Alias -eq $TsAlias)
}

function Get-OpenRdpRules([int]$Port) {
    # Enabled inbound rules, other than ours, that let any address reach Remote Desktop.
    $rules = @()
    $rules += Get-NetFirewallRule -Group $RdpGroup -PolicyStore ActiveStore -ErrorAction SilentlyContinue
    $rules += Get-NetFirewallPortFilter -PolicyStore ActiveStore -ErrorAction SilentlyContinue |
        Where-Object { @($_.LocalPort) -contains "$Port" } | Get-NetFirewallRule -ErrorAction SilentlyContinue
    return @($rules | Where-Object {
            $_ -and $_.Name -ne $RuleName -and "$($_.Direction)" -eq 'Inbound' -and "$($_.Action)" -eq 'Allow' -and
            "$($_.Enabled)" -eq 'True'
        } | Sort-Object -Property Name -Unique)
}

function Get-OurRule {
    $rule = Get-NetFirewallRule -Name $RuleName -ErrorAction SilentlyContinue
    if (-not $rule) { return $null }
    return [pscustomobject]@{
        Enabled = "$($rule.Enabled)" -eq 'True'
        Remote  = @(($rule | Get-NetFirewallAddressFilter).RemoteAddress)
        Port    = @(($rule | Get-NetFirewallPortFilter).LocalPort)
    }
}

function Test-Elevated {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-UserSid([string]$Account) {
    try { return (New-Object Security.Principal.NTAccount($Account)).Translate([Security.Principal.SecurityIdentifier]).Value }
    catch { return $null }
}

function Test-Member([string]$GroupSid, [string]$UserSid) {
    try { return [bool](Get-LocalGroupMember -SID $GroupSid -ErrorAction Stop | Where-Object { $_.SID.Value -eq $UserSid }) }
    catch { return $null }
}

function Get-AcTimeoutSeconds([string]$Setting) {
    # STANDBYIDLE or HIBERNATEIDLE on mains power, in seconds (0 = never). powercfg's words depend on the
    # language, so read the numbers: the last two are the AC and the DC values.
    $ErrorActionPreference = 'Continue'
    $text = powercfg /query SCHEME_CURRENT SUB_SLEEP $Setting 2>$null | Out-String
    $values = [regex]::Matches($text, '0x[0-9a-fA-F]{8}')
    if ($values.Count -lt 2) { return $null }
    return [Convert]::ToInt64($values[$values.Count - 2].Value, 16)
}

function Show-State {
    $ErrorActionPreference = 'Continue'
    $script:Stops = 0
    $script:Todos = 0
    Write-Host ''
    Write-Host "Remote access report, $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" -ForegroundColor Cyan

    # Windows and the account that logs in from home.
    $win = Get-ItemProperty $WinKey
    if ($win.EditionID -like 'Core*') { Say STOP "Windows $($win.EditionID) (Home) cannot accept Remote Desktop (guide, 'Windows Home')." }
    else { Say OK "Windows edition $($win.EditionID) ($($win.ProductName))" }
    $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
    if ($cs.PartOfDomain) { Say INFO "This PC belongs to the domain $($cs.Domain): its IT may manage the firewall." }
    $account = if ($User) { $User } else { (whoami) }
    $sid = Get-UserSid $account
    if (-not $sid) { Say STOP "Unknown Windows account '$account'." }
    else {
        $isAdmin = Test-Member $AdminsSid $sid
        $isRdp = Test-Member $RdpUsersSid $sid
        if ($isRdp) { Say OK "$account may log in remotely (Remote Desktop Users)" }
        elseif ($isAdmin) { Say OK "$account may log in remotely (administrator)" }
        elseif ($null -eq $isAdmin -or $null -eq $isRdp) { Say INFO "Could not read the local groups; -Apply adds $account to Remote Desktop Users." }
        else { Say TODO "$account may not log in remotely yet: -Apply adds it to Remote Desktop Users." }
    }

    # Tailscale: connected, unattended, and changing nothing in how this PC reaches the robot or the internet.
    $ts = Get-TailscaleState
    $tsAlias = (Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceDescription -like 'Tailscale*' } |
            Select-Object -First 1).Name
    if (-not $ts) { Say TODO 'Tailscale is not installed (guide, step A2).' }
    elseif ($ts.Backend -ne 'Running') { Say TODO "Tailscale $($ts.Version) is installed but not connected (state '$($ts.Backend)'; guide, step A3)." }
    else {
        Say OK "Tailscale $($ts.Version) connected as $($ts.Name) $($ts.Ips -join ' ')"
        $p = $ts.Prefs
        if (-not $p) { Say STOP "Could not read Tailscale's settings (tailscale debug prefs)." }
        else {
            if ($p.RouteAll) { Say STOP "Tailscale accepts other devices' subnet routes: the robot's traffic could leave through Tailscale. Fix: tailscale set --accept-routes=false" }
            else { Say OK "Tailscale ignores other devices' subnet routes" }
            if (@($p.AdvertiseRoutes | Where-Object { $_ }).Count) { Say STOP "This PC offers routes to the tailnet ($($p.AdvertiseRoutes -join ', ')). Fix: tailscale set --advertise-routes=" }
            if ($p.ExitNodeID -or $p.ExitNodeIP) { Say STOP 'This PC sends its internet traffic through an exit node. Fix: tailscale set --exit-node=' }
            if ($p.ShieldsUp) { Say STOP 'Tailscale refuses incoming connections (shields up): Remote Desktop cannot reach this PC.' }
            if ($p.CorpDNS) { Say TODO "Tailscale's DNS is on; this PC does not need it. Fix: tailscale set --accept-dns=false" }
            if ($p.ForceDaemon) { Say OK 'Tailscale runs unattended (connected before anyone logs on)' }
            else { Say TODO 'Tailscale is not unattended: after a restart this PC stays unreachable until someone logs on. Fix: tailscale set --unattended' }
        }
        if ($ts.Serve -and $ts.Serve -notmatch '(?i)no serve config') { Say STOP "tailscale serve or funnel publishes something from this PC: $($ts.Serve)" }
        foreach ($peer in $ts.Peers) {
            foreach ($cidr in @($peer.PrimaryRoutes | Where-Object { $_ -and $_ -ne '0.0.0.0/0' })) {
                if (Test-InIPv4Cidr $RobotHost $cidr) {
                    Say INFO "$($peer.HostName) routes $cidr, which contains the robot's address: keep subnet routes off on this PC."
                }
            }
        }
    }

    # The robot over Ethernet, the internet over Wi-Fi, neither through Tailscale.
    $robot = Get-Route $RobotHost
    if (-not $robot) { Say STOP "No route to the robot at $RobotHost." }
    elseif (Test-Tailscale $robot.Alias $tsAlias) { Say STOP "The robot $RobotHost is routed through Tailscale ($($robot.Alias)). Tell the person at once." }
    elseif (Test-Connection -ComputerName $RobotHost -Count 2 -Quiet -ErrorAction SilentlyContinue) {
        Say OK "Robot $RobotHost via $($robot.Alias) from $($robot.Source), answers ping"
    } else { Say STOP "Robot $RobotHost via $($robot.Alias) from $($robot.Source) does not answer ping (controller off?)." }
    $internet = Get-Route '1.1.1.1'
    if (-not $internet) { Say STOP 'No route to the internet.' }
    elseif (Test-Tailscale $internet.Alias $tsAlias) { Say STOP "Internet traffic goes through Tailscale ($($internet.Alias))." }
    elseif ($robot -and $internet.Alias -eq $robot.Alias) { Say STOP "Internet traffic goes through the robot's adapter ($($internet.Alias)): see docs/devices/dobot_cr3a/minipc-network.md." }
    else { Say OK "Internet via $($internet.Alias) from $($internet.Source) (this address must NOT accept Remote Desktop)" }

    # Windows Firewall and Remote Desktop.
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
    $off = @($profiles | Where-Object { "$($_.Enabled)" -ne 'True' } | ForEach-Object { $_.Name })
    if (-not $profiles.Count -and -not (Test-Elevated)) { Say INFO 'Could not read Windows Firewall without administrator rights; the elevated run (-Apply) checks it.' }
    elseif (-not $profiles.Count) { Say STOP 'Could not read Windows Firewall.' }
    elseif ($off.Count) { Say STOP "Windows Firewall is off for: $($off -join ', '). Remote Desktop would be open to that whole network." }
    else { Say OK 'Windows Firewall on for every network profile' }
    $rdpTcp = Get-ItemProperty $RdpTcpKey -ErrorAction SilentlyContinue
    $port = if ($rdpTcp.PortNumber) { [int]$rdpTcp.PortNumber } else { 3389 }
    $rdpOn = (Get-ItemProperty $TermKey -ErrorAction SilentlyContinue).fDenyTSConnections -eq 0
    $open = Get-OpenRdpRules $port
    foreach ($r in $open) {
        $level = if ($rdpOn) { 'STOP' } else { 'TODO' }
        Say $level "Firewall rule '$($r.DisplayName)' lets any network reach Remote Desktop (port $port); -Apply turns it off."
    }
    $ours = Get-OurRule
    $oursOk = $ours -and $ours.Enabled -and (@($ours.Port) -contains "$port") -and (Test-TailnetOnly $ours.Remote)
    if (-not $rdpOn) { Say TODO 'Remote Desktop is off (guide, step A5).' }
    else {
        if (-not $oursOk) { Say TODO "Remote Desktop is on but Tailscale cannot reach it yet (rule $RuleName missing or wrong): -Apply." }
        elseif (-not $open.Count) { Say OK "Remote Desktop on (port $port), reachable only from Tailscale addresses" }
        if ($rdpTcp.UserAuthentication -ne 1) { Say STOP 'Remote Desktop accepts connections before the password (no Network Level Authentication): -Apply.' }
        $svc = Get-Service TermService -ErrorAction SilentlyContinue
        if ("$($svc.Status)" -ne 'Running') { Say STOP "The Remote Desktop service is $($svc.Status)." }
    }

    # Awake, and the ROaaS agent left alone.
    $sleep = Get-AcTimeoutSeconds STANDBYIDLE
    $hibernate = Get-AcTimeoutSeconds HIBERNATEIDLE
    if ($sleep -eq 0 -and -not $hibernate) { Say OK 'The PC never sleeps on mains power' }
    else { Say TODO "The PC may sleep on mains power (sleep after $sleep s, hibernate after $hibernate s): -Apply sets both to never." }
    $agent = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine -match $AgentPattern })
    if ($agent.Count) { Say INFO 'The ROaaS agent is running: leave its window alone.' }
    else { Say INFO 'The ROaaS agent is not running.' }

    Write-Host ''
    if ($script:Stops) { Write-Host "RESULT: $($script:Stops) STOP line(s). Do not go on: show this report to the person." -ForegroundColor Red }
    elseif ($script:Todos) { Write-Host "RESULT: no STOP, $($script:Todos) TODO line(s) still to do." -ForegroundColor Yellow }
    else { Write-Host 'RESULT: remote access ready.' -ForegroundColor Green }
}

function Invoke-Apply {
    $win = Get-ItemProperty $WinKey
    if ($win.EditionID -like 'Core*') { Write-Host "Windows $($win.EditionID) (Home) cannot accept Remote Desktop. Nothing changed." -ForegroundColor Red; return }
    $ts = Get-TailscaleState
    if (-not $ts -or $ts.Backend -ne 'Running') { Write-Host 'Connect Tailscale first (guide, step A3). Nothing changed.' -ForegroundColor Red; return }
    $p = $ts.Prefs
    if (-not $p -or $p.RouteAll -or @($p.AdvertiseRoutes | Where-Object { $_ }).Count -or $p.ExitNodeID -or $p.ExitNodeIP -or $p.ShieldsUp) {
        Write-Host "Tailscale's settings are not the guide's (see the report). Nothing changed." -ForegroundColor Red; Show-State; return
    }
    $off = @(Get-NetFirewallProfile -PolicyStore ActiveStore | Where-Object { "$($_.Enabled)" -ne 'True' })
    if ($off.Count) { Write-Host 'Windows Firewall is off for some network. Nothing changed.' -ForegroundColor Red; Show-State; return }
    $account = if ($User) { $User } else { (whoami) }
    $rdpTcp = Get-ItemProperty $RdpTcpKey
    $port = if ($rdpTcp.PortNumber) { [int]$rdpTcp.PortNumber } else { 3389 }

    try {
        $ErrorActionPreference = 'Stop'
        # 1. Only Tailscale addresses may reach Remote Desktop: our rule in, every other allow rule for it off.
        Remove-NetFirewallRule -Name $RuleName -ErrorAction SilentlyContinue
        New-NetFirewallRule -Name $RuleName -DisplayName 'ROaaS: Remote Desktop from Tailscale only (D40)' -Direction Inbound `
            -Action Allow -Protocol TCP -LocalPort $port -RemoteAddress $TailnetRanges -Profile Any | Out-Null
        Write-Host "Firewall rule ${RuleName}: TCP $port from $($TailnetRanges -join ', ') only"
        foreach ($r in (Get-OpenRdpRules $port)) {
            try { Disable-NetFirewallRule -Name $r.Name; Write-Host "Turned off the firewall rule '$($r.DisplayName)'" }
            catch { Write-Host "Could not turn off '$($r.DisplayName)' (a domain policy?): $($_.Exception.Message)" -ForegroundColor Red }
        }
        if ((Get-OpenRdpRules $port).Count) {
            Write-Host 'A rule still opens Remote Desktop to every network: Remote Desktop NOT turned on.' -ForegroundColor Red
            return
        }
        # 2. Remote Desktop on, password first (Network Level Authentication).
        Set-ItemProperty $RdpTcpKey -Name UserAuthentication -Value 1
        Set-ItemProperty $TermKey -Name fDenyTSConnections -Value 0
        if ("$((Get-Service TermService).Status)" -ne 'Running') { Start-Service TermService }
        Write-Host 'Remote Desktop on, with Network Level Authentication'
        # 3. The account that logs in from home.
        try { Add-LocalGroupMember -SID $RdpUsersSid -Member $account; Write-Host "$account added to Remote Desktop Users" }
        catch {
            if ($_.Exception.GetType().Name -eq 'MemberExistsException') { Write-Host "$account is already in Remote Desktop Users" }
            else { Write-Host "Could not add $account to Remote Desktop Users: $($_.Exception.Message)" -ForegroundColor Red }
        }
        # 4. Never asleep on mains power: asleep, the PC drops off Tailscale (and the agent goes offline).
        if ((Get-AcTimeoutSeconds STANDBYIDLE) -ne 0) { powercfg /change standby-timeout-ac 0; Write-Host 'Sleep on mains power: never' }
        if (Get-AcTimeoutSeconds HIBERNATEIDLE) { powercfg /change hibernate-timeout-ac 0; Write-Host 'Hibernate on mains power: never' }
    } catch {
        Write-Host "FAILED: $($_.Exception.Message)" -ForegroundColor Red
    } finally {
        Show-State
    }
}

function Invoke-Remove {
    Set-ItemProperty $TermKey -Name fDenyTSConnections -Value 1
    Remove-NetFirewallRule -Name $RuleName -ErrorAction SilentlyContinue
    Write-Host "Remote Desktop off, rule $RuleName removed. Tailscale stays: remove it from Settings > Apps, and the"
    Write-Host 'machine from the Tailscale admin console.'
    Show-State
}

if ($Apply -and $Remove) { Write-Host 'Use -Apply or -Remove, not both.' -ForegroundColor Red; exit 2 }
if (-not ($Apply -or $Remove)) { Show-State; exit 0 }

if (-not (Test-Elevated)) {
    Write-Host 'This needs an elevated PowerShell (Run as administrator).' -ForegroundColor Red
    exit 1
}
if ($Log) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Log) | Out-Null
    Start-Transcript -Path $Log -Force | Out-Null
}
try { if ($Apply) { Invoke-Apply } else { Invoke-Remove } }
finally { if ($Log) { Stop-Transcript | Out-Null } }
