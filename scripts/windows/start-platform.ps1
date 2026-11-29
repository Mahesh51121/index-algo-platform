# Index Research & Paper-Trading Platform: set up (first run) and start on Windows.
#
# Run it by double-clicking start-platform.cmd, or from PowerShell:
#   powershell -ExecutionPolicy Bypass -File start-platform.ps1
#
# What it does:
#   1. checks for Git and Docker Desktop (offers to install them with winget);
#   2. starts Docker Desktop if it is not running;
#   3. clones the project into %USERPROFILE%\index-algo-platform, or updates it with git pull;
#   4. on the first run, creates .env with random passwords and tokens, and asks for your Kite
#      API key and secret (optional; you can add them later);
#   5. builds and starts everything with docker compose, then opens the dashboard.
# Paper trading only: the platform never places real orders.

param(
    [string]$Dir = (Join-Path $env:USERPROFILE "index-algo-platform"),
    [string]$Repo = "https://github.com/Mahesh51121/index-algo-platform.git"
)

# Native commands (git, docker) report through exit codes, which are checked after each call.
# "Stop" would make Windows PowerShell 5.1 treat their progress output on stderr as errors.
$ErrorActionPreference = "Continue"

function Say($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Fail($text) {
    Write-Host ""
    Write-Host $text -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}
function Has($cmd) { return [bool](Get-Command $cmd -ErrorAction SilentlyContinue) }
function NewSecret {
    $bytes = New-Object byte[] 32
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    return (($bytes | ForEach-Object { $_.ToString("x2") }) -join "")
}
function DockerRunning {
    cmd /c "docker info >nul 2>&1"
    return ($LASTEXITCODE -eq 0)
}
function RefreshPath {
    $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [System.Environment]::GetEnvironmentVariable("Path", "User")
}

# --- 1. Git and Docker -------------------------------------------------------------------
Say "Checking Git and Docker Desktop"
if (-not (Has "git")) {
    if (-not (Has "winget")) { Fail "Git is not installed. Install it from https://git-scm.com/download/win and run this again." }
    $answer = Read-Host "Git is not installed. Install it now with winget? (y/n)"
    if ($answer -ne "y") { Fail "Git is needed. Install it from https://git-scm.com/download/win and run this again." }
    winget install --id Git.Git -e --accept-source-agreements --accept-package-agreements
    RefreshPath
    if (-not (Has "git")) { Fail "Git was installed but is not on PATH yet. Close this window and run the script again." }
}
if (-not (Has "docker")) {
    if (-not (Has "winget")) { Fail "Docker Desktop is not installed. Install it from https://www.docker.com/products/docker-desktop/ , restart Windows, and run this again." }
    $answer = Read-Host "Docker Desktop is not installed. Install it now with winget? (y/n)"
    if ($answer -ne "y") { Fail "Docker Desktop is needed. Install it from https://www.docker.com/products/docker-desktop/ and run this again." }
    winget install --id Docker.DockerDesktop -e --accept-source-agreements --accept-package-agreements
    Fail ("Docker Desktop was installed. Restart Windows, open Docker Desktop once and accept its terms " +
          "(allow WSL 2 if asked), then run this script again.")
}

# --- 2. Docker engine ----------------------------------------------------------------------
if (-not (DockerRunning)) {
    Say "Starting Docker Desktop (this can take a minute or two)"
    $exe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $exe) { Start-Process $exe }
    $deadline = (Get-Date).AddMinutes(4)
    $up = $false
    while (-not $up -and (Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $up = DockerRunning
    }
    if (-not $up) { Fail "Docker Desktop did not start. Open it from the Start menu, wait until it says it is running, then run this again." }
}

# --- 3. Code -------------------------------------------------------------------------------
if (Test-Path (Join-Path $Dir ".git")) {
    Say "Updating the code in $Dir"
    git -C $Dir pull --ff-only
    if ($LASTEXITCODE -ne 0) { Write-Host "Could not update (local changes?). Continuing with the code you have." -ForegroundColor Yellow }
} else {
    Say "Downloading the code into $Dir"
    git -c core.autocrlf=false clone $Repo $Dir
    if ($LASTEXITCODE -ne 0) { Fail "git clone failed. Check your internet connection and that $Repo opens in a browser." }
}
Set-Location $Dir

# --- 4. Settings (.env) ----------------------------------------------------------------------
$envFile = Join-Path $Dir ".env"
$firstRun = -not (Test-Path $envFile)
if ($firstRun) {
    Say "Creating your settings file (.env)"
    $lines = Get-Content (Join-Path $Dir ".env.example")
    $operator = NewSecret
    $values = @{
        "POSTGRES_PASSWORD"  = (NewSecret)
        "API_VIEWER_TOKEN"   = (NewSecret)
        "API_OPERATOR_TOKEN" = $operator
    }
    Write-Host "Kite Connect API key and secret come from https://developers.kite.trade (your app's page)."
    Write-Host "Press Enter to skip; you can add them to .env later."
    $key = Read-Host "Kite API key"
    if ($key) {
        $secure = Read-Host "Kite API secret (hidden)" -AsSecureString
        $secret = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
        $values["KITE_API_KEY"] = $key.Trim()
        $values["KITE_API_SECRET"] = $secret.Trim()
        $values["KITE_DATA_PROVIDER_ENABLED"] = "true"
        $values["APP_MODE"] = "LIVE"
        $values["LIVE_MARKET_DATA_ENABLED"] = "true"
    }
    $out = foreach ($line in $lines) {
        $name = ($line -split "=", 2)[0].Trim()
        if ($values.ContainsKey($name)) { "$name=$($values[$name])" } else { $line }
    }
    # LF line endings and no byte-order mark, so Docker and Python read it cleanly.
    [System.IO.File]::WriteAllText($envFile, (($out -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ""
    Write-Host "Your dashboard sign-in (operator) token is:" -ForegroundColor Green
    Write-Host "  $operator" -ForegroundColor Green
    Write-Host "Save it in a password manager. It is also in $envFile (API_OPERATOR_TOKEN)."
    Write-Host "Never share .env or paste it into a chat."
}

# --- 5. Start -------------------------------------------------------------------------------
Say "Building and starting (the first time takes several minutes)"
docker compose up -d --build
if ($LASTEXITCODE -ne 0) { Fail "docker compose failed. Scroll up for the error, or run: docker compose logs --tail 100" }

$port = "8080"
$portLine = Get-Content $envFile | Where-Object { $_ -match "^FRONTEND_PORT=" } | Select-Object -First 1
if ($portLine) { $port = ($portLine -split "=", 2)[1].Trim() }
$url = "http://127.0.0.1:$port"

Say "Waiting for the dashboard at $url"
$ok = $false
for ($i = 0; $i -lt 60 -and -not $ok; $i++) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop "$url/api/v1/system/health"
        if ($r.StatusCode -eq 200) { $ok = $true }
    } catch { Start-Sleep -Seconds 3 }
}
if (-not $ok) { Fail "The dashboard did not answer. Check: docker compose ps   and   docker compose logs backend --tail 100" }

Start-Process $url
Write-Host ""
Write-Host "Running. Dashboard: $url" -ForegroundColor Green
Write-Host "Sign in with the operator token (API_OPERATOR_TOKEN in .env)."
Write-Host "Kite app redirect URL to set at developers.kite.trade:"
Write-Host "  $url/api/v1/providers/kite/callback"
Write-Host "Each trading day: open the dashboard, then Overview > Log in to Kite. Guide: docs\DAILY_RUN.md"
Write-Host "To stop everything: docker compose stop   (in $Dir)"
Read-Host "Press Enter to close this window (the platform keeps running)"
