# Saves the lab token once, for this Windows user on this PC (decision D31).
#
# The token is encrypted with Windows DPAPI (Export-Clixml of a SecureString): only the same user, on the same PC,
# can decrypt it. It is kept outside the repository, in %LOCALAPPDATA%\roaas\lab-token.xml. Run again to replace it
# (for example after the token is rotated); delete that file to forget it.
#
#   powershell -ExecutionPolicy Bypass -File C:\roaas\scripts\windows\save-lab-token.ps1

$dir = Join-Path $env:LOCALAPPDATA 'roaas'
$file = Join-Path $dir 'lab-token.xml'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$secure = Read-Host 'LAB_TOKEN (paste it; nothing is shown)' -AsSecureString
if ($secure.Length -eq 0) {
    Write-Host 'Empty token: nothing saved.' -ForegroundColor Red
    exit 1
}
$secure | Export-Clixml -Path $file
Write-Host "Saved, encrypted for $env:USERNAME on this PC: $file" -ForegroundColor Green
Write-Host 'Check it from a new "ROaaS ops" window: roaas ops queue'
