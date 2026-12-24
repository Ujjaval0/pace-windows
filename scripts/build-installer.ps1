$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$ExePath = Join-Path $Root "dist\Pace\Pace.exe"
if (-not (Test-Path $ExePath)) {
    Write-Host "dist\Pace\Pace.exe not found. Run .\scripts\build.ps1 first." -ForegroundColor Red
    exit 1
}

$IssPath = Join-Path $Root "installer\pace.iss"
if (-not (Test-Path $IssPath)) {
    throw "Installer script not found at $IssPath."
}

$IsccCandidates = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
)

$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    $Cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($Cmd) { $Iscc = $Cmd.Source }
}

if (-not $Iscc) {
    Write-Host "Inno Setup 6 (ISCC.exe) is not installed." -ForegroundColor Red
    Write-Host "Install it with: winget install --id JRSoftware.InnoSetup --scope user"
    exit 1
}

Write-Host "Compiling installer with $Iscc..." -ForegroundColor Cyan
& $Iscc $IssPath
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE."
}

$SetupExe = Join-Path $Root "dist\installer\Pace-Setup.exe"
if (-not (Test-Path $SetupExe)) {
    throw "Expected installer not found after compilation: $SetupExe"
}

$SizeMB = [math]::Round(((Get-Item $SetupExe).Length / 1MB), 1)
Write-Host ""
Write-Host "Installer built successfully!" -ForegroundColor Green
Write-Host "  Installer: $SetupExe ($SizeMB MB)"
