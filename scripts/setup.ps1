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

$ModelName = "tinyasr"
$ModelDir = Join-Path $Root $ModelName
$BaseUrl = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models"
$ModelFiles = [ordered]@{
    "en-ru-uk.tzf.gz"    = "5215D4E6C90B9C119F1267862D83833BA5B6EA9C28C5DF4EBEFE4265E26F2F53"
    "silero_vad.onnx.gz" = "4F4FD094F7D05A852D037C5C190C91FD2C0B87047F4F788DA63AD7322E7FBC13"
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

$DllPath = Join-Path $ModelDir "tinyasr.dll"
if (-not (Test-Path $DllPath)) {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Host "tinyasr.dll is missing and Rust (cargo) is not on PATH." -ForegroundColor Red
        Write-Host "Install Rust (minimal profile) + MSVC Build Tools, then re-run .\scripts\setup.ps1."
        exit 1
    }
    $TmpSrc = Join-Path ([IO.Path]::GetTempPath()) ("pace-tinyasr-build-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Force -Path $TmpSrc | Out-Null
    try {
        function Fetch-GitHubDir([string]$ApiPath, [string]$LocalDir) {
            New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
            $Items = Invoke-RestMethod -Uri "https://api.github.com/repos/dkaraush/tinyasr/contents/$ApiPath" -Headers @{"User-Agent"="pace-setup"} -UseBasicParsing
            foreach ($Item in $Items) {
                $Dest = Join-Path $LocalDir $Item.name
                if ($Item.type -eq "dir") {
                    Fetch-GitHubDir $Item.path $Dest
                } else {
                    Invoke-WebRequest -Uri $Item.download_url -OutFile $Dest -UseBasicParsing
                }
            }
        }
        Write-Host "Fetching minimal dkaraush/tinyasr source (no models/)..." -ForegroundColor Cyan
        Invoke-WebRequest -Uri "https://raw.githubusercontent.com/dkaraush/tinyasr/main/Cargo.toml" -OutFile (Join-Path $TmpSrc "Cargo.toml") -UseBasicParsing
        Invoke-WebRequest -Uri "https://raw.githubusercontent.com/dkaraush/tinyasr/main/LICENSE" -OutFile (Join-Path $TmpSrc "LICENSE") -UseBasicParsing
        Fetch-GitHubDir "include" (Join-Path $TmpSrc "include")
        Fetch-GitHubDir "src" (Join-Path $TmpSrc "src")
        Write-Host "Compiling tinyasr.dll (release, c-api, cdylib)..." -ForegroundColor Cyan
        Push-Location $TmpSrc
        try {
            cargo rustc --release --features c-api --lib --crate-type cdylib
            if ($LASTEXITCODE -ne 0) { throw "cargo build failed with exit code $LASTEXITCODE" }
        }
        finally {
            Pop-Location
        }
        Copy-Item -Force (Join-Path $TmpSrc "target\release\tinyasr.dll") $DllPath
        Copy-Item -Force (Join-Path $TmpSrc "include\tinyasr.h") (Join-Path $ModelDir "tinyasr.h")
        Copy-Item -Force (Join-Path $TmpSrc "LICENSE") (Join-Path $ModelDir "LICENSE")
        Write-Host "Built tinyasr.dll successfully." -ForegroundColor Green
    }
    finally {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $TmpSrc
    }
}
else {
    Write-Host "Native library already present at $DllPath." -ForegroundColor Green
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
Write-Host "  Engine:    Telegram TinyASR (INT4)"
Write-Host "  Run app:   .\scripts\run.ps1"
Write-Host "  Build exe: .\scripts\build.ps1"
