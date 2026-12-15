# Starts the lab agent on the real CR3A (decision D31). The approval mode:
#   - on-site (default): every job waits for `ENABLE <code>` typed in this window;
#   - email (D35): no ENABLE; a job runs once the operator approves it from the email's link, after a 10 s warning.
# Chosen with -Approval, or else by the file C:\roaas\approval-mode.txt (one word: on-site or email), so that the
# shortcuts never need to change:   Set-Content C:\roaas\approval-mode.txt email
# Automatic mode (D27) is never started by this script.
#
# Started at logon by the shortcut that install-autostart.ps1 puts in the Startup folder, or by hand:
#   powershell -NoExit -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\start-agent.ps1
#
# The ModalAI Starling 2 (D42, D44) runs as a second agent on the same PC, beside the CR3A's: -Robot modalai_starling_2.
# Its own token (save-lab-token.ps1 -Robot modalai_starling_2), job API, signing key (C:\roaas\keys-starling),
# episodes, and the drone reached over SSH with this user's key (~\.ssh\roaas_starling_ed25519) and over MAVLink (UDP
# 14550). It sells a flight. Its own mode file, C:\roaas\approval-mode-modalai_starling_2.txt (on-site or email, default
# on-site); in either mode no flight starts unless the pilot's transmitter is connected (the agent checks it).

param(
    [ValidateSet('dobot_cr3a', 'modalai_starling_2')][string]$Robot = 'dobot_cr3a',
    [string]$RobotInfo = 'C:\dobot_kit\robot_info_cr3a.json',
    [string]$RobotHost = '192.168.5.1',
    [string]$KeysDir = 'C:\dobot_kit\keys',
    [string]$Out = 'C:\roaas\episodes',
    [string]$SshKey = (Join-Path $HOME '.ssh\roaas_starling_ed25519'),
    [int]$WaitSeconds = 0,                  # at logon: give the Wi-Fi and the controller time to come up
    [ValidateSet('', 'on-site', 'email')][string]$Approval = '',
    [string]$ModeFile = ''
)

$drone = $Robot -eq 'modalai_starling_2'
if ($drone) {
    # the drone's own places, unless given on the command line
    if (-not $PSBoundParameters.ContainsKey('RobotInfo')) { $RobotInfo = 'C:\roaas\starling_info.json' }
    if (-not $PSBoundParameters.ContainsKey('RobotHost')) { $RobotHost = '192.168.44.124' }
    if (-not $PSBoundParameters.ContainsKey('KeysDir')) { $KeysDir = 'C:\roaas\keys-starling' }
    if (-not $PSBoundParameters.ContainsKey('Out')) { $Out = 'C:\roaas\episodes-starling' }
    if (-not (Test-Path $SshKey)) {
        Write-Host "No SSH key for the drone at $SshKey (docs/devices/modalai_starling_2/minipc.md)." -ForegroundColor Red
        return
    }
    if (-not (Test-Path $RobotInfo)) {
        '{"model": "ModalAI Starling 2 (PX4 Developer Kit)", "controller_firmware": "VOXL 2, voxl-suite 1.6.0, PX4 1.14"}' |
            Set-Content -Encoding ascii $RobotInfo
        Write-Host "Wrote $RobotInfo (the drone's description in every manifest)."
    }
}
if (-not $ModeFile) { $ModeFile = if ($drone) { 'C:\roaas\approval-mode-modalai_starling_2.txt' } else { 'C:\roaas\approval-mode.txt' } }
if (-not $Approval) {
    $Approval = if (Test-Path $ModeFile) { (Get-Content $ModeFile -TotalCount 1).Trim().ToLower() } else { 'on-site' }
    if ($Approval -notin @('on-site', 'email')) {
        Write-Host "$ModeFile says '$Approval': it must be on-site or email." -ForegroundColor Red
        return
    }
}

$Host.UI.RawUI.WindowTitle = if ($drone) { 'ROaaS drone agent - approvals appear here' } else { 'ROaaS agent - approvals appear here' }
$RoaasRobot = $Robot
. (Join-Path $PSScriptRoot 'roaas-env.ps1')
if (-not $env:ROAAS_LAB_TOKEN) { return }

# Two agents with the same token replace each other's connection endlessly: start only one per device. An agent with
# no --robot is the CR3A's.
$running = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine -match '(?i)roaas(\.exe|\.cli)?"?\s+agent(\s|$)' -and
    $(if ($_.CommandLine -match '--robot\s+"?([a-z0-9_]+)') { $Matches[1] } else { 'dobot_cr3a' }) -eq $Robot
}
if ($running) {
    Write-Host "An agent is already running (process $(@($running)[0].ProcessId)). Not starting a second one." -ForegroundColor Yellow
    return
}

if ($WaitSeconds -gt 0) {
    Write-Host "Starting in $WaitSeconds s..."
    Start-Sleep -Seconds $WaitSeconds
}
Write-Host ''
if ($drone -and $Approval -eq 'email') {
    Write-Host "ROaaS DRONE agent ($RobotHost), APPROVAL BY EMAIL: no ENABLE. A flight you approve from the email takes off" -ForegroundColor Cyan
    Write-Host 'by itself after a 10 s warning, only if the pilot''s transmitter is connected. The pilot stays at the drone,' -ForegroundColor Cyan
    Write-Host 'transmitter in hand, while the agent is on duty: switching the transmitter off stops new flights.' -ForegroundColor Cyan
} elseif ($drone) {
    Write-Host "ROaaS DRONE agent ($RobotHost), on-site approval. A funded flight waits here for ENABLE <code>:" -ForegroundColor Cyan
    Write-Host 'before typing it: the pilot holds the transmitter, propellers and guards ON, lens caps OFF, the field clear,' -ForegroundColor Cyan
    Write-Host 'the drone on its pad facing the mark. Ctrl+C during a flight: it holds, then lands.' -ForegroundColor Cyan
} elseif ($Approval -eq 'email') {
    Write-Host 'ROaaS agent, real robot, APPROVAL BY EMAIL: no ENABLE. A job you approve from the email starts here' -ForegroundColor Cyan
    Write-Host 'by itself after a 10 s warning.' -ForegroundColor Cyan
} else {
    Write-Host 'ROaaS agent, real robot, on-site approval. A funded job waits here for ENABLE <code>.' -ForegroundColor Cyan
}
if (-not $drone) {
    Write-Host 'Before anyone enters the cell: roaas ops pause (in a "ROaaS ops" window). Ctrl+C stops the agent.' -ForegroundColor Cyan
}
Write-Host ''
if ($drone) {
    roaas agent --cloud $env:ROAAS_CLOUD --robot $Robot --robot-info $RobotInfo --host $RobotHost --live --keys-dir $KeysDir --out $Out --approval $Approval --connection "ssh_key=$SshKey"
} else {
    roaas agent --cloud $env:ROAAS_CLOUD --robot-info $RobotInfo --host $RobotHost --live --keys-dir $KeysDir --out $Out --approval $Approval
}
Write-Host ''
Write-Host "The agent stopped. To start it again: $PSCommandPath$(if ($drone) { " -Robot $Robot" })" -ForegroundColor Yellow
