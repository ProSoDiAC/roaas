# Makes the current PowerShell window ready for roaas (decision D31): the Python environment, the lab token and the
# cloud's address. Dot-source it:   . C:\roaas\scripts\windows\roaas-env.ps1
# The "ROaaS ops" shortcut on the desktop opens a window that has already done this.

$roaasRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)          # C:\roaas
$tokenFile = Join-Path $env:LOCALAPPDATA 'roaas\lab-token.xml'
$activate = Join-Path $roaasRoot 'provider\.venv\Scripts\Activate.ps1'

if (-not (Test-Path $activate)) {
    Write-Host "No Python environment at $activate (see docs/setup/minipc-agent-brief.md)." -ForegroundColor Red
    return
}
. $activate
if (-not (Test-Path $tokenFile)) {
    Write-Host "No saved lab token. Run once: $PSScriptRoot\save-lab-token.ps1" -ForegroundColor Red
    return
}
$labToken = Import-Clixml -Path $tokenFile
$env:ROAAS_LAB_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [Runtime.InteropServices.Marshal]::SecureStringToBSTR($labToken))
Remove-Variable labToken
if (-not $env:ROAAS_CLOUD) { $env:ROAAS_CLOUD = 'https://roaas.roaas-cloud.workers.dev' }
Write-Host "roaas ready: environment active, lab token loaded, cloud $env:ROAAS_CLOUD" -ForegroundColor Green
Write-Host 'Try: roaas ops status    roaas ops queue    roaas ops proposals'
