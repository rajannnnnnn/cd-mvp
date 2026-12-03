# One-step update of a local stack to the latest code: pull, run the database migrations, rebuild every part, rebuild the phones simulator, show the addresses.
# Run it from the repository folder (right-click the file > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File scripts\update.ps1 )
#   -NoPull   do not run `git pull` (you already pulled, for example with GitHub Desktop)
# Your settings (deploy\all.env, deploy\<part>\.env, tools\meta-sim\.env) and your data (database, simulator phones) are not touched: only the code and the images change.
param([switch]$NoPull)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

if (-not $NoPull) {
  Write-Host '== Getting the latest code' -ForegroundColor Cyan
  git pull --ff-only
  if ($LASTEXITCODE -ne 0) { throw 'git pull did not finish (you have local changes, or the branch moved). Fix that first, then run this again.' }
}

Write-Host '== Database migrations, then every part (db, web, admin, gateway, agent): this rebuilds the images and takes a few minutes' -ForegroundColor Cyan
& powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 all -Build
if ($LASTEXITCODE -ne 0) { throw 'A part did not start. Read the message above (scripts\logs.ps1 shows the logs).' }

if (Test-Path 'tools\meta-sim\.env') {
  Write-Host '== Phones simulator' -ForegroundColor Cyan
  Push-Location 'tools\meta-sim'
  try { docker compose --env-file .env up -d --build } finally { Pop-Location }
}

Write-Host '== Done. Where things are:' -ForegroundColor Green
& powershell -ExecutionPolicy Bypass -File scripts\info.ps1
Write-Host 'If you use the stand-in payment page: in deploy\web\.env set PAYMENT_PROVIDER=mock (and APP_ENV=dev), then run this script again with -NoPull.' -ForegroundColor Yellow
