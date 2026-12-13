# THE ONE COMMAND behind chatdeal.ps1 (ADR 0071). Simple on purpose:
#   1. on the develop-v2 branch, pull
#   2. ONE settings file, deploy\.env (never an .env.example). The keys only a person has are asked for together, at the start:
#      the LLM API key, the database URL, the S3 bucket name, the S3 access key, the S3 secret key. Everything else is made here.
#   3. code changed since the last build (a pull brought something, or the first run): remove the containers and images and build once,
#      properly. Nothing changed: recreate the containers from the images already here with the current settings (seconds, no build).
#   4. every container checks what it depends on before it starts (database, model, S3, Meta or the simulator): it never runs half-working.
#   5. the simulator (a separate plugin standing in for Meta) is started and a message from a pretend phone must reach the product.
# Building needs no keys: an image is only code. The keys are read when a container starts.
#   -NoPull   do not pull (you already did)        -LlmKey <key>   the LLM API key (saved; later runs do not ask)
#   -MigrateOnly   only the database: asks for the database URL alone, makes the database, its logins and the tables, and stops
param([switch]$NoPull, [string]$LlmKey = '', [switch]$MigrateOnly)
$ErrorActionPreference = 'Continue'
Set-Location (Join-Path $PSScriptRoot '..')
[Environment]::CurrentDirectory = (Get-Location).Path
$Branch = 'develop-v2'
$all = 'deploy\.env'
. (Join-Path $PSScriptRoot 'settings.ps1')
if ((Test-Path 'deploy\all.env') -and -not (Test-Path $all)) { Move-Item 'deploy\all.env' $all; Write-Host 'Moved deploy\all.env to deploy\.env (its new name).' -ForegroundColor Yellow }
$utf8 = New-Object System.Text.UTF8Encoding($false)          # no byte-order mark: docker compose would read it as part of the first key
function Say($m, $c = 'Cyan') { Write-Host $m -ForegroundColor $c }
$PartNote = @{ migrate = 'the database: tables and logins'; web = 'the shop app, its API and its timers'; gateway = 'WhatsApp in and out'
               agent = 'the AI that reads and replies'; admin = 'the founder console' }
function Section($title, $note = '', $c = 'Cyan') {     # one full-width banner per step, so each part stands out in a long run
  $rule = '=' * 72
  Write-Host ''; Write-Host $rule -ForegroundColor $c
  Write-Host ('  ' + $title.ToUpper() + $(if ($note) { '   ' + $note } else { '' })) -ForegroundColor $c
  Write-Host $rule -ForegroundColor $c
}

# ---------------------------------------------------------------- Docker running
function Test-Engine { try { $null = docker version --format '{{.Server.Version}}' 2>$null; return ($LASTEXITCODE -eq 0) } catch { return $false } }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Say 'Docker is not installed. Install Docker Desktop first.' 'Red'; exit 1 }
if (-not (Test-Engine)) {
  $exe = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe'
  if (Test-Path $exe) { Say 'Starting Docker Desktop (about a minute) ...'; Start-Process $exe }
  for ($i = 0; $i -lt 60 -and -not (Test-Engine); $i++) { Start-Sleep 5 }
  if (-not (Test-Engine)) { Say 'Docker is not running. Open Docker Desktop, wait until it says "running", then run this again.' 'Red'; exit 1 }
}

