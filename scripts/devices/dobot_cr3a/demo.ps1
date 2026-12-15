# Exhibition demo on the real CR3A: moves the arm through a short show program (scripts/devices/dobot_cr3a/cr3a_demo.py).
# Nothing to do with Crow or the cloud: no lab token, no job, no recording. The operator types ENABLE once, at the arm.
#
#   powershell -NoExit -ExecutionPolicy Bypass -File C:\roaas\scripts\devices\dobot_cr3a\demo.ps1              # Enter before each cycle
#   powershell -NoExit -ExecutionPolicy Bypass -File C:\roaas\scripts\devices\dobot_cr3a\demo.ps1 -Speed 10    # slow rehearsal
#   powershell -NoExit -ExecutionPolicy Bypass -File C:\roaas\scripts\devices\dobot_cr3a\demo.ps1 -Loop -Pause 5
#   ... demo.ps1 -Program proven                        # only the three waypoints already run on 2026-11-25
#   ... demo.ps1 -Order C:\dobot_kit\order_all_joints_30.json
#
# Before: robot powered, no alarm, TCP mode selected in DobotStudio Pro, DobotStudio Pro disconnected, and the
# "ROaaS agent" window closed (Ctrl+C). After: restart the agent from the desktop shortcut "ROaaS agent".

param(
    [int]$Speed = 30,                       # percent; the script refuses anything above 50
    [ValidateSet('show', 'proven')][string]$Program = 'show',
    [string]$Order = '',
    [switch]$Loop,
    [double]$Pause = 5,
    [string]$RobotHost = '192.168.5.1'
)

$Host.UI.RawUI.WindowTitle = 'CR3A demo - Ctrl+C stops the robot'
$roaasRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path    # C:\roaas

# The agent started at logon (D31) must not talk to the controller at the same time.
$running = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine -match '(?i)roaas(\.exe|\.cli)?"?\s+agent(\s|$)'
}
if ($running) {
    Write-Host "The ROaaS agent is running (process $(@($running)[0].ProcessId))." -ForegroundColor Red
    Write-Host 'Close the "ROaaS agent" window (Ctrl+C), then start the demo again.' -ForegroundColor Red
    Write-Host 'After the demo, restart it from the desktop shortcut "ROaaS agent".' -ForegroundColor Red
    return
}

# Python: the ROaaS environment, else the lab kit's (the demo needs the standard library only).
$python = @((Join-Path $roaasRoot 'provider\.venv\Scripts\python.exe'), 'C:\dobot_kit\.venv\Scripts\python.exe') |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $python) { $python = 'python' }

$demoArgs = @((Join-Path $PSScriptRoot 'cr3a_demo.py'), '--host', $RobotHost, '--live')
if ($Order) { $demoArgs += @('--order', $Order) } else { $demoArgs += @('--program', $Program) }
if ($PSBoundParameters.ContainsKey('Speed') -or -not $Order) { $demoArgs += @('--speed', $Speed) }
if ($Loop) { $demoArgs += @('--loop', '--pause', $Pause) }

Write-Host ''
Write-Host 'CR3A demo on the real robot. Stay at the arm, emergency stop within reach.' -ForegroundColor Cyan
Write-Host ''
& $python @demoArgs
Write-Host ''
Write-Host 'Demo over. To bring the lab back online: the desktop shortcut "ROaaS agent".' -ForegroundColor Yellow
