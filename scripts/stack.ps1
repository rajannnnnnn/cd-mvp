# Run one part of the product as its own docker compose project (ADR 0025). Same four parts as scripts/stack.sh.
# Usage (from the repository folder):
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 migrate                        run the database migrations (do this first, and after every release)
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 web                       the site, its API and its timer
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 gateway                   the only part that talks to Meta
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 agent                     the ChatDeal AI
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 agent -Service agent -Scale 3     run 3 copies of one service
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 admin                     the founder's console (its own address and sign-in)
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 all                       migrate, then web, admin, gateway and agent: everything on one machine
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 gateway -Only receive,inbound   start only some of a part's services (also with -Action logs | down)
#   ... -Action logs | ps | down           -Build to rebuild the image first
# Every part reads the ONE settings file deploy\.env (copy deploy\.env.example). deploy\<part>\.env.example lists the lines each part uses.
# An older installation's deploy\all.env is moved to deploy\.env once, on its own.
# The parts share the database and nothing else, so you can run any subset, on any machines.   Frontend alone: scripts\dev-frontend.ps1
param(
  [Parameter(Mandatory)][ValidateSet('migrate', 'web', 'gateway', 'agent', 'admin', 'all')][string]$Stack,
  [ValidateSet('up', 'down', 'logs', 'ps')][string]$Action = 'up',
  [string]$Service,
  [string[]]$Only,                          # start / stop / follow only these services of the part, e.g. -Only receive,inbound
  [int]$Scale = 1,
  [switch]$Build,
  [string[]]$BuildOnly                      # build only these services' images first (e.g. -BuildOnly site); the others use the image already on this computer
)
$ErrorActionPreference = 'Stop'
$deploy = Join-Path $PSScriptRoot '..\deploy'
$shared = Join-Path $deploy '.env'      # the one settings file every part reads (ADR 0071)
. (Join-Path $PSScriptRoot 'settings.ps1')
$oldShared = Join-Path $deploy 'all.env'  # its old name
if ((Test-Path $oldShared) -and -not (Test-Path $shared)) { Move-Item $oldShared $shared; Write-Host 'Moved deploy\all.env to deploy\.env (its new name).' -ForegroundColor Yellow }

# Before anything starts: which settings of this part are still empty. Mandatory ones are named so you know what to fill in; nothing is blocked here
# (the part itself prints the exact report if it cannot start, and `python -m salesai doctor <role>` checks everything).
# Layered settings: the shared file first, then the part's own; a later file wins, but an EMPTY value never blanks one set earlier (a part's .env copied from its
# example is full of empty lines, and docker compose would otherwise treat each as "set to nothing" and wipe what you filled in once in deploy\.env).
function Merge-Env([string[]]$files, [string]$part) {
  $o = [ordered]@{}
  foreach ($f in $files) { foreach ($l in [System.IO.File]::ReadAllLines($f)) {
    if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $k = $Matches[1]; $v = $Matches[2]; $t = $v.Trim(); if ($t.StartsWith('#')) { $t = '' }; if ($t -ne '' -or -not $o.Contains($k)) { $o[$k] = $v } } } }
  $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("chatdeal-$part-" + [guid]::NewGuid().ToString('N') + '.env')
  [System.IO.File]::WriteAllLines($tmp, [string[]]@($o.Keys | ForEach-Object { "$_=$($o[$_])" }), (New-Object System.Text.UTF8Encoding($false)))
  return $tmp
}

