$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '"'
    $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -Verb RunAs -Wait -PassThru
    exit $process.ExitCode
}

$python = [System.IO.Path]::GetFullPath(
    (Join-Path $PSScriptRoot '..\runtime\python\python.exe')
)
if (Test-Path -LiteralPath $python) {
    $name = 'Guessron LAN Program'
    Get-NetFirewallRule -Name $name -ErrorAction SilentlyContinue |
        Remove-NetFirewallRule -ErrorAction SilentlyContinue
    New-NetFirewallRule `
        -Name $name `
        -DisplayName 'Guessron LAN Program' `
        -Direction Inbound `
        -Action Allow `
        -Program $python `
        -Profile Any | Out-Null
    Write-Host "Allowed program: $python"
}
else {
    Write-Host "Runtime python not found: $python"
}

$portName = 'Guessron LAN Port 8765'
Get-NetFirewallRule -Name $portName -ErrorAction SilentlyContinue |
    Remove-NetFirewallRule -ErrorAction SilentlyContinue
New-NetFirewallRule `
    -Name $portName `
    -DisplayName 'Guessron LAN Port 8765' `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort 8765 `
    -Profile Any | Out-Null
Write-Host 'Allowed TCP port 8765 on all Windows firewall profiles.'
Write-Host 'You can now create a room and let another PC on the same LAN connect.'
