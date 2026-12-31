$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Pace is not set up yet (.venv\Scripts\python.exe not found)." -ForegroundColor Red
    Write-Host "Run .\scripts\setup.ps1 first."
    exit 1
}

$ModelName = "tinyasr"
$ModelDir = Join-Path $Root $ModelName
foreach ($Req in @("tinyasr.dll", "en-ru-uk.tzf.gz", "silero_vad.onnx.gz")) {
    if (-not (Test-Path (Join-Path $ModelDir $Req))) {
        Write-Host "TinyASR file missing: $ModelDir\$Req" -ForegroundColor Red
        Write-Host "Run .\scripts\setup.ps1 first."
        exit 1
    }
}

$PublicDir = Join-Path $Root "public"
if (-not (Test-Path (Join-Path $PublicDir "index.html"))) {
    throw "Frontend assets not found at $PublicDir\index.html."
}

$AssetsDir = Join-Path $Root "assets"
$IconPath = Join-Path $AssetsDir "pace.ico"
if (-not (Test-Path $IconPath)) {
    Write-Host "Generating assets\pace.ico..." -ForegroundColor Cyan
    & $Python -m app.icon
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to generate assets\pace.ico."
    }
}

& $Python -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "PyInstaller is not installed in .venv." -ForegroundColor Red
    Write-Host "Run .\scripts\setup.ps1 first."
    exit 1
}

$PyArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onedir",
    "--noconsole",
    "--noupx",
    "--name", "Pace",
    "--collect-all", "webview",
    "--hidden-import", "_cffi_backend",
    "--hidden-import", "websockets",
    "--hidden-import", "segno",
    "--hidden-import", "app.server",
    "--hidden-import", "app.scripts_store",
    "--hidden-import", "pypdf",
    "--hidden-import", "app.models",
    "--hidden-import", "app.tinyasr_engine",
    "--hidden-import", "app.wireless",
    "--hidden-import", "app.network",
    "--hidden-import", "app.keepawake",
    "--hidden-import", "app.paths",
    "--add-data", "public;public",
    "--add-data", "$ModelName\en-ru-uk.tzf.gz;$ModelName",
    "--add-data", "$ModelName\silero_vad.onnx.gz;$ModelName",
    "--add-data", "$ModelName\tinyasr.h;$ModelName",
    "--add-data", "$ModelName\LICENSE;$ModelName",
    "--add-binary", "$ModelName\tinyasr.dll;$ModelName"
)

if (Test-Path $IconPath) {
    $PyArgs += @("--icon", "assets\pace.ico")
}
if (Test-Path $AssetsDir) {
    $PyArgs += @("--add-data", "assets;assets")
}

$PyArgs += (Join-Path $Root "app\main.py")

Write-Host "Building Pace with PyInstaller (TinyASR INT4)..." -ForegroundColor Cyan
& $Python @PyArgs
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed with exit code $LASTEXITCODE."
}

$ExePath = Join-Path $Root "dist\Pace\Pace.exe"
if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found after build: $ExePath"
}

Write-Host ""
Write-Host "Build succeeded!" -ForegroundColor Green
Write-Host "  Executable: $ExePath"
Write-Host "  Note: Distribute the entire dist\Pace folder (not just Pace.exe)."
