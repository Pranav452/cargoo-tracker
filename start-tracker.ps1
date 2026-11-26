# Starts the cargoo-tracker backend (uvicorn :8000) + ngrok static domain, and keeps both alive.
# Intended to be launched at logon by the "CargooTracker" scheduled task (see register-tracker-task.ps1).
# ngrok uses the authtoken already saved in its own config (%LOCALAPPDATA%\ngrok\ngrok.yml) or $env:NGROK_AUTHTOKEN.
$ErrorActionPreference = 'Continue'
$root    = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root 'backend'
$python  = Join-Path $backend 'venv\Scripts\python.exe'
$logDir  = Join-Path $backend 'logs'
$domain  = if ($env:TRACKER_NGROK_DOMAIN) { $env:TRACKER_NGROK_DOMAIN } else { 'sighlike-kenton-unrefinedly.ngrok-free.dev' }
New-Item -ItemType Directory -Force $logDir | Out-Null

$ngrok = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
if (-not $ngrok) {
    $fallback = Join-Path $env:USERPROFILE 'Downloads\ngrok-v3-stable-windows-amd64\ngrok.exe'
    if (Test-Path $fallback) { $ngrok = $fallback }
}

function Write-Log($msg) { "$(Get-Date -Format s) $msg" | Add-Content (Join-Path $logDir 'supervisor.log') }

function Start-Uvicorn {
    Write-Log 'starting uvicorn'
    Start-Process -FilePath $python -ArgumentList '-m','uvicorn','main:app','--host','0.0.0.0','--port','8000' `
        -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logDir 'uvicorn.out.log') -RedirectStandardError (Join-Path $logDir 'uvicorn.err.log')
}

function Start-Ngrok {
    if (-not $ngrok) { Write-Log 'ngrok not found; tunnel not started'; return $null }
    Write-Log "starting ngrok for $domain"
    Start-Process -FilePath $ngrok -ArgumentList 'http',"--url=$domain",'8000','--log','stdout' `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir 'ngrok.log') -RedirectStandardError (Join-Path $logDir 'ngrok.err.log')
}

# Free port 8000 if a stale instance is listening.
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object {
    Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
}
Get-Process ngrok -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

$uv = Start-Uvicorn
Start-Sleep 5
$ng = Start-Ngrok

# Supervise: restart whichever process dies, and restart uvicorn if /health stops answering.
$fails = 0
while ($true) {
    Start-Sleep 30
    if ($uv.HasExited) { Write-Log "uvicorn exited ($($uv.ExitCode))"; $uv = Start-Uvicorn; $fails = 0; continue }
    if ($ng -and $ng.HasExited) { Write-Log "ngrok exited ($($ng.ExitCode))"; Start-Sleep 10; $ng = Start-Ngrok }
    try { Invoke-WebRequest 'http://127.0.0.1:8000/health' -UseBasicParsing -TimeoutSec 20 | Out-Null; $fails = 0 }
    catch {
        $fails++
        if ($fails -ge 4) {  # ~2 min unhealthy (a scrape can hold the lock for a while)
            Write-Log 'health check failing; restarting uvicorn'
            Stop-Process -Id $uv.Id -Force -ErrorAction SilentlyContinue
            $uv = Start-Uvicorn; $fails = 0
        }
    }
}
