$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Pace is not set up yet (.venv\Scripts\python.exe not found)." -ForegroundColor Red
    Write-Host "Run .\scripts\setup.ps1 first."
    exit 1
}

$ModelName = "sherpa-onnx-streaming-zipformer-en-2023-06-26"
$ModelDir = Join-Path $Root $ModelName
foreach ($Req in @("tokens.txt", "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx", "decoder-epoch-99-avg-1-chunk-16-left-128.onnx", "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx")) {
    if (-not (Test-Path (Join-Path $ModelDir $Req))) {
        Write-Host "Zipformer model file missing: $ModelDir\$Req" -ForegroundColor Red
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

& $Python -c "import sherpa_onnx" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "sherpa-onnx is not installed in .venv." -ForegroundColor Red
    Write-Host "Run .\scripts\setup.ps1 first."
    exit 1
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
    "--collect-all", "sherpa_onnx",
    "--hidden-import", "_cffi_backend",
    "--hidden-import", "websockets",
    "--hidden-import", "segno",
    "--hidden-import", "app.server",
    "--hidden-import", "app.scripts_store",
    "--hidden-import", "pypdf",
    "--hidden-import", "app.models",
    "--hidden-import", "app.wireless",
    "--hidden-import", "app.network",
    "--hidden-import", "app.keepawake",
    "--hidden-import", "app.paths",
    "--add-data", "public;public",
    "--add-data", "$ModelName;$ModelName"
)

if (Test-Path $IconPath) {
    $PyArgs += @("--icon", "assets\pace.ico")
}
if (Test-Path $AssetsDir) {
    $PyArgs += @("--add-data", "assets;assets")
}

$PyArgs += (Join-Path $Root "app\main.py")

Write-Host "Building Pace with PyInstaller (sherpa-onnx Streaming Zipformer int8)..." -ForegroundColor Cyan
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
