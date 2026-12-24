param(
    [switch]$Remove
)

$ErrorActionPreference = 'Stop'

$RuleName = "Pace Wireless Display"
$PortRange = "8770-8779"

$CurrentIdentity = [Security.Principal.WindowsIdentity]::GetCurrent()
$Principal = New-Object Security.Principal.WindowsPrincipal($CurrentIdentity)
$IsAdmin = $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $IsAdmin) {
    Write-Host "Administrator privileges are required to update Windows Defender Firewall rules." -ForegroundColor Red
    Write-Host "Please open PowerShell as Administrator (accept the UAC prompt) and run:" -ForegroundColor Yellow
    if ($Remove) {
        Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Remove"
    }
    else {
        Write-Host "  powershell -ExecutionPolicy Bypass -File `"$PSCommandPath`""
    }
    exit 1
}

if ($Remove) {
    Write-Host "Removing firewall rule '$RuleName'..." -ForegroundColor Cyan
    netsh advfirewall firewall delete rule name="$RuleName" | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Rule '$RuleName' was not found (nothing to remove)." -ForegroundColor Yellow
        exit 0
    }
    Write-Host "Firewall rule '$RuleName' removed." -ForegroundColor Green
    exit 0
}

# Remove any previous copy first so rerunning this script stays idempotent.
netsh advfirewall firewall delete rule name="$RuleName" >$null 2>&1

Write-Host "Adding inbound firewall rule '$RuleName' (TCP $PortRange, Private & Domain profiles)..." -ForegroundColor Cyan
netsh advfirewall firewall add rule name="$RuleName" dir=in action=allow protocol=TCP localport=$PortRange profile=private,domain | Out-Host
if ($LASTEXITCODE -ne 0) {
    throw "Failed to add Windows Defender Firewall rule."
}

Write-Host ""
Write-Host "Done! Phones and tablets on Private/Domain Wi-Fi can reach Pace wireless sharing on TCP $PortRange." -ForegroundColor Green
Write-Host "To remove this rule later, run as Administrator:"
Write-Host "  .\scripts\add-firewall-rule.ps1 -Remove"