# ---------------------------------------------------------------- 1. the branch, then pull
$cur = (git rev-parse --abbrev-ref HEAD 2>$null | Out-String).Trim()
if ($cur -ne $Branch) {
  Say "Switching to the $Branch branch (this folder was on $cur)." 'Yellow'
  git fetch origin $Branch 2>&1 | Out-Null
  git checkout $Branch 2>&1 | Out-Null
  if ($LASTEXITCODE -ne 0) { git checkout -b $Branch "origin/$Branch" 2>&1 | Out-Null }
  if ((git rev-parse --abbrev-ref HEAD 2>$null | Out-String).Trim() -ne $Branch) { Say "Could not switch to ${Branch}: local changes are in the way." 'Red'; exit 1 }
}
if (-not $NoPull) {
  Section 'Getting the latest code'
  $before = (Get-FileHash $PSCommandPath).Hash
  git pull --ff-only
  if ($LASTEXITCODE -ne 0) { Say 'git pull did not finish (local changes, or the branch moved). Fix that first, then run this again.' 'Red'; exit 1 }
  if ((Get-FileHash $PSCommandPath).Hash -ne $before) {       # this very script came in with the pull: run the new one
    Say 'The update script itself changed: starting the new one.' 'Yellow'
    $a = @('-NoPull'); if ($LlmKey) { $a += @('-LlmKey', $LlmKey) }; if ($MigrateOnly) { $a += '-MigrateOnly' }
    & powershell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath @a
    exit $LASTEXITCODE
  }
}
$head = (git rev-parse HEAD 2>$null | Out-String).Trim()

# ---------------------------------------------------------------- 2. ONE settings file
function Read-All {
  $o = [ordered]@{}
  if (Test-Path $all) { foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path $all))) {
    if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $k = $Matches[1]; $v = $Matches[2].Trim(); if ($v.StartsWith('#')) { $v = '' }; $v = ($v -replace '\s+#.*$', '') -replace '^"(.*)"$', '$1'; $o[$k] = $v } } }
  return $o
}
function Get-S([string]$k) { $v = $script:S[$k]; if ($v) { return [string]$v } else { return '' } }
function Set-S([string]$k, [string]$v) { $script:S[$k] = $v; $script:dirty = $true }
function Save-All {      # always in the layout of deploy\.env.example: groups, order and same-line notes (ADR 0081)
  Write-Settings (Join-Path (Get-Location) $all) $script:S 'deploy\.env.example'
  $script:dirty = $false
}
$S = Read-All; $dirty = $false
# The console's admins were FOUNDER_PHONE / _EMAIL / _TOTP_SECRET (ADR 0056); they are admin 1 now (ADR 0085). An older file is renamed once, values kept;
# admin 1 gets the username 'founder' until a person changes it.
foreach ($p in 'PHONE', 'EMAIL', 'TOTP_SECRET') { if (-not (Get-S "ADMIN_1_$p") -and (Get-S "FOUNDER_$p")) { Set-S "ADMIN_1_$p" (Get-S "FOUNDER_$p") } }
if ((Get-S 'ADMIN_1_PHONE') -and -not (Get-S 'ADMIN_1_USERNAME')) { Set-S 'ADMIN_1_USERNAME' 'founder' }

# Older installations kept settings in deploy\<part>\.env, and those won over deploy\.env, so a value put in the common file was
# silently ignored. Bring in once what the one file does not have yet (the one file always wins), then put the old files aside.
$old = @('migrate', 'web', 'gateway', 'agent', 'admin') | Where-Object { Test-Path "deploy\$_\.env" }
if ($old) {
  foreach ($p in $old) {
    foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path "deploy\$p\.env"))) {
      if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') { $k = $Matches[1]; $v = ($Matches[2].Trim() -replace '\s+#.*$', '') -replace '^"(.*)"$', '$1'; if ($v -and -not $v.StartsWith('#') -and -not (Get-S $k) -and -not ($k -eq 'MIGRATION_DATABASE_URL' -and $v -match '://app_')) { Set-S $k $v } }
    }
  }
  Save-All
  $aside = "deploy\.old-settings\$(Get-Date -Format 'yyyyMMdd-HHmmss')"; New-Item -ItemType Directory -Force $aside | Out-Null
  foreach ($p in $old) { Move-Item "deploy\$p\.env" "$aside\$p.env" }
  Say "Settings are now in ONE file, $all. The old per-part files were moved to $aside." 'Green'
}

