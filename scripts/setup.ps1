$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "uv is not installed. Install it first with one of these commands:" -ForegroundColor Red
    Write-Host '  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"'
    Write-Host "  winget install astral-sh.uv"
    Write-Host "Then reopen PowerShell and run .\scripts\setup.ps1 again."
    exit 1
}

Write-Host "Creating Python 3.12 virtual environment in .venv..." -ForegroundColor Cyan
uv venv --allow-existing --python 3.12 .venv
if ($LASTEXITCODE -ne 0) {
    throw "Failed to create virtual environment."
}

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Expected Python interpreter not found at $Python"
}

Write-Host "Installing Python dependencies from requirements.txt..." -ForegroundColor Cyan
uv pip install --python $Python -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) {
    throw "Failed to install Python dependencies."
}

$ModelName = "sherpa-onnx-streaming-zipformer-en-2023-06-26"
$ModelDir = Join-Path $Root $ModelName
$BaseUrl = "https://huggingface.co/csukuangfj/$ModelName/resolve/main"
$ModelFiles = [ordered]@{
    "tokens.txt"                                          = "49E3C2646595FD907228B3C6787069658F67B17377C60AEB8619C4551B2316FB"
    "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx"  = "563FDE436D16CF7607CF408CD6B30909819D03162652EF389C2450CED3F45AC1"
    "decoder-epoch-99-avg-1-chunk-16-left-128.onnx"       = "7BF787F90B194B307E5A4AD6A34FADB4E748304C35F78A8D66358A05B13EE6EF"
    "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx"   = "D944208D660D67C8D72CD2ACAEAC971FA5CEB8C80E76C1968148846FEDD6E297"
}

New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ProgressPreference = 'SilentlyContinue'

foreach ($FileName in $ModelFiles.Keys) {
    $ExpectedHash = $ModelFiles[$FileName]
    $Target = Join-Path $ModelDir $FileName
    if (Test-Path $Target) {
        $ActualHash = (Get-FileHash -Algorithm SHA256 -Path $Target).Hash.ToUpperInvariant()
        if ($ActualHash -eq $ExpectedHash) {
            Write-Host "Model file verified (SHA-256): $FileName" -ForegroundColor Green
            continue
        }
        Write-Host "Checksum mismatch for existing $FileName — re-downloading..." -ForegroundColor Yellow
        Remove-Item -Force -Path $Target
    }
    $Downloaded = $false
    for ($Attempt = 1; $Attempt -le 3; $Attempt++) {
        try {
            Write-Host "Downloading $FileName (attempt $Attempt of 3)..." -ForegroundColor Cyan
            Invoke-WebRequest -Uri "$BaseUrl/$FileName" -OutFile $Target -UseBasicParsing
            $ActualHash = (Get-FileHash -Algorithm SHA256 -Path $Target).Hash.ToUpperInvariant()
            if ($ActualHash -ne $ExpectedHash) {
                Remove-Item -Force -Path $Target -ErrorAction SilentlyContinue
                throw "SHA-256 mismatch for $FileName (expected $ExpectedHash, got $ActualHash)."
            }
            $Downloaded = $true
            Write-Host "Verified SHA-256: $FileName" -ForegroundColor Green
            break
        }
        catch {
            if ($Attempt -eq 3) { throw }
            Write-Host "Download failed, retrying: $($_.Exception.Message)" -ForegroundColor Yellow
            Start-Sleep -Seconds 2
        }
    }
    if (-not $Downloaded) {
        throw "Failed to download $FileName."
    }
}

$IconPath = Join-Path $Root "assets\pace.ico"
if (-not (Test-Path $IconPath)) {
    Write-Host "Generating assets\pace.ico..." -ForegroundColor Cyan
    & $Python -m app.icon
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to generate assets\pace.ico."
    }
}
else {
    Write-Host "App icon already present at $IconPath." -ForegroundColor Green
}

Write-Host ""
Write-Host "Pace setup complete!" -ForegroundColor Green
Write-Host "  Engine:    sherpa-onnx Streaming Zipformer (int8)"
Write-Host "  Run app:   .\scripts\run.ps1"
Write-Host "  Build exe: .\scripts\build.ps1"
