<#
.SYNOPSIS
  CHiPS-RAG runner for Windows (PowerShell).

.DESCRIPTION
  Wraps a globally-installed PM2 (install once with `npm install -g pm2`). Starts
  the selection gateway on :3000, which auto-launches all three pipelines
  (Flask 5001-5003 + Node UI 3001-3003).

.EXAMPLE
  .\run.ps1 install     # one-time: install Python (uv) + Node deps
  .\run.ps1 start       # start the whole stack (development mode)
  .\run.ps1 start -Prod # start in production mode
  .\run.ps1 status
  .\run.ps1 logs
  .\run.ps1 restart
  .\run.ps1 stop
#>
param(
  [Parameter(Position = 0)]
  [ValidateSet('install', 'start', 'stop', 'restart', 'status', 'logs', 'help')]
  [string]$Action = 'help',
  [switch]$Prod
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Set-Location $Root

# pm2 is a globally-installed process manager (npm install -g pm2), or vendored in selection/node_modules.
function Pm2 {
  param([string[]]$Pm2Args)
  if (Get-Command 'pm2.cmd' -ErrorAction SilentlyContinue) {
    & pm2.cmd @Pm2Args
  } elseif (Test-Path "$Root\selection\node_modules\pm2\bin\pm2") {
    & node "$Root\selection\node_modules\pm2\bin\pm2" @Pm2Args
  } else {
    & pm2 @Pm2Args
  }
}

function Require-Cmd([string]$name, [string]$hint) {
  if (-not (Get-Command $name -ErrorAction SilentlyContinue)) {
    throw "'$name' not found on PATH. $hint"
  }
}

function Require-Pm2 {
  if (-not (Get-Command 'pm2' -ErrorAction SilentlyContinue) -and
      -not (Get-Command 'pm2.cmd' -ErrorAction SilentlyContinue) -and
      -not (Test-Path "$Root\selection\node_modules\pm2\bin\pm2")) {
    throw "'pm2' not found on PATH. Install it once with:  npm install -g pm2"
  }
}

function Check-Env {
  if (-not (Test-Path (Join-Path $Root '.env'))) {
    Write-Warning "No .env at repo root. Copy .env.example to .env and set at least:"
    Write-Warning "  JWT_SECRET, the <BOT>_ADMIN_PASSWORD seeds, and the SARVAM_API_KEY_* keys."
  }
}

switch ($Action) {
  'install' {
    Require-Cmd 'node' 'Install Node.js 18+ (https://nodejs.org).'
    Require-Cmd 'uv'   'Install uv (https://docs.astral.sh/uv/).'
    Write-Host '==> uv sync (Python env -> .venv)' -ForegroundColor Cyan
    uv sync
    Write-Host '==> npm install (selection gateway)' -ForegroundColor Cyan
    Push-Location (Join-Path $Root 'selection');            npm install; Pop-Location
    Write-Host '==> npm install (pipeline UI + nodemailer)' -ForegroundColor Cyan
    Push-Location (Join-Path $Root 'core\05_webui\nodejs'); npm install; Pop-Location
    if (-not (Get-Command pm2 -ErrorAction SilentlyContinue)) {
      Write-Host '==> npm install -g pm2 (process manager)' -ForegroundColor Cyan
      npm install -g pm2
    }
    # Prove the native-backed imports load — catches the "installed but OCR
    # doesn't work" case now, not mid-ingest. On Windows a failure here is
    # almost always a missing Visual C++ Redistributable.
    Write-Host '==> Verifying native imports (cv2, fitz, numpy, easyocr)...' -ForegroundColor Cyan
    uv run python -c "import numpy, cv2, fitz, easyocr; print('   OK')"
    if ($LASTEXITCODE -ne 0) {
      Write-Warning 'A native import failed. On Windows this is usually a missing Visual C++ Redistributable (2015-2022).'
      Write-Warning 'Install it, then re-run .\run.ps1 install:'
      Write-Warning '  winget install Microsoft.VCRedist.2015+.x64'
      throw 'native import verification failed'
    }
    Write-Host 'Dependencies installed.' -ForegroundColor Green
  }
  'start' {
    Require-Cmd 'node' 'Install Node.js 18+.'
    Require-Pm2
    Check-Env
    if ($Prod) { Pm2 @('start', 'ecosystem.config.js', '--env', 'production') }
    else       { Pm2 @('start', 'ecosystem.config.js') }
    Pm2 @('list')
    Write-Host ''
    Write-Host 'Open  http://localhost:3000   (public workspace selection - each bot logs in separately)' -ForegroundColor Green
    Write-Host 'Default bot admin: admin / changeme123  (set <BOT>_ADMIN_PASSWORD to change; BOT = CHIPS/FG/FG2)' -ForegroundColor Green
  }
  'restart' { Require-Pm2; Pm2 @('restart', 'ecosystem.config.js', '--update-env'); Pm2 @('list') }
  'status'  { Require-Pm2; Pm2 @('list') }
  'logs'    { Require-Pm2; Pm2 @('logs', 'selection') }
  'stop'    {
    Require-Pm2
    try { Pm2 @('delete', 'all') } catch {}
    try { Pm2 @('kill') }          catch {}
    Write-Host 'Stack stopped.' -ForegroundColor Green
  }
  default {
    Write-Host 'CHiPS-RAG runner (Windows)' -ForegroundColor Cyan
    Write-Host '  .\run.ps1 install      install Python (uv) + Node deps (one-time)'
    Write-Host '  .\run.ps1 start        start the stack (add -Prod for production mode)'
    Write-Host '  .\run.ps1 status       list processes'
    Write-Host '  .\run.ps1 logs         tail the gateway log'
    Write-Host '  .\run.ps1 restart      restart, re-reading .env'
    Write-Host '  .\run.ps1 stop         stop everything'
  }
}
