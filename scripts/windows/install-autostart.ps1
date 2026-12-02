# Sets up the lab PC so that, after a restart and the Windows logon, everything is ready (decision D31):
#   - Startup folder: "ROaaS agent", which runs start-agent.ps1 in a visible window (approvals need it);
#   - Desktop: "ROaaS agent" (to start it by hand) and "ROaaS ops" (a window with roaas ready to use).
# No administrator rights needed. To undo: install-autostart.ps1 -Remove
#
#   powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\install-autostart.ps1

param([switch]$Remove)

$startAgent = Join-Path $PSScriptRoot 'start-agent.ps1'
$roaasEnv = Join-Path $PSScriptRoot 'roaas-env.ps1'
$startup = [Environment]::GetFolderPath('Startup')
$desktop = [Environment]::GetFolderPath('Desktop')
$links = @{
    (Join-Path $startup 'ROaaS agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`" -WaitSeconds 30"
    (Join-Path $desktop 'ROaaS agent.lnk') = "-NoExit -ExecutionPolicy Bypass -File `"$startAgent`""
    (Join-Path $desktop 'ROaaS ops.lnk')   = "-NoExit -ExecutionPolicy Bypass -Command `". '$roaasEnv'`""
}

if ($Remove) {
    foreach ($path in $links.Keys) { if (Test-Path $path) { Remove-Item $path; Write-Host "Removed $path" } }
    return
}
if (-not (Test-Path (Join-Path $env:LOCALAPPDATA 'roaas\lab-token.xml'))) {
    Write-Host "Save the lab token first: $(Join-Path $PSScriptRoot 'save-lab-token.ps1')" -ForegroundColor Red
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
