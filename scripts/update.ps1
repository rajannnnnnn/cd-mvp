# One-step update of a local stack to the latest code: pull, then for each part run the database migrations or rebuild and restart it, verify it with real calls, rebuild the phones simulator, show the addresses.
# Run it from the repository folder: double-click "Update ChatDeal.cmd" (or right-click this file > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File scripts\update.ps1 )
#   -NoPull   do not run `git pull` (you already pulled, for example with GitHub Desktop)
# Your settings (deploy\all.env, deploy\<part>\.env, tools\meta-sim\.env) and your data (database, simulator phones) are not touched: only the code and the images change.
# A part that fails its verification does not stop the others: every part is tried, then the ones that are NOT done are listed and the script ends with an error.
param([switch]$NoPull)
$ErrorActionPreference = 'Continue'
Set-Location (Join-Path $PSScriptRoot '..')
$deploy = Join-Path (Get-Location) 'deploy'

function Test-Engine { try { $null = docker version --format '{{.Server.Version}}' 2>$null; return ($LASTEXITCODE -eq 0) } catch { return $false } }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Write-Host 'Docker is not installed. Install Docker Desktop first.' -ForegroundColor Red; exit 1 }
if (-not (Test-Engine)) {
  $exe = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe'
  if (Test-Path $exe) { Write-Host 'Starting Docker Desktop (about a minute) ...'; Start-Process $exe }
  for ($i = 0; $i -lt 60 -and -not (Test-Engine); $i++) { Start-Sleep 5 }
  if (-not (Test-Engine)) { Write-Host 'Docker is not running. Open Docker Desktop, wait until it says "running", then run this again.' -ForegroundColor Red; exit 1 }
}

if (-not $NoPull) {
  Write-Host '== Getting the latest code' -ForegroundColor Cyan
  git pull --ff-only
  if ($LASTEXITCODE -ne 0) { Write-Host 'git pull did not finish (you have local changes, or the branch moved). Fix that first, then run this again.' -ForegroundColor Red; exit 1 }
}

# the founder console needs its own four settings; without them it is skipped (not failed): nobody else can fill them in
function Founder-Ready {
  $need = 'FOUNDER_PHONE', 'FOUNDER_EMAIL', 'FOUNDER_TOTP_SECRET', 'ADMIN_EMAIL_FROM'; $have = @{}
  foreach ($f in @((Join-Path $deploy 'all.env'), (Join-Path $deploy 'admin\.env'))) {
    if (Test-Path $f) { foreach ($l in Get-Content $f) { if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $v = $Matches[2].Trim(); if ($v -and -not $v.StartsWith('#')) { $have[$Matches[1]] = $true } } } }
  }
  return -not ($need | Where-Object { -not $have[$_] })
}

$notDone = @(); $done = @()
foreach ($p in 'db', 'web', 'gateway', 'agent', 'admin') {
  if ($p -eq 'admin' -and -not (Founder-Ready)) { Write-Host "`n== admin: skipped (the founder's four settings are not filled in: FOUNDER_PHONE, FOUNDER_EMAIL, FOUNDER_TOTP_SECRET, ADMIN_EMAIL_FROM)" -ForegroundColor Yellow; continue }
  Write-Host "`n== $p" -ForegroundColor Cyan
  & powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 $p -Build
  if ($LASTEXITCODE -eq 0) { $done += $p } else { $notDone += $p }
}

if (Test-Path 'tools\meta-sim\.env') {
  Write-Host "`n== Phones simulator" -ForegroundColor Cyan
  Push-Location 'tools\meta-sim'
  try { docker compose --env-file .env up -d --build } finally { Pop-Location }
}

Write-Host "`n== Where things are:" -ForegroundColor Cyan
& powershell -ExecutionPolicy Bypass -File scripts\info.ps1

Write-Host ''
if ($done.Count) { Write-Host ('Updated and verified: ' + ($done -join ', ')) -ForegroundColor Green }
if ($notDone.Count) {
  Write-Host ('NOT DONE: ' + ($notDone -join ', ') + '. Read the lines marked [FAIL] or DEPLOYMENT NOT DONE above: each says what to fix. Fix it and run this again.') -ForegroundColor Red
  exit 1
}
Write-Host 'Everything is up to date.' -ForegroundColor Green
Write-Host 'Stand-in payment page: in deploy\web\.env set PAYMENT_PROVIDER=mock (and APP_ENV=dev), then run this again with -NoPull.' -ForegroundColor Yellow