function Show-EnvReport([string]$part, [string[]]$envFiles) {
  try {
    $db = 'DATABASE_URL', 'SYSTEM_DATABASE_URL'
    $need = @{
      migrate = @('MIGRATION_DATABASE_URL')
      web = $db + @('JWT_SECRET', 'OTP_SECRET')
      gateway = $db + @('META_APP_SECRET', 'META_VERIFY_TOKEN', 'MASTER_KEY')
      agent = $db + @('PRICING_DATABASE_URL', 'LLM_PROVIDER')
      admin = $db + @('CONSOLE_DATABASE_URL', 'ADMIN_JWT_SECRET', 'MASTER_KEY', 'JWT_SECRET', 'OTP_SECRET', 'ADMIN_ALLOWED_ORIGINS', 'FOUNDER_PHONE', 'FOUNDER_EMAIL', 'FOUNDER_TOTP_SECRET', 'ADMIN_EMAIL_FROM')
    }
    $nice = @{
      web = 'ALLOWED_ORIGINS', 'INVOICE_SELLER_NAME', 'ALERT_EMAIL_TO', 'SMTP_HOST'
      gateway = 'META_APP_ID', 'META_CONFIG_ID', 'PLATFORM_SENDER_PHONE_NUMBER_ID', 'PLATFORM_WA_ACCESS_TOKEN'
      agent = 'OPENAI_COMPAT_API_KEY', 'ANTHROPIC_API_KEY'
      admin = @(); migrate = @()
    }
    $values = @{}
    foreach ($line in ($envFiles | ForEach-Object { Get-Content $_ })) { if ($line -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $k = $Matches[1]; $v = ($Matches[2].Trim() -replace '\s+#.*$', '') -replace '^"(.*)"$', '$1'; if ($v.StartsWith('#')) { $v = '' }; if ($v -or -not $values.ContainsKey($k)) { $values[$k] = $v } } }
    $missing = @($need[$part] | Where-Object { -not $values[$_] })
    $optional = @($nice[$part] | Where-Object { -not $values[$_] })
    if ($part -eq 'agent' -and $values['LLM_PROVIDER'] -eq 'openai_compat' -and -not $values['OPENAI_COMPAT_API_KEY']) { $missing += 'OPENAI_COMPAT_API_KEY (the model key)' }
    if ($part -eq 'agent' -and $values['LLM_PROVIDER'] -eq 'anthropic' -and -not $values['ANTHROPIC_API_KEY']) { $missing += 'ANTHROPIC_API_KEY (the model key)' }
    if ($missing.Count -gt 0) { Write-Host "[$part] MANDATORY and still empty: $($missing -join ', ')" -ForegroundColor Yellow }
    else { Write-Host "[$part] all mandatory settings are filled in." -ForegroundColor Green }
    if ($optional.Count -gt 0) { Write-Host "[$part] optional / needed later (not blocking): $($optional -join ', ')" }
  } catch { Write-Host "[$part] could not read the settings file for the report: $($_.Exception.Message)" }
}

# A deployment is not done when the containers start: it is done when the part has really talked to what it depends on. After every `up`, each part runs the product's own
# check (`python -m salesai doctor <role> --deploy`): a login to the database with each of its logins, every migration applied, and, for the agent, a REAL call to the model with the
# configured key (the stand-in model fails it), for the gateway Meta reachable and the platform token accepted. Any failure stops here with a non-zero exit. There is no way to skip it.
function Wait-Part($base, [int]$seconds = 600) {      # a database far away (another region) makes the start-up checks slower
  $end = (Get-Date).AddSeconds($seconds)
  while ($true) {
    $ids = @(docker @base ps -q --all | Where-Object { $_ })
    $bad = @(); $wait = @()
    foreach ($id in $ids) {
      $s = (docker inspect -f '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.Name}}' $id) -split '\|'
      if ($s[0] -ne 'running') { $bad += "$($s[2]) is $($s[0])" } elseif ($s[1] -and $s[1] -ne 'healthy') { $wait += "$($s[2]) ($($s[1]))" }
    }
    if ($ids.Count -eq 0) { return @{ ok = $false; why = 'no container is running' } }
    if ($bad.Count) { return @{ ok = $false; why = ($bad -join ', ') } }
    if (-not $wait.Count) { return @{ ok = $true } }
    if ((Get-Date) -gt $end) { return @{ ok = $false; why = "not healthy after $seconds s: $($wait -join ', ')" } }
    Start-Sleep -Seconds 3
  }
}

