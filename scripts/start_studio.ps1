<#
.SYNOPSIS
    Launch the Virtual GPU Studio Control Plane (FastAPI on 127.0.0.1:8787)
    and Dark Telemetry Studio UI (Vite on 127.0.0.1:5173) on Windows 11.
.DESCRIPTION
    Starts both loopback-only local servers cleanly with zero hardcoded secrets
    or personal paths. Press Ctrl+C in this window to stop both processes cleanly.
#>

[CmdletBinding()]
param(
    [string]$BindHost = "127.0.0.1",
    [int]$BackendPort = 8787,
    [int]$FrontendPort = 5173,
    [switch]$BackendOnly
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"

if (-not (Test-Path $PythonExe)) {
    throw "Isolated Python 3.12 venv not found at '$PythonExe'. Run: uv venv .venv --python 3.12"
}

if ($BindHost -notin @("127.0.0.1", "localhost", "::1")) {
    throw "Refusing non-loopback BindHost '$BindHost'. Virtual GPU Studio binds to loopback only."
}

$env:STUDIO_HOST = $BindHost
$env:STUDIO_PORT = "$BackendPort"
$env:PYTHONPATH = $BackendDir

Write-Host "Starting Virtual GPU Studio Control Plane on http://${BindHost}:${BackendPort} ..." -ForegroundColor Green
$BackendArgs = @(
    "-m",
    "uvicorn",
    "app.main:app",
    "--app-dir",
    "`"$BackendDir`"",
    "--host",
    $BindHost,
    "--port",
    "$BackendPort"
)
$BackendProc = Start-Process -FilePath $PythonExe `
    -ArgumentList $BackendArgs `
    -WorkingDirectory $BackendDir `
    -NoNewWindow `
    -PassThru

$FrontendProc = $null
try {
    if (-not $BackendOnly) {
        if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
            throw "Frontend node_modules not found. Run: npm --prefix frontend install"
        }
        Write-Host "Starting Dark Telemetry Studio UI on http://${BindHost}:${FrontendPort} ..." -ForegroundColor Cyan
        if ($BindHost -eq "127.0.0.1" -and $FrontendPort -eq 5173) {
            $FrontendArgs = @("run", "dev")
        } else {
            $FrontendArgs = @(
                "exec",
                "--",
                "vite",
                "--host",
                $BindHost,
                "--port",
                "$FrontendPort"
            )
        }
        $FrontendProc = Start-Process -FilePath "npm.cmd" `
            -ArgumentList $FrontendArgs `
            -WorkingDirectory $FrontendDir `
            -NoNewWindow `
            -PassThru
    }

    Write-Host ""
    Write-Host "Virtual GPU Studio is running (loopback only):" -ForegroundColor Green
    Write-Host "  Control Plane API : http://${BindHost}:${BackendPort}/v1/health"
    Write-Host "  Telemetry WS      : ws://${BindHost}:${BackendPort}/ws/telemetry"
    if (-not $BackendOnly) {
        Write-Host "  Studio UI         : http://${BindHost}:${FrontendPort}"
    }
    Write-Host "Press Ctrl+C to stop both services." -ForegroundColor Yellow

    Wait-Process -Id $BackendProc.Id
}
finally {
    Write-Host "Shutting down Virtual GPU Studio..." -ForegroundColor Yellow
    if ($null -ne $FrontendProc -and -not $FrontendProc.HasExited) {
        & taskkill /PID $FrontendProc.Id /T /F 2>$null | Out-Null
        Stop-Process -Id $FrontendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($null -ne $BackendProc -and -not $BackendProc.HasExited) {
        & taskkill /PID $BackendProc.Id /T /F 2>$null | Out-Null
        Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
