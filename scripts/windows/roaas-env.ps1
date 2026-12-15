# Makes the current PowerShell window ready for roaas (decision D31): the Python environment, the lab token and the
# cloud's address. Dot-source it:   . C:\roaas\scripts\windows\roaas-env.ps1
# The "ROaaS ops" shortcut on the desktop opens a window that has already done this.
# A second device on this PC (D42): set $RoaasRobot first, e.g.  $RoaasRobot = 'modalai_starling_2'; . <this file>
# (the "ROaaS drone ops" shortcut does): its own lab token and its own job API.

$roaasRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)          # C:\roaas
if (-not $RoaasRobot) { $RoaasRobot = 'dobot_cr3a' }
$roaasClouds = @{
    'dobot_cr3a'         = 'https://roaas.roaas-cloud.workers.dev'
    'modalai_starling_2' = 'https://roaas-starling.roaas-cloud.workers.dev'
}
if (-not $roaasClouds.ContainsKey($RoaasRobot)) {
    Write-Host "Unknown device '$RoaasRobot' (known: $($roaasClouds.Keys -join ', '))." -ForegroundColor Red
    return
}
# The CR3A's token keeps the file name it always had; another device's has its id in the name.
$tokenName = if ($RoaasRobot -eq 'dobot_cr3a') { 'lab-token.xml' } else { "lab-token-$RoaasRobot.xml" }
$tokenFile = Join-Path $env:LOCALAPPDATA "roaas\$tokenName"
$activate = Join-Path $roaasRoot 'provider\.venv\Scripts\Activate.ps1'

if (-not (Test-Path $activate)) {
    Write-Host "No Python environment at $activate (see docs/setup/minipc-agent-brief.md)." -ForegroundColor Red
    return
}
. $activate
if (-not (Test-Path $tokenFile)) {
    $robotArg = if ($RoaasRobot -eq 'dobot_cr3a') { '' } else { " -Robot $RoaasRobot" }
    Write-Host "No saved lab token for $RoaasRobot. Run once: $PSScriptRoot\save-lab-token.ps1$robotArg" -ForegroundColor Red
    return
}
$labToken = Import-Clixml -Path $tokenFile
$env:ROAAS_LAB_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($labToken))
Remove-Variable labToken
if (-not $env:ROAAS_CLOUD) { $env:ROAAS_CLOUD = $roaasClouds[$RoaasRobot] }
$env:ROAAS_ROBOT = $RoaasRobot
Write-Host "roaas ready for $RoaasRobot`: environment active, lab token loaded, cloud $env:ROAAS_CLOUD" -ForegroundColor Green
Write-Host 'Try: roaas ops status    roaas ops queue    roaas ops proposals'
