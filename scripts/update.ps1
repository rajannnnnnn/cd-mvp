# THE ONE COMMAND for everyone: pull the latest code, then set up (first time) or update (every time after), and verify with real calls. Whatever is pushed must keep working through this command.
# One-step update of a local stack to the latest code: pull, then for each part run the database migrations or rebuild and restart it, verify it with real calls, rebuild the phones simulator, show the addresses.
# Run it from the repository folder: double-click "Update ChatDeal.cmd" (or right-click this file > Run with PowerShell, or:  powershell -ExecutionPolicy Bypass -File scripts\update.ps1 )
#   -NoPull   do not run `git pull` (you already pulled, for example with GitHub Desktop)
# Your settings (deploy\all.env, deploy\<part>\.env, tools\meta-sim\.env) and your data (database, simulator phones) are not touched: only the code and the images change.
# A part that fails its verification does not stop the others: every part is tried, then the ones that are NOT done are listed and the script ends with an error.
param([switch]$NoPull, [string]$LlmKey = '')      # -LlmKey: the model key; saved into deploygent\.env so later runs do not need it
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
  $before = (Get-FileHash $PSCommandPath).Hash
  git pull --ff-only
  if ($LASTEXITCODE -ne 0) { Write-Host 'git pull did not finish (you have local changes, or the branch moved). Fix that first, then run this again.' -ForegroundColor Red; exit 1 }
  if ((Get-FileHash $PSCommandPath).Hash -ne $before) {          # this very script came in with the pull: run the new one, not the copy already loaded
    Write-Host 'The update script itself changed: starting the new one.' -ForegroundColor Yellow
    & powershell -ExecutionPolicy Bypass -File $PSCommandPath -NoPull
    exit $LASTEXITCODE
  }
}

# Every settings file must exist, and every mandatory setting must be filled in, before anything is built. Only the real deploy\<part>\.env
# files are ever read; an .env.example is never used as settings (setup copies it once into a real file, then fills it in).
$names = @(docker ps -a --format '{{.Names}}')
$ownDb = (Test-Path 'deploy\db\.env') -and (Select-String -Path 'deploy\db\.env' -Pattern '^CHATDEAL_DB_MODE=external' -Quiet)
$mandatory = [ordered]@{
  db      = @('DATABASE_URL', 'SYSTEM_DATABASE_URL', 'MIGRATION_DATABASE_URL')
  web     = @('DATABASE_URL', 'SYSTEM_DATABASE_URL', 'JWT_SECRET', 'OTP_SECRET')
  gateway = @('DATABASE_URL', 'SYSTEM_DATABASE_URL', 'META_APP_SECRET', 'META_VERIFY_TOKEN', 'MASTER_KEY')
  agent   = @('DATABASE_URL', 'SYSTEM_DATABASE_URL', 'PRICING_DATABASE_URL', 'LLM_PROVIDER', 'OPENAI_COMPAT_API_KEY')
}
function Get-Setting([string]$part, [string]$key) {      # the part's own file wins over deploy\all.env, as in stack.ps1; a value that is only a comment is empty
  foreach ($f in @("deploy\$part\.env", 'deploy\all.env')) {
    if (Test-Path $f) { foreach ($l in Get-Content $f) { if ($l -match "^$key=(.*)$") { $v = $Matches[1].Trim(); if ($v -and -not $v.StartsWith('#')) { return $v } } } }
  }
  return ''
}
function Missing-Settings {
  $out = @()
  foreach ($p in $mandatory.Keys) {
    if (-not (Test-Path "deploy\$p\.env")) { $out += "deploy\$p\.env (the whole file)"; continue }
    foreach ($k in $mandatory[$p]) { if (-not (Get-Setting $p $k)) { $out += "$k in deploy\$p\.env" } }
  }
  if (-not $ownDb -and -not (Test-Path 'tools\meta-sim\.env')) { $out += 'tools\meta-sim\.env (the whole file)' }
  return $out
}
$miss = @(Missing-Settings | Where-Object { $_ -notlike 'OPENAI_COMPAT_API_KEY*' })      # the AI key is asked for below, on its own
$noDb = -not $ownDb -and ($names -notcontains 'chatdeal-pg')
if ($miss.Count -or $noDb) {
  # Setup makes everything a person does not have to choose (database logins, secrets, the pretend-phone wiring) and keeps what is already
  # there: your data, your keys, your secrets. It is the same step as the first time on a computer.
  if ($noDb) { Write-Host '== No database container on this computer: setting it up (an existing data volume is kept)' -ForegroundColor Cyan }
  else { Write-Host ('== Settings missing: ' + ($miss -join ', ') + '. Making them (nothing that is already set is changed).') -ForegroundColor Cyan }
  $args2 = @(); if ($LlmKey) { $args2 += @('-LlmKey', $LlmKey) }
  if ($noDb -and (Get-NetTCPConnection -LocalPort 5432 -State Listen -ErrorAction SilentlyContinue)) { $args2 += @('-PgPort', '5440'); Write-Host 'Port 5432 is used by another program: the database will use 5440.' -ForegroundColor Yellow }
  & powershell -ExecutionPolicy Bypass -File scripts\fresh-start.ps1 @args2
  exit $LASTEXITCODE
}