function Test-Deployment([string]$part, [string[]]$base) {
  # Each container checks what it depends on BEFORE it serves (the database with each login, the migrations, and for its role the model,
  # S3, Meta or the simulator: real calls, ADR 0071); a failed check stops that container and Docker starts it again later. So here it is
  # enough to wait until every container is healthy. One that is not prints its own report: shown below.
  Write-Host "[$part] waiting for its containers to pass their own start-up checks..." -ForegroundColor Cyan
  if ($part -eq 'migrate') { if ($LASTEXITCODE -ne 0) { throw "DEPLOYMENT NOT DONE: [migrate] the migrations or the database checks failed (above)." }; Write-Host "[migrate] verified." -ForegroundColor Green; return }
  $w = Wait-Part $base
  if (-not $w.ok) {
    foreach ($id in @(docker @base ps -q --all | Where-Object { $_ })) {
      $st = (docker inspect -f '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.Name}}' $id) -split '\|'
      if ($st[0] -ne 'running' -or ($st[1] -and $st[1] -ne 'healthy')) { Write-Host "--- $($st[2].TrimStart('/')): its last lines" -ForegroundColor Yellow; docker logs --tail 25 $id 2>&1 | ForEach-Object { "$_" } }
    }
    throw "DEPLOYMENT NOT DONE: [$part] $($w.why). It keeps retrying by itself and comes up as soon as what it says above is fixed."
  }
  Write-Host "[$part] verified." -ForegroundColor Green
}

# A build asks Docker Hub about the base image even when everything is cached: a slow or dropped connection there must not fail a
# deploy, so a build is tried up to 3 times before it counts as failed.
function Invoke-Build([string[]]$cmd) {
  for ($i = 1; $i -le 3; $i++) {
    docker @cmd
    if ($LASTEXITCODE -eq 0) { return }
    if ($i -lt 3) { Write-Host "   the build did not finish (often a slow connection to Docker Hub): trying again ($($i + 1) of 3)..." -ForegroundColor Yellow; Start-Sleep 5 }
  }
  throw "DEPLOYMENT NOT DONE: the image could not be built 3 times in a row (above). Usually the internet connection or Docker Hub: run this again."
}

function Invoke-Part([string]$part) {
  $dir = Join-Path $deploy $part
  $envFile = Join-Path $dir '.env'
  $files = @(); if (Test-Path $shared) { $files += $shared }      # the ONE settings file (ADR 0071); an .env.example is never read
  if ($files.Count -eq 0) { throw "Missing deploy\.env. Run the one command (scripts\update.ps1): it asks for the keys and writes it." }
  Show-EnvReport $part $files
  $merged = $null
  $envArg = if ($files.Count -gt 1) { $merged = Merge-Env $files $part; $merged } else { $files[0] }
  $base = @('compose', '--env-file', (Get-ComposeSettings $envArg), '-f', (Join-Path $dir 'docker-compose.yml'))
  try {
  switch ($Action) {
    'up' {
      if ($Build) { Invoke-Build ($base + @('build')) } elseif ($BuildOnly) { Invoke-Build ($base + @('build') + $BuildOnly) }
      if ($part -eq 'migrate') { docker @base run --rm migrate }
      else { $a = @('up', '-d', '--force-recreate'); if (-not ($Build -or $BuildOnly)) { $a += '--no-build' }; if ($Service) { $a += @('--scale', "$Service=$Scale") }; if ($Only) { $a += $Only }; docker @base @a }
      if ($LASTEXITCODE -ne 0) { throw "DEPLOYMENT NOT DONE: [$part] docker could not start it (above)." }
      if ($Only) { Write-Host "[$part] only some services were started (-Only): the verification is skipped; run this part again without -Only to verify it." -ForegroundColor Yellow }
      else { Test-Deployment $part $base }
    }
    'down' { if ($part -ne 'migrate') { if ($Only) { docker @base stop @Only } else { docker @base down } } }
    'logs' { if ($part -ne 'migrate') { $l = @('logs', '-f', '--tail', '50'); if ($Only) { $l += $Only }; docker @base @l } }
    'ps'   { if ($part -ne 'migrate') { docker @base ps } }
  }
  } finally { if ($merged) { Remove-Item -LiteralPath $merged -ErrorAction SilentlyContinue } }      # the merged copy holds every secret: it never outlives the command
}

if ($Stack -eq 'all') {
  $order = if ($Action -eq 'down') { @('agent', 'gateway', 'admin', 'web') } else { @('migrate', 'web', 'admin', 'gateway', 'agent') }
  foreach ($p in $order) { Write-Host "== $p =="; Invoke-Part $p }
} else { Invoke-Part $Stack }
if ($Action -eq 'up') { & (Join-Path $PSScriptRoot 'info.ps1') -Quiet }      # every start ends with the same clear picture: addresses, ports, database, model
