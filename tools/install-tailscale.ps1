$ErrorActionPreference = 'Stop'

$msi = Join-Path $PSScriptRoot '..\runtime\tailscale\tailscale-setup-1.106.6-amd64.msi'
$msi = [System.IO.Path]::GetFullPath($msi)
if (-not (Test-Path -LiteralPath $msi)) {
    Write-Host "Missing Tailscale installer: $msi"
    exit 1
}
try {
    Unblock-File -LiteralPath $msi -ErrorAction Stop
}
catch {
    Write-Host "Warning: could not remove the download mark from the installer: $($_.Exception.Message)"
}

Write-Host 'Starting Tailscale installation. Approve the Windows UAC prompt if it appears.'
$arguments = '/i "{0}" /qn /norestart' -f $msi
$process = Start-Process -FilePath 'msiexec.exe' -ArgumentList $arguments -Verb RunAs -PassThru -Wait
if ($process.ExitCode -ne 0) {
    Write-Host "Tailscale installer exit code: $($process.ExitCode)"
    exit $process.ExitCode
}

Write-Host 'Tailscale installed.'
$ipn = 'C:\Program Files\Tailscale\tailscale-ipn.exe'
if (Test-Path -LiteralPath $ipn) {
    Start-Process -FilePath $ipn | Out-Null
    Write-Host 'Opened Tailscale login window. Sign in to the same tailnet as the other player.'
}
else {
    Write-Host 'Open Tailscale from the Start menu and sign in to the same tailnet as the other player.'
}