# The keys only a person has: asked for together, before anything else happens. (SES, Meta and vision keys join this list later, one line each.)
$ask = [ordered]@{
  OPENAI_COMPAT_API_KEY = @{ q = 'LLM API key (OpenRouter, starts with sk-or-)'; hide = $true }
  MIGRATION_DATABASE_URL = @{ q = 'Database server URL, e.g. postgresql://postgres:password@host:5432 (an empty server is fine; add ?sslmode=require for a cloud one)'; hide = $true }
  S3_BUCKET             = @{ q = 'S3 bucket name'; hide = $false }
  S3_ACCESS_KEY_ID      = @{ q = 'S3 access key'; hide = $true }
  S3_SECRET_ACCESS_KEY  = @{ q = 'S3 secret key'; hide = $true }
  SES_REGION            = @{ q = 'SES region (where the sender address is verified, e.g. ap-south-1)'; hide = $false }
  SES_ACCESS_KEY_ID     = @{ q = 'SES access key'; hide = $true }
  SES_SECRET_ACCESS_KEY = @{ q = 'SES secret key'; hide = $true }
  ALERT_EMAIL_FROM      = @{ q = 'Sender address, verified in SES (e.g. alerts@yourcompany.com)'; hide = $false }
  ALERT_EMAIL_TO        = @{ q = 'Where founder alerts go (your email)'; hide = $false }
}
if ($LlmKey) { Set-S 'OPENAI_COMPAT_API_KEY' $LlmKey.Trim() }
$missing = @($ask.Keys | Where-Object { -not (Get-S $_) -and (-not $MigrateOnly -or $_ -eq 'MIGRATION_DATABASE_URL') })
if ($missing.Count) {
  Say "`nNeeded before anything starts ($($missing.Count) of $($ask.Count) still empty; saved in $all, asked only once):" 'Yellow'
  $n = 0; foreach ($k in $missing) { $n++; Write-Host "  $n. $($ask[$k].q)" }
  Write-Host ''
  foreach ($k in $missing) {
    if ($ask[$k].hide) {
      $sec = Read-Host "$($ask[$k].q) (hidden)" -AsSecureString
      $v = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()
    } else { $v = (Read-Host $ask[$k].q).Trim() }
    if (-not $v) { Say "${k} is still empty: nothing can start without it. Run this again when you have it." 'Red'; Save-All; exit 1 }
    Set-S $k $v
  }
  Save-All
}
if ((Get-S 'MIGRATION_DATABASE_URL') -match '://app_') { Say 'MIGRATION_DATABASE_URL holds an old app_owner login: give the database server''s main URL instead.' 'Yellow'; $sec = Read-Host 'Database server URL (hidden)' -AsSecureString; Set-S 'MIGRATION_DATABASE_URL' ([Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec)).Trim()); Save-All }
$dbUrl = Get-S 'MIGRATION_DATABASE_URL'
if ($dbUrl -notmatch '^postgres(ql)?://') { Say "The database URL must start with postgresql:// (it is saved as MIGRATION_DATABASE_URL in ${all}: fix it there or delete the line to be asked again)." 'Red'; exit 1 }

# NEVER TRUST WHAT IS THERE (founder, 12 Dec 2026): the file is rebuilt from scratch on every run. Kept: only what a person gave (the
# asked keys and the optional person settings below) and the secrets that must survive a restart (MASTER_KEY encrypts the shops'
# WhatsApp tokens: a new one would disconnect every shop). The database logins are re-applied on the server by the migration every run.
# Everything else is computed fresh below. Nothing is ever copied from an example.
$person = @($ask.Keys) + @('ADMIN_1_USERNAME', 'ADMIN_1_PHONE', 'ADMIN_1_EMAIL', 'ADMIN_1_TOTP_SECRET', 'ADMIN_2_USERNAME', 'ADMIN_2_PHONE', 'ADMIN_2_EMAIL', 'ADMIN_2_TOTP_SECRET', 'ADMIN_EMAIL_FROM', 'ADMIN_ALLOWED_ORIGINS', 'ALERT_EMAIL_TO', 'ALERT_EMAIL_FROM',
  'CLIENT_EMAIL_FROM', 'EMAIL_TRANSPORT', 'SES_REGION', 'SES_ACCESS_KEY_ID', 'SES_SECRET_ACCESS_KEY', 'SMTP_HOST', 'SMTP_PORT', 'SMTP_SECURITY', 'SMTP_USERNAME',
  'SMTP_PASSWORD', 'VISION_API_KEY', 'BRAND', 'CONTACT_EMAIL', 'INVOICE_SELLER_NAME', 'INVOICE_SELLER_ADDRESS', 'INVOICE_SELLER_GSTIN', 'PAYMENT_PROVIDER')
