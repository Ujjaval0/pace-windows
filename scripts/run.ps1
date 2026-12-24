$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Pace is not set up yet (.venv\Scripts\python.exe not found)." -ForegroundColor Red
    Write-Host "Run .\scripts\setup.ps1 first, then try again."
    exit 1
}

& $Python -m app.main @args
exit $LASTEXITCODE
