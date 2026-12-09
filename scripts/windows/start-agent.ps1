# Starts the lab agent on the real CR3A (decision D31). The approval mode:
#   - on-site (default): every job waits for `ENABLE <code>` typed in this window;
#   - email (D35): no ENABLE; a job runs once the operator approves it from the email's link, after a 10 s warning.
# Chosen with -Approval, or else by the file C:\roaas\approval-mode.txt (one word: on-site or email), so that the
# shortcuts never need to change:   Set-Content C:\roaas\approval-mode.txt email
# Automatic mode (D27) is never started by this script.
#
# Started at logon by the shortcut that install-autostart.ps1 puts in the Startup folder, or by hand:
#   powershell -NoExit -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\start-agent.ps1

param(
    [string]$RobotInfo = 'C:\dobot_kit\robot_info_cr3a.json',
    [string]$RobotHost = '192.168.5.1',
    [string]$KeysDir = 'C:\dobot_kit\keys',
    [string]$Out = 'C:\roaas\episodes',
    [int]$WaitSeconds = 0,                  # at logon: give the Wi-Fi and the controller time to come up
    [ValidateSet('', 'on-site', 'email')][string]$Approval = '',
    [string]$ModeFile = 'C:\roaas\approval-mode.txt'
)

if (-not $Approval) {
    $Approval = if (Test-Path $ModeFile) { (Get-Content $ModeFile -TotalCount 1).Trim().ToLower() } else { 'on-site' }
    if ($Approval -notin @('on-site', 'email')) {
        Write-Host "$ModeFile says '$Approval': it must be on-site or email." -ForegroundColor Red
        return
    }
}

$Host.UI.RawUI.WindowTitle = 'ROaaS agent - approvals appear here'
. (Join-Path $PSScriptRoot 'roaas-env.ps1')
if (-not $env:ROAAS_LAB_TOKEN) { return }

# Two agents with the same token replace each other's connection endlessly: start only one.
$running = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine -match '(?i)roaas(\.exe|\.cli)?"?\s+agent(\s|$)'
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
if ($Approval -eq 'email') {
    Write-Host 'ROaaS agent, real robot, APPROVAL BY EMAIL: no ENABLE. A job you approve from the email starts here' -ForegroundColor Cyan
    Write-Host 'by itself after a 10 s warning.' -ForegroundColor Cyan
} else {
    Write-Host 'ROaaS agent, real robot, on-site approval. A funded job waits here for ENABLE <code>.' -ForegroundColor Cyan
}
Write-Host 'Before anyone enters the cell: roaas ops pause (in a "ROaaS ops" window). Ctrl+C stops the agent.' -ForegroundColor Cyan
Write-Host ''
roaas agent --cloud $env:ROAAS_CLOUD --robot-info $RobotInfo --host $RobotHost --live --keys-dir $KeysDir --out $Out --approval $Approval
Write-Host ''
Write-Host "The agent stopped. To start it again: $PSCommandPath" -ForegroundColor Yellow