$secrets = @('JWT_SECRET', 'OTP_SECRET', 'ADMIN_JWT_SECRET', 'MASTER_KEY', 'META_APP_SECRET', 'META_VERIFY_TOKEN',
  'DATABASE_URL', 'SYSTEM_DATABASE_URL', 'PRICING_DATABASE_URL', 'CONSOLE_DATABASE_URL', 'SCHEMA_OWNER_DATABASE_URL')      # the logins are re-applied on the server every run
$listed = @([System.IO.File]::ReadAllLines((Resolve-Path 'deploy\.env.example')) | ForEach-Object { if ($_ -match '^([A-Z][A-Z0-9_]*)=') { $Matches[1] } })
$fresh = [ordered]@{}; foreach ($k in @($person + $secrets + $listed | Select-Object -Unique)) { if (Get-S $k) { $fresh[$k] = Get-S $k } }      # a value a person put in any listed setting is kept (ALERT_EMAIL_CC, CLIENT_EMAIL_FROM_*...); unknown leftovers are dropped
$S = $fresh; $dirty = $true
function New-Hex([int]$bytes) { $b = New-Object byte[] $bytes; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); ($b | ForEach-Object { $_.ToString('x2') }) -join '' }
function New-B64([int]$bytes) { $b = New-Object byte[] $bytes; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b) }
function Default([string]$k, $v) { if (-not (Get-S $k)) { Set-S $k ([string]$v) } }
Default 'JWT_SECRET' (New-Hex 32); Default 'OTP_SECRET' (New-Hex 32); Default 'ADMIN_JWT_SECRET' (New-Hex 32); Default 'MASTER_KEY' (New-B64 32)
Set-S 'APP_ENV' 'dev'                                        # Meta keys are not in yet: the simulator stands in for Meta, which needs dev mode
Set-S 'MEDIA_STORAGE' 's3'                                   # pictures always in S3 (WhatsApp fetches each from a link); the region is found from the bucket
Set-S 'META_GRAPH_VERSION' 'v21.0'
Set-S 'LLM_PROVIDER' 'openai_compat'; Set-S 'OPENAI_COMPAT_BASE_URL' 'https://openrouter.ai/api/v1'; Set-S 'OPENAI_COMPAT_THINKING_TOKENS' '800'
foreach ($k in 'LLM_MODEL_PLANNER', 'LLM_MODEL_WRITER', 'LLM_MODEL_CHECK') { Set-S $k 'openai/gpt-oss-20b' }
Set-S 'LLM_EFFORT_PLANNER' 'low'; Set-S 'LLM_EFFORT_WRITER' 'low'
if ((Get-S 'LLM_EFFORT_WRITER') -eq 'medium') { Set-S 'LLM_EFFORT_WRITER' 'low' }      # ADR 0070: medium took 8-20 s a reply
Set-S 'WEB_PORT' '8085'; Set-S 'RECEIVE_PORT' '8001'
Set-S 'ALLOWED_ORIGINS' "http://localhost:$(Get-S 'WEB_PORT')"
if ($dirty) { Save-All }

