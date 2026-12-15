# Sets up the lab PC so that, after a restart and the Windows logon, everything is ready (decision D31):
#   - Startup folder: "ROaaS agent", which runs start-agent.ps1 in a visible window (approvals need it);
#   - Desktop: "ROaaS agent" (to start it by hand) and "ROaaS ops" (a window with roaas ready to use).
# No administrator rights needed. To undo: install-autostart.ps1 -Remove
#
#   powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\install-autostart.ps1
#
# The drone, a second agent on this PC (D42):  ... install-autostart.ps1 -Robot modalai_starling_2  makes "ROaaS drone
# agent" (Startup and Desktop) and "ROaaS drone ops"; the CR3A's shortcuts stay as they are. -Remove with -Robot
# removes only that device's.

param([switch]$Remove, [ValidateSet('dobot_cr3a', 'modalai_starling_2')][string]$Robot = 'dobot_cr3a')

$startAgent = Join-Path $PSScriptRoot 'start-agent.ps1'
$roaasEnv = Join-Path $PSScriptRoot 'roaas-env.ps1'
$startup = [Environment]::GetFolderPath('Startup')
$desktop = [Environment]::GetFolderPath('Desktop')
if ($Robot -eq 'dobot_cr3a') {
    $links = @{
        (Join-Path $startup 'ROaaS agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`" -WaitSeconds 30"
        (Join-Path $desktop 'ROaaS agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`""
        (Join-Path $desktop 'ROaaS ops.lnk')   = "-NoExit -ExecutionPolicy Bypass -Command `". '$roaasEnv'`""
    }
    $tokenName = 'lab-token.xml'
} else {
    $links = @{
        (Join-Path $startup 'ROaaS drone agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`" -Robot $Robot -WaitSeconds 30"
        (Join-Path $desktop 'ROaaS drone agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`" -Robot $Robot"
        (Join-Path $desktop 'ROaaS drone ops.lnk')   = "-NoExit -ExecutionPolicy Bypass -Command `"`$RoaasRobot = '$Robot'; . '$roaasEnv'`""
    }
    $tokenName = "lab-token-$Robot.xml"
}

if ($Remove) {
    foreach ($path in $links.Keys) { if (Test-Path $path) { Remove-Item $path; Write-Host "Removed $path" } }
    return
}
if (-not (Test-Path (Join-Path $env:LOCALAPPDATA "roaas\$tokenName"))) {
    Write-Host "Save the lab token of $Robot first: $(Join-Path $PSScriptRoot 'save-lab-token.ps1') -Robot $Robot" -ForegroundColor Red
    exit 1
}
$shell = New-Object -ComObject WScript.Shell
foreach ($path in $links.Keys) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $link.Arguments = $links[$path]
    $link.WorkingDirectory = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $link.Save()
    Write-Host "Created $path"
}
Write-Host 'Done. At the next logon the agent starts by itself (after 30 s), in its own window.' -ForegroundColor Green