function Read-Key([string]$why) {
  Write-Host $why -ForegroundColor Yellow
  $s = Read-Host 'Paste the AI key (an OpenRouter key, it starts with sk-or-) and press Enter' -AsSecureString
  return [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim()
}
function Has-Key {
  foreach ($f in @('deploy\agent\.env', 'deploy\all.env')) {
    if (Test-Path $f) { foreach ($l in Get-Content $f) { if ($l -match '^OPENAI_COMPAT_API_KEY=(.+)$' -and -not $Matches[1].Trim().StartsWith('#') -and $Matches[1].Trim()) { return $true } } }
  }
  return $false
}
function Save-Key([string]$key) {
  $ef = 'deploy\agent\.env'; $lines = @(Get-Content $ef); $hit = $false
  $lines = $lines | ForEach-Object { if ($_ -match '^OPENAI_COMPAT_API_KEY=') { $hit = $true; "OPENAI_COMPAT_API_KEY=$key" } else { $_ } }
  if (-not $hit) { $lines += "OPENAI_COMPAT_API_KEY=$key" }
  [System.IO.File]::WriteAllLines((Resolve-Path $ef), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}
if (-not $LlmKey -and -not (Has-Key)) { $LlmKey = Read-Key 'There is no AI key saved on this computer. The assistant cannot answer customers without one.' }

# a key given on the command line is saved for good (the agent's settings file), so later runs never ask again
if ($LlmKey) { Save-Key $LlmKey; Write-Host 'The model key was saved in deploy\agent\.env.' -ForegroundColor Green }

# Still empty after all that: only a person can give it. Ask here, one setting at a time, and save it in that part's file.
function Save-Setting([string]$part, [string]$key, [string]$value) {
  $f = "deploy\$part\.env"; $lines = @(Get-Content $f); $hit = $false
  $lines = $lines | ForEach-Object { if ($_ -match "^$key=") { $hit = $true; "$key=$value" } else { $_ } }
  if (-not $hit) { $lines += "$key=$value" }
  [System.IO.File]::WriteAllLines((Resolve-Path $f), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
}
foreach ($p in $mandatory.Keys) {
  foreach ($k in $mandatory[$p]) {
    if ($k -eq 'OPENAI_COMPAT_API_KEY' -and (Get-Setting $p 'LLM_PROVIDER') -ne 'openai_compat') { continue }
    if (Get-Setting $p $k) { continue }
    Write-Host "deploy\$p\.env needs $k, and it is empty." -ForegroundColor Yellow
    $s = Read-Host "Paste the value for $k and press Enter (hidden)" -AsSecureString
    $v = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim()
    if (-not $v) { Write-Host "$k is still empty: deploy\$p\.env cannot work without it. Fill it in, then run this again." -ForegroundColor Red; exit 1 }
    Save-Setting $p $k $v; Write-Host "Saved $k in deploy\$p\.env." -ForegroundColor Green
  }
}

# Settings added to the product since this computer was set up: added to each part's file with their default (an existing value is never changed).
foreach ($p in 'db', 'web', 'gateway', 'agent', 'admin') {
  $f = "deploy\$p\.env"; $ex = "deploy\$p\.env.example"
  if (-not ((Test-Path $f) -and (Test-Path $ex))) { continue }
  $have = @{}; foreach ($l in (Get-Content $f) + $(if (Test-Path 'deploy\all.env') { Get-Content 'deploy\all.env' } else { @() })) { if ($l -match '^\s*([A-Z][A-Z0-9_]*)=') { $have[$Matches[1]] = $true } }
  $add = @()
  foreach ($l in Get-Content $ex) {
    if ($l -match '^([A-Z][A-Z0-9_]*)=([^#]*)') {
      $k = $Matches[1]; $v = $Matches[2].Trim()
      if (-not $have[$k] -and $v -and $k -notmatch 'SECRET|PASSWORD|TOKEN|_KEY$|_URL$' -and $k -ne 'APP_ENV') { $add += "$k=$v"; $have[$k] = $true }
    }
  }
  if ($add.Count) {
    [System.IO.File]::AppendAllText((Resolve-Path $f), "`r`n# added by the update (new settings, default values)`r`n" + ($add -join "`r`n") + "`r`n", (New-Object System.Text.UTF8Encoding($false)))
    Write-Host ("New settings added to $f with their defaults: " + (($add | ForEach-Object { $_.Split('=')[0] }) -join ', ')) -ForegroundColor Green
  }
}

# a default that changed (ADR 0070): the writer at medium effort was the old default and took 8-20 s a reply; low is about 1 s
foreach ($f in @('deploy\agent\.env', 'deploy\all.env')) {
  if ((Test-Path $f) -and (Select-String -Path $f -Pattern '^LLM_EFFORT_WRITER=medium\s*$' -Quiet)) {
    $lines = @(Get-Content $f) | ForEach-Object { if ($_ -match '^LLM_EFFORT_WRITER=medium\s*$') { 'LLM_EFFORT_WRITER=low' } else { $_ } }
    [System.IO.File]::WriteAllLines((Resolve-Path $f), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Faster replies: the writer's thinking effort was set to low in $f." -ForegroundColor Green
  }
}

# A computer set up by this command uses the pretend phones (tools\meta-sim), so it is a local (dev) installation. Older setups left the
# templates' APP_ENV=production in place, which refuses the simulator, pictures kept in the database and missing alert email, and stops
# db, web and gateway at their checks. Set them to dev once. (A real server never runs the simulator and is not touched.)
if (Test-Path 'tools\meta-sim\.env') {
  foreach ($p in 'db', 'web', 'gateway', 'agent', 'admin') {
    $f = "deploy\$p\.env"
    if ((Test-Path $f) -and (Select-String -Path $f -Pattern '^APP_ENV=(production|staging)\b' -Quiet)) {
      $lines = @(Get-Content $f) | ForEach-Object { if ($_ -match '^APP_ENV=(production|staging)\b') { 'APP_ENV=dev' } else { $_ } }
      [System.IO.File]::WriteAllLines((Resolve-Path $f), [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
      Write-Host "Local installation: $f set to APP_ENV=dev (it said production, which refuses the pretend phones)." -ForegroundColor Green
    }
  }
}

# the local database container may be stopped (Docker restarted, or someone stopped everything): start it and wait until it takes connections
if (-not $ownDb -and -not (@(docker ps --format '{{.Names}}') -contains 'chatdeal-pg')) {
  Write-Host '== Starting the database' -ForegroundColor Cyan
  docker start chatdeal-pg *> $null
  for ($i = 0; $i -lt 30; $i++) { docker exec chatdeal-pg pg_isready -U postgres *> $null; if ($LASTEXITCODE -eq 0) { break }; Start-Sleep 2 }
  if ($LASTEXITCODE -ne 0) { Write-Host 'The database container did not start. Open Docker Desktop, look at chatdeal-pg, then run this again.' -ForegroundColor Red; exit 1 }
}

# the founder console needs its own four settings; without them it is skipped (not failed): nobody else can fill them in
function Founder-Ready {
  $need = 'FOUNDER_PHONE', 'FOUNDER_EMAIL', 'FOUNDER_TOTP_SECRET', 'ADMIN_EMAIL_FROM'; $have = @{}
  foreach ($f in @((Join-Path $deploy 'all.env'), (Join-Path $deploy 'admin\.env'))) {
    if (Test-Path $f) { foreach ($l in Get-Content $f) { if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $v = $Matches[2].Trim(); if ($v -and -not $v.StartsWith('#')) { $have[$Matches[1]] = $true } } } }
  }
  return -not ($need | Where-Object { -not $have[$_] })
}

# Is this a new version since the last successful update? Then rebuild only the parts whose code changed; if nothing changed, only make sure everything is running and healthy (fast).
$marker = '.chatdeal-deployed'
$head = (git rev-parse HEAD 2>$null | Out-String).Trim()
$old = if (Test-Path $marker) { (Get-Content $marker -TotalCount 1 | Out-String).Trim() } else { '' }
$changed = $null                                    # $null = unknown (first update on this computer): build everything
if ($old -and $head) { $changed = if ($old -eq $head) { @() } else { @(git diff --name-only $old $head 2>$null) } }
function Changed-In([string[]]$prefixes) { foreach ($c in $changed) { foreach ($p in $prefixes) { if ($c -like "$p*") { return $true } } }; return $false }
if ($null -eq $changed) { Write-Host "`nFirst update on this computer: building everything." -ForegroundColor Cyan }
elseif ($old -eq $head) { Write-Host "`nNothing new since the last update: checking that everything is running." -ForegroundColor Cyan }
else { Write-Host "`nA new version came in ($($changed.Count) files changed): updating what changed." -ForegroundColor Cyan }
# What goes into the images: only these paths. A change to tests or documents rebuilds nothing.
$backendChanged  = ($null -eq $changed) -or (Changed-In @('backend/src/', 'backend/migrations/', 'backend/pyproject.toml', 'backend/Dockerfile', 'db/'))
$frontendChanged = ($null -eq $changed) -or [bool]@($changed | Where-Object { $_ -like 'frontend/*' -and $_ -notlike 'frontend/e2e/*' -and $_ -notmatch '\.(test|spec)\.tsx?$' }).Count
# The five parts share ONE backend image: it is built once here (not once per part), and only when its code changed.
$backendBuilt = $true
if ($backendChanged) {
  Write-Host "`n== Building the backend (its code changed)" -ForegroundColor Cyan
  $backendBuilt = $false
  for ($i = 1; $i -le 3 -and -not $backendBuilt; $i++) {
    docker build -t chatdeal-backend:local backend
    if ($LASTEXITCODE -eq 0) { $backendBuilt = $true }
    elseif ($i -lt 3) { Write-Host "   the build did not finish (often a slow connection to Docker Hub): trying again ($($i + 1) of 3)..." -ForegroundColor Yellow; Start-Sleep 5 }
  }
  if (-not $backendBuilt) { Write-Host '[FAIL] the backend could not be built 3 times in a row (above). Usually the internet connection or Docker Hub. Nothing was changed: run this again.' -ForegroundColor Red }
}
function Build-Args([string]$part) {
  if ($part -in 'web', 'admin' -and $frontendChanged) { return @('-BuildOnly', 'site') }      # the website image, only when its code changed
  return @()
}

$notDone = @(); $done = @()
if (Test-Path 'tools\meta-sim\.env') {
  Write-Host "`n== Phones simulator" -ForegroundColor Cyan
  Push-Location 'tools\meta-sim'
  try { if ($null -eq $changed -or (Changed-In @('tools/meta-sim/'))) { docker compose --env-file .env up -d --build } else { docker compose --env-file .env up -d } } finally { Pop-Location }

foreach ($p in 'db', 'web', 'gateway', 'agent', 'admin') {
  if ($p -eq 'admin' -and -not (Founder-Ready)) { Write-Host "`n== admin: skipped (the founder's four settings are not filled in: FOUNDER_PHONE, FOUNDER_EMAIL, FOUNDER_TOTP_SECRET, ADMIN_EMAIL_FROM)" -ForegroundColor Yellow; continue }
  Write-Host "`n== $p" -ForegroundColor Cyan
  if (-not $backendBuilt) { $notDone += $p; Write-Host '   skipped: the backend was not built (above)' -ForegroundColor Red; continue }
  $b = Build-Args $p; if ($b.Count) { Write-Host "   (building its website: that code changed)" -ForegroundColor DarkGray } elseif ($backendChanged) { Write-Host "   (new backend image)" -ForegroundColor DarkGray } else { Write-Host "   (nothing to rebuild)" -ForegroundColor DarkGray }
  if ($p -eq 'agent') {
    $out = & powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 $p @b 2>&1 | Tee-Object -Variable agentOut | Out-Host
    if ($LASTEXITCODE -ne 0 -and ($agentOut | Out-String) -match 'api 401|api 403|Unauthorized|invalid api key|User not found|No auth') {
      $new = Read-Key 'The AI host rejected the key (it is wrong or expired).'
      if ($new) { Save-Key $new; & powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 $p }
    }
  } else {
    & powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 $p @b
  }
  if ($LASTEXITCODE -ne 0) {                         # one more try: a part that was still starting, or a passing network error, is not a failed update
    Write-Host "   [$p] did not pass: trying it once more in 10 s..." -ForegroundColor Yellow; Start-Sleep 10
    & powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 $p @b
  }
  if ($LASTEXITCODE -eq 0) { $done += $p } else { $notDone += $p }
}

}

# Do messages reach the product? The simulator's own "verify webhook" is the real thing Meta does when a callback address is saved: the simulator calls the gateway, signs it, and the gateway must answer.
if (Test-Path 'tools\meta-sim\.env') {
  $simPort = 9100; foreach ($l in Get-Content 'tools\meta-sim\.env') { if ($l -match '^SIM_PORT=(\d+)') { $simPort = [int]$Matches[1] } }
  Write-Host "`n== Messages from the phones to the product" -ForegroundColor Cyan
  $ok = $false; $why = ''
  for ($i = 0; $i -lt 5 -and -not $ok; $i++) {
    try { $r = Invoke-RestMethod -Method Post -Uri "http://localhost:$simPort/sim/api/webhook/verify" -TimeoutSec 20; if ($r.ok) { $ok = $true } else { $why = "the product answered '$($r.got)' (status $($r.status)), the secret or token differs from the simulator's" ; if ($r.error) { $why = $r.error } } } catch { $why = $_.Exception.Message }
    if (-not $ok) { Start-Sleep 4 }
  }
  if ($ok) { Write-Host '[OK  ] a message sent from a phone reaches the product (the callback address answers and the secrets match)' -ForegroundColor Green }
  else { Write-Host "[FAIL] messages from the phones do NOT reach the product: $why. Check that the gateway is running and that RECEIVE_PORT in deploy\gateway\.env is the address in tools\meta-sim\.env (SIM_WEBHOOK_URL)." -ForegroundColor Red; $notDone += 'message path' }
}

Write-Host "`n== Where things are:" -ForegroundColor Cyan
& powershell -ExecutionPolicy Bypass -File scripts\info.ps1

Write-Host ''
if ($done.Count) { Write-Host ('Updated and verified: ' + ($done -join ', ')) -ForegroundColor Green }
if ($notDone.Count) {
  Write-Host ('NOT DONE: ' + ($notDone -join ', ') + '. Read the lines marked [FAIL] or DEPLOYMENT NOT DONE above: each says what to fix. Fix it and run this again.') -ForegroundColor Red
  exit 1
}
if ($head) { Set-Content -Path $marker -Value $head -Encoding ASCII }          # remembered only after a fully successful update, so a failed one is tried again in full
Write-Host 'Everything is up to date.' -ForegroundColor Green
Write-Host 'Stand-in payment page: in deploy\web\.env set PAYMENT_PROVIDER=mock (and APP_ENV=dev), then run this again with -NoPull.' -ForegroundColor Yellow