# The database: ONE URL is given. Each part logs in with its own limited login on that same database (tenant isolation, INV: the main
# login bypasses the row rules, so it never reaches a running part). Those logins are made from the URL here, and made again only when
# the URL changes or one is missing.
$dbKeys = 'DATABASE_URL', 'SYSTEM_DATABASE_URL', 'PRICING_DATABASE_URL', 'CONSOLE_DATABASE_URL', 'MIGRATION_DATABASE_URL'
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($dbUrl))).Replace('-', '').Substring(0, 16)
# Every run, in order: the database exists, the logins exist (passwords kept), everything in it belongs to the schema owner; then the
# migration job brings the tables to the latest. Nothing is ever dropped: migrations only add and change, forward, checksummed.
# (ADR 0072: the migration job itself now does this from MIGRATION_DATABASE_URL on every run, before the tables)

if ($MigrateOnly) {                         # only the database: the tables, with the image already here (built once if there is none)
  docker image inspect chatdeal-backend:local *> $null
  if ($LASTEXITCODE -ne 0) { Say '== Building the backend (there is no image yet)'; docker build -t chatdeal-backend:local backend; if ($LASTEXITCODE -ne 0) { Say 'The backend did not build (above).' 'Red'; exit 1 } }
  Say '== Migrations'
  docker compose --env-file (Get-ComposeSettings $all) -f deploy\migrate\docker-compose.yml run --rm migrate
  if ($LASTEXITCODE -ne 0) { Say 'NOT DONE: the migrations or the database checks failed (above).' 'Red'; exit 1 }
  Say 'The database is ready: database, logins and tables.' 'Green'
  exit 0
}

# The simulator stands in for Meta (a separate plugin with its own data volume, ADR 0045): it and the product share one app secret and verify token.
if (-not (Test-Path 'tools\meta-sim\.env')) { [System.IO.File]::WriteAllText((Join-Path (Get-Location) 'tools\meta-sim\.env'), '', $utf8) }
$simPort = 9100; foreach ($l in Get-Content 'tools\meta-sim\.env') { if ($l -match '^SIM_PORT=(\d+)') { $simPort = [int]$Matches[1] } }
& powershell -NoProfile -ExecutionPolicy Bypass -File scripts\connect-meta-sim.ps1 -Port $simPort | Out-Null
if ($LASTEXITCODE -ne 0) { Say 'Could not wire the simulator (above).' 'Red'; exit 1 }
$simEnv = [System.IO.File]::ReadAllLines((Resolve-Path 'tools\meta-sim\.env')) | ForEach-Object { if ($_ -match '^SIM_WEBHOOK_URL=') { "SIM_WEBHOOK_URL=http://host.docker.internal:$(Get-S 'RECEIVE_PORT')/webhooks/whatsapp" } else { $_ } }
[System.IO.File]::WriteAllLines((Resolve-Path 'tools\meta-sim\.env'), [string[]]$simEnv, $utf8)
$S = Read-All
Set-S 'META_SDK_ORIGIN' "http://localhost:$simPort"; if ($dirty) { Save-All }

# the console needs admin 1's own settings (ADR 0085); without them it is not started (nobody else can fill them in). Admin 2 is optional.
$founder = -not (@('ADMIN_1_USERNAME', 'ADMIN_1_PHONE', 'ADMIN_1_EMAIL', 'ADMIN_EMAIL_FROM') | Where-Object { -not (Get-S $_) })      # the authenticator secrets are made by stack.ps1 admin, with their QR codes
$parts = @('web', 'gateway', 'agent') + $(if ($founder) { @('admin') } else { @() })

# ---------------------------------------------------------------- 3. build only when the code changed
# A build happens ONLY when (a) a pull brought code that goes into an image, (b) an image is missing, or (c) the last build crashed (a
# crashed build never writes the marker, so it is tried again). A pull of documents or tests builds nothing. No wasted builds.
$marker = '.chatdeal-built'
$built = if (Test-Path $marker) { (Get-Content $marker -TotalCount 1 | Out-String).Trim() } elseif (Test-Path '.chatdeal-deployed') { (Get-Content '.chatdeal-deployed' -TotalCount 1 | Out-String).Trim() } else { '' }
$images = @('chatdeal-backend:local', 'chatdeal-site:local') + $(if ($founder) { @('chatdeal-admin-site:local') } else { @() })
$imgMissing = @($images | Where-Object { docker image inspect $_ *> $null; $LASTEXITCODE -ne 0 })
$codeChanged = $false
if ($built -ne $head) {
  $files = if ($built) { @(git diff --name-only $built $head 2>$null) } else { $null }
  if ($LASTEXITCODE -ne 0 -or $null -eq $files) { $codeChanged = $true }            # no record of the last build: build once
  else {
    $codeChanged = [bool]@($files | Where-Object {
      ($_ -match '^(backend/(src|migrations)/|backend/(pyproject\.toml|Dockerfile)$|db/|tools/meta-sim/)') -or
      ($_ -like 'frontend/*' -and $_ -notlike 'frontend/e2e/*' -and $_ -notmatch '\.(test|spec)\.tsx?$') }).Count
    if (-not $codeChanged -and -not $imgMissing.Count) { Set-Content -Path $marker -Value $head -Encoding ASCII }     # docs or tests only: nothing to build
  }
}
$rebuild = $codeChanged -or [bool]$imgMissing.Count
function Compose([string]$part) { @('compose', '--env-file', (Get-ComposeSettings $all), '-f', "deploy\$part\docker-compose.yml") }
function Sim { @('compose', '--env-file', 'tools\meta-sim\.env', '-f', 'tools\meta-sim\docker-compose.yml') }
function Build-Retry([string[]]$cmd, [string]$what) {
  for ($i = 1; $i -le 3; $i++) {
    docker @cmd
    if ($LASTEXITCODE -eq 0) { return $true }
    if ($i -lt 3) { Say "   $what did not build (often a slow connection to Docker Hub): trying again ($($i + 1) of 3)..." 'Yellow'; Start-Sleep 5 }
  }
  Say "[FAIL] $what could not be built 3 times in a row (above): usually the internet connection. Nothing else was changed; run this again." 'Red'
  return $false
}
if ($rebuild) {
  $why = if ($codeChanged) { 'the pull brought new code' } else { "missing image(s): $($imgMissing -join ', ')" }
  Section 'Building' "everything once ($why): the old containers and images go first"
  foreach ($p in 'admin', 'agent', 'gateway', 'web', 'migrate') { docker @(Compose $p) down --remove-orphans *> $null }      # data stays: no volume is removed
  docker @(Sim) down --remove-orphans *> $null                                                                         # the pretend phones' chats stay in its volume
  foreach ($i in $images) { docker image rm -f $i *> $null }
  $brand = @('--build-arg', "VITE_BRAND=$(if (Get-S 'BRAND') { Get-S 'BRAND' } else { 'ChatDeal' })", '--build-arg', "VITE_CONTACT_EMAIL=$(if (Get-S 'CONTACT_EMAIL') { Get-S 'CONTACT_EMAIL' } else { 'hello@chatdeal.example' })")
  $clean = @(); if ($env:CHATDEAL_CLEAN_BUILD -eq '1') { $clean = @('--no-cache') }      # cached by default: only changed layers rebuild
  $ok = (Build-Retry (@('build') + $clean + @('-t', 'chatdeal-backend:local', 'backend')) 'the backend') -and
        (Build-Retry (@('build') + $clean + @('-t', 'chatdeal-site:local') + $brand + @('frontend')) 'the website') -and
        (-not $founder -or (Build-Retry (@('build') + $clean + @('-t', 'chatdeal-admin-site:local', '-f', 'frontend\Dockerfile.admin', 'frontend')) 'the founder console')) -and
        (Build-Retry ((Sim) + @('build') + $clean) 'the simulator')
  if (-not $ok) { exit 1 }
  Set-Content -Path $marker -Value $head -Encoding ASCII     # built once for this code: later runs only recreate
} else { Section 'No build' 'no new code since the last build: the containers are recreated with the current settings' }

# ---------------------------------------------------------------- 4. start: every container checks what it depends on before it serves
$notDone = @(); $done = @()
Section 'Simulator' 'pretend WhatsApp phones (stands in for Meta)'
docker @(Sim) up -d --force-recreate --no-build
if ($LASTEXITCODE -ne 0) { $notDone += 'simulator' }
# migrate first (the others need its tables); then every other part starts at the same time, each running its own start-up checks
Section 'migrate' $PartNote['migrate']
& powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stack.ps1 migrate
if ($LASTEXITCODE -eq 0) { $done += 'migrate' } else { $notDone += 'migrate' }
if ($done -contains 'migrate') {
  $here = (Get-Location).Path
  $jobs = foreach ($p in $parts) {
    Start-Job -Name $p -ArgumentList $p, $here -ScriptBlock {
      param($p, $d) Set-Location $d
      $out = & powershell -NoProfile -ExecutionPolicy Bypass -File scripts\stack.ps1 $p 2>&1 | ForEach-Object { "$_" } | Out-String   # docker's progress goes to stderr: plain text, not error records
      [pscustomobject]@{ part = $p; out = $out; code = $LASTEXITCODE }
    }
  }
  $results = $jobs | Wait-Job | Receive-Job; $jobs | Remove-Job
  foreach ($p in $parts) {                                   # reported in the usual order, each with its own lines
    $r = $results | Where-Object { $_.part -eq $p } | Select-Object -First 1
    Section $p $PartNote[$p]
    if ($r) { Write-Host $r.out.TrimEnd() }
    if ($r -and $r.code -eq 0) { $done += $p } else { $notDone += $p }
  }
} else { $notDone += $parts }
# a file the database says is in S3 but is not there: the bucket, prefix or account changed (the part warns and starts; here it is an error, founder 13 Dec 2026)
if ($done -contains 'web') {
  $miss = docker @(Compose 'web') logs --no-color api 2>$null | Select-String 'WARNING: the stored file' | Select-Object -Last 1
  if ($miss) {
    Say "[ERROR] S3: a file the database says is stored is missing. The bucket, prefix or account may have changed, so old pictures and invoices would be missing. $($miss.Line.Trim())" 'Red'
    if (-not (Ask 'Continue anyway?')) { Say 'Stopped here. The parts keep running as they are. Fix S3_BUCKET, S3_PREFIX or the S3 keys in deploy\.env and run this again.' 'Yellow'; exit 1 }
  }
}
if (-not $founder) { Section 'admin' "not started: admin 1's settings are empty (ADMIN_1_USERNAME, ADMIN_1_PHONE, ADMIN_1_EMAIL, ADMIN_EMAIL_FROM)" 'Yellow' }

# ---------------------------------------------------------------- 5. a message from a pretend phone reaches the product
Section 'Message path' 'a message from a phone reaches the product'
$ok = $false; $why = ''
for ($i = 0; $i -lt 5 -and -not $ok; $i++) {
  try { $r = Invoke-RestMethod -Method Post -Uri "http://localhost:$simPort/sim/api/webhook/verify" -TimeoutSec 20; if ($r.ok) { $ok = $true } else { $why = if ($r.error) { $r.error } else { "the product answered '$($r.got)' (status $($r.status))" } } } catch { $why = $_.Exception.Message }
  if (-not $ok) { Start-Sleep 4 }
}
if ($ok) { Say '[OK  ] a message sent from a phone reaches the product' 'Green' }
else { Say "[FAIL] messages from the phones do NOT reach the product: $why" 'Red'; $notDone += 'message path' }

Section 'Where things are'
& powershell -NoProfile -ExecutionPolicy Bypass -File scripts\info.ps1
Write-Host ''
if ($done.Count) { Say ('Started and verified: ' + ($done -join ', ')) 'Green' }
Remove-ComposeSettings
if ($notDone.Count) { Say ('NOT DONE: ' + ($notDone -join ', ') + '. Each one printed what it needs (lines marked FAIL above). Fix that in ' + $all + ' and run the command again: it only recreates (seconds).') 'Red'; exit 1 }
Say 'Everything is up to date.' 'Green'
