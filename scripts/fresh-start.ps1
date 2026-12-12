# Everything from a clean checkout to a running product, in one command (run from the repository folder):
#
#   powershell -ExecutionPolicy Bypass -File scripts\fresh-start.ps1 -LlmKey sk-or-v1-...
#
# What it does, in order (safe to run again; it keeps secrets and data unless you pass -Reset):
#   1 starts Docker Desktop if needed        2 creates the database container (chatdeal-pg, password below) and waits for it
#   3 scripts\setup-db.ps1: database, five roles, deploy\<part>\.env files, tables
#   4 scripts\connect-meta-sim.ps1: wires the Meta stand-in    5 puts in the model settings (OpenRouter, openai/gpt-oss-20b) and the site address
#   6 builds and starts gateway, agent, web and the simulator   7 waits for every address, then prints them
# The founder console (admin part) is not started here: it needs your three founder settings and a way to email its codes (see docs\ADMIN_CONSOLE.md), then scripts\stack.ps1 admin.
#   -Reset   first deletes the chatdeal containers and data volumes and the deploy\*\.env files: a truly blank start
param(
  [string]$LlmKey = '',
  [string]$PgPassword = 'admin',
  [int]$PgPort = 5432,
  [int]$WebPort = 8085,
  [string]$DatabaseUrl = '',     # your own PostgreSQL's admin connection; also read from CHATDEAL_DATABASE_URL; empty = ask (Enter = a database here in Docker)
  [switch]$Reset
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $root
[Environment]::CurrentDirectory = $root      # .NET file calls follow this, not PowerShell's folder: without it they look in the wrong place
$m =[Environment]::GetEnvironmentVariable('Path', 'Machine'); $u = [Environment]::GetEnvironmentVariable('Path', 'User'); $env:Path = "$m;$u"
function Step([string]$t) { Write-Host "`n== $t" -ForegroundColor Cyan }
function Dk { $ErrorActionPreference = 'Continue'; $o = & docker @args 2>&1; $o | ForEach-Object { "$_" } }   # docker writes progress and "no such volume" to stderr: never treat that as failure
function Test-Engine { try { $null = docker version --format '{{.Server.Version}}' 2>$null; return ($LASTEXITCODE -eq 0) } catch { return $false } }
function Test-PortFree([int]$p) {      # free on every address (a Postgres on 127.0.0.1:5432 blocks a container asking for 0.0.0.0:5432)
  foreach ($a in [Net.IPAddress]::Any, [Net.IPAddress]::Loopback) { try { $l = New-Object Net.Sockets.TcpListener($a, $p); $l.Start(); $l.Stop() } catch { return $false } }
  return $true
}
function Pick-Port([int]$want, [int[]]$taken) {   # the first free port at or above the one we would like
  for ($p = $want; $p -lt $want + 300; $p++) { if (($taken -notcontains $p) -and (Test-PortFree $p)) { return $p } }
  throw "No free port found near $want. Close some programs and run again."
}
function Full([string]$p) { if ([System.IO.Path]::IsPathRooted($p)) { $p } else { Join-Path $root $p } }
function Set-EnvValue([string]$file, [string]$key, [string]$value) {
  $file = Full $file
  if (-not (Test-Path $file)) { throw "Missing $file : the earlier step did not write it. Run with -Reset, or check the lines above for an error." }
  $utf8 =New-Object System.Text.UTF8Encoding($false)
  $lines = [System.Collections.Generic.List[string]]([System.IO.File]::ReadAllLines($file))
  $at = -1
  for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^$key=") { $at = $i; break } }
  if ($at -ge 0) { $lines[$at] = "$key=$value" } else { $lines.Add("$key=$value") }
  [System.IO.File]::WriteAllLines($file, $lines, $utf8)
}
function Get-EnvValue([string]$file, [string]$key) {
  $file = Full $file
  if (-not (Test-Path $file)) { return '' }
  foreach ($l in [System.IO.File]::ReadAllLines($file)) { if ($l -match "^$key=(.*)$") { $v = $Matches[1].Trim(); if ($v.StartsWith('#')) { return '' }; return ($v -replace '\s+#.*$', '') } }
  return ''
}

Step '1/7  Docker'
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker is not installed. Install Docker Desktop, then run this again.' }
if (-not (Test-Engine)) {
  $exe = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\Docker Desktop.exe'
  if (Test-Path $exe) { Write-Host 'starting Docker Desktop (about a minute) ...'; Start-Process $exe }
  for ($i = 0; $i -lt 60 -and -not (Test-Engine); $i++) { Start-Sleep 5 }
  if (-not (Test-Engine)) { throw 'Docker did not start. Open Docker Desktop, wait until it says running, then run this again.' }
}
Write-Host 'Docker is running.' -ForegroundColor Green

if ($Reset) {
  Step 'Reset: removing the old chatdeal containers, data and .env files'
  foreach ($p in 'gateway', 'agent', 'web', 'admin') { $e = "deploy\$p\.env"; if (Test-Path $e) { Dk compose --env-file $e -f "deploy\$p\docker-compose.yml" down -v | Out-Null } }
  if (Test-Path 'tools\meta-sim\.env') { Dk compose --env-file tools\meta-sim\.env -f tools\meta-sim\docker-compose.yml down -v | Out-Null }
  Dk rm -f chatdeal-pg | Out-Null; Dk volume rm chatdeal-pgdata | Out-Null
  foreach ($p in 'migrate', 'gateway', 'agent', 'web', 'admin') { Remove-Item "deploy\$p\.env" -ErrorAction SilentlyContinue }
  Remove-Item 'tools\meta-sim\.env' -ErrorAction SilentlyContinue
}

# Where the data lives. A database of your own (a server, a cloud database) from -DatabaseUrl or CHATDEAL_DATABASE_URL, or asked here;
# Enter keeps the simple choice: a database container on this computer. The admin password is used for this setup only and never saved.
$have = (Dk ps -a --filter name=^chatdeal-pg$ --format '{{.Names}}') -contains 'chatdeal-pg'
if (-not $DatabaseUrl) { $DatabaseUrl = "$env:CHATDEAL_DATABASE_URL".Trim() }
$wasExternal = (Get-EnvValue 'deploy\migrate\.env' 'CHATDEAL_DB_MODE') -eq 'external'
if (-not $DatabaseUrl -and -not $have -and [Environment]::UserInteractive) {
  Write-Host ''
  Write-Host 'Where should ChatDeal keep its data?' -ForegroundColor Cyan
  Write-Host '  Press Enter for a database on this computer (fine for trying it out).'
  Write-Host '  Or paste the admin address of your own PostgreSQL, like postgresql://postgres:PASSWORD@db.example.com:5432/postgres'
  if ($wasExternal) { Write-Host '  (Last time you used your own database. Paste its address again: the password is never saved.)' -ForegroundColor Yellow }
  $s = Read-Host 'Database address (hidden; Enter = on this computer)' -AsSecureString
  $DatabaseUrl = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)).Trim()
}
$external = $null
if ($DatabaseUrl) {
  try { $u = [Uri]$DatabaseUrl } catch { throw 'That database address is not valid. It looks like postgresql://USER:PASSWORD@HOST:5432/postgres' }
  if ($u.Scheme -notin @('postgresql', 'postgres') -or -not $u.Host -or -not $u.UserInfo) { throw 'That database address is not valid. It looks like postgresql://USER:PASSWORD@HOST:5432/postgres' }
  $ui = $u.UserInfo.Split(':', 2)
  $q = @{}; foreach ($kv in $u.Query.TrimStart('?').Split('&')) { if ($kv -match '^([^=]+)=(.*)$') { $q[$Matches[1]] = [Uri]::UnescapeDataString($Matches[2]) } }
  $external = @{ Host = $u.Host; Port = $(if ($u.Port -gt 0) { $u.Port } else { 5432 }); User = [Uri]::UnescapeDataString($ui[0])
                 Password = $(if ($ui.Count -gt 1) { [Uri]::UnescapeDataString($ui[1]) } else { '' }); SslMode = "$($q['sslmode'])" }
  Write-Host ("Using your own database at {0}:{1} (admin user {2})." -f $external.Host, $external.Port, $external.User) -ForegroundColor Green
}

Step 'Choosing ports (a busy port is skipped, the next free one is used)'
$taken = @()
# A port we chose on an earlier run belongs to this product (its containers hold it): keep it. Anything else that is busy belongs to another program: skip it.
$prev = @{ Web = Get-EnvValue 'deploy\web\.env' 'WEB_PORT'; Recv = Get-EnvValue 'deploy\gateway\.env' 'RECEIVE_PORT'; Sim = Get-EnvValue 'tools\meta-sim\.env' 'SIM_PORT' }
if ($external) { $PgPort = $external.Port }
elseif ($have) {
  $pub = (Dk port chatdeal-pg 5432/tcp) -join ' '
  $m = [regex]::Match($pub, ':(\d+)'); if ($m.Success) { $PgPort = [int]$m.Groups[1].Value }
  if ($pub -match '0\.0\.0\.0') {      # an older run published the database to the whole network: recreate it on this computer only (the data volume is kept)
    Write-Host 'The database container was open to the network; recreating it for this computer only (your data is kept).' -ForegroundColor Yellow
    Dk rm -f chatdeal-pg | Out-Null; $have = $false
  }
} else { $PgPort = Pick-Port $PgPort $taken }
if (-not $external) { $taken += $PgPort }
foreach ($k in 'Web', 'Recv', 'Sim') {
  $want = @{ Web = $WebPort; Recv = 8001; Sim = 9100 }[$k]
  $chosen = if ($prev[$k] -match '^\d+$') { [int]$prev[$k] } else { Pick-Port $want $taken }
  $taken += $chosen
  Set-Variable -Name "Port$k" -Value $chosen
}
$WebPort = $PortWeb
Write-Host ("database {0}   shop app {1}   webhook receive {2}   Meta simulator {3}" -f $PgPort, $PortWeb, $PortRecv, $PortSim) -ForegroundColor Green

if ($external) {
  Step "2/7  Your database ($($external.Host):$($external.Port))"
  $prevEap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  $probe = docker run --rm -e "PGPASSWORD=$($external.Password)" -e "PGSSLMODE=$(if ($external.SslMode) { $external.SslMode } else { 'prefer' })" postgres:16 `
    psql -h $(if ($external.Host -in @('localhost', '127.0.0.1')) { 'host.docker.internal' } else { $external.Host }) -p $external.Port -U $external.User -d postgres -tAc 'select 1' 2>&1
  $ok = $LASTEXITCODE -eq 0; $ErrorActionPreference = $prevEap
  if (-not $ok) { throw "Could not sign in to your database: $(($probe | Out-String).Trim()) . Check the address, the password, that this computer may connect (firewall, allowed IPs), and SSL (add ?sslmode=require for most cloud databases)." }
  Write-Host 'database reachable.' -ForegroundColor Green
} else {
Step "2/7  The database container (chatdeal-pg, port $PgPort)"
if (-not $have) {
  Dk run -d --name chatdeal-pg --restart unless-stopped -e "POSTGRES_PASSWORD=$PgPassword" -p "127.0.0.1:${PgPort}:5432" -v chatdeal-pgdata:/var/lib/postgresql/data postgres:16 | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Could not create the database container on port $PgPort. Run again: it will pick another port." }
} else { Dk start chatdeal-pg | Out-Null }
$ready = $false
for ($i = 0; $i -lt 40 -and -not $ready; $i++) { Dk exec chatdeal-pg pg_isready -U postgres | Out-Null; if ($LASTEXITCODE -eq 0) { $ready = $true } else { Start-Sleep 2 } }
if (-not $ready) { throw 'The database did not come up: docker logs chatdeal-pg' }
Write-Host 'database ready.' -ForegroundColor Green
}

Step '3/7  Database, roles, .env files, tables (a few minutes the first time: builds the backend image)'
if ($external) {
  $appHost = if ($external.Host -in @('localhost', '127.0.0.1')) { 'host.docker.internal' } else { $external.Host }
  & powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -ViaDocker -PgHost $external.Host -PgPort $external.Port -SuperUser $external.User `
      -SuperPassword $external.Password -SslMode $external.SslMode -AppDbHost $appHost -AppDbPort $external.Port
  if ($LASTEXITCODE -ne 0) { throw 'setup-db failed (see above).' }
  Set-EnvValue 'deploy\migrate\.env' 'CHATDEAL_DB_MODE' 'external'      # later runs know there is no database container to look for
} else {
  & powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -PgContainer chatdeal-pg -SuperPassword $PgPassword -AppDbPort $PgPort
  if ($LASTEXITCODE -ne 0) { throw 'setup-db failed (see above).' }
  Set-EnvValue 'deploy\migrate\.env' 'CHATDEAL_DB_MODE' 'container'
}

Step '4/7  Meta stand-in wiring'
& powershell -ExecutionPolicy Bypass -File scripts\connect-meta-sim.ps1 -Port $PortSim
if ($LASTEXITCODE -ne 0) { throw 'connect-meta-sim failed (see above).' }

Step '5/7  Model and site settings'
$agent = 'deploy\agent\.env'; $web = 'deploy\web\.env'
if (-not $LlmKey) { $LlmKey = Get-EnvValue $agent 'OPENAI_COMPAT_API_KEY' }
if (-not $LlmKey) {
  $s = Read-Host 'OpenRouter API key (starts sk-or-; Enter to skip: the assistant does not reply until a key is set)' -AsSecureString
  $LlmKey = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}
# This setup runs on one computer with the pretend phones (the simulator), pictures kept in the database and no alert email: that is a local
# (dev) installation. The templates say production, which refuses all of those, so every part is set to dev here. A real server is set up by hand.
foreach ($p in 'migrate', 'web', 'gateway', 'agent', 'admin') { if (Test-Path "deploy\$p\.env") { Set-EnvValue "deploy\$p\.env" 'APP_ENV' 'dev' } }
Set-EnvValue $agent 'LLM_PROVIDER' 'openai_compat'
Set-EnvValue $agent 'OPENAI_COMPAT_BASE_URL' 'https://openrouter.ai/api/v1'
if ($LlmKey) { Set-EnvValue $agent 'OPENAI_COMPAT_API_KEY' $LlmKey }
Set-EnvValue $agent 'OPENAI_COMPAT_THINKING_TOKENS' '800'   # gpt-oss thinks before it answers: without room for that the reply is cut off at the token limit
Set-EnvValue $agent 'LLM_EFFORT_PLANNER' 'low'
foreach ($k in 'LLM_MODEL_PLANNER', 'LLM_MODEL_WRITER', 'LLM_MODEL_CHECK') { Set-EnvValue $agent $k 'openai/gpt-oss-20b' }
Set-EnvValue $web 'WEB_PORT' "$WebPort"
Set-EnvValue $web 'ALLOWED_ORIGINS' "http://localhost:$WebPort"
Set-EnvValue $web 'META_SDK_ORIGIN' "http://localhost:$PortSim"
Set-EnvValue $web 'WEBHOOK_UPSTREAM' "host.docker.internal:$PortRecv"
Set-EnvValue 'deploy\gateway\.env' 'RECEIVE_PORT' "$PortRecv"
Set-EnvValue 'tools\meta-sim\.env' 'SIM_WEBHOOK_URL' "http://host.docker.internal:$PortRecv/webhooks/whatsapp"
Write-Host 'done.' -ForegroundColor Green

Step '6/7  Building and starting gateway, agent, web and the simulator (first build takes several minutes)'
foreach ($p in 'gateway', 'agent', 'web') {
  $out = $null
  for ($try = 1; $try -le 2; $try++) {            # a first build can fail on a passing network error (a package download): one retry
    $out = Dk compose --env-file "deploy\$p\.env" -f "deploy\$p\docker-compose.yml" up -d --build
    if ($LASTEXITCODE -eq 0) { break }
    Write-Host "$p did not start (attempt $try of 2)." -ForegroundColor Yellow
  }
  if ($LASTEXITCODE -ne 0) { Write-Host ($out | Select-Object -Last 25 | Out-String); throw "$p failed to start. The last lines of Docker's output are above; send them and the problem can be fixed." }
  Write-Host "$p started."
}
Dk compose --env-file tools\meta-sim\.env -f tools\meta-sim\docker-compose.yml up -d --build | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'The simulator failed to start.' }
Write-Host 'simulator started.'

Step '7/7  Waiting for every address'
$targets = [ordered]@{ 'Shop app (sign up here)' = "http://localhost:$WebPort/healthz"; 'Webhook receive' = "http://localhost:$PortRecv/healthz"; 'Meta simulator (the phones)' = "http://localhost:$PortSim/" }
$deadline = (Get-Date).AddSeconds(180); $all = $true
foreach ($k in $targets.Keys) {
  $ok = $false
  while (-not $ok -and (Get-Date) -lt $deadline) { try { $ok = (Invoke-WebRequest $targets[$k] -UseBasicParsing -TimeoutSec 4).StatusCode -eq 200 } catch { Start-Sleep 3 } }
  if (-not $ok) { $all = $false }
  Write-Host ('{0,-30} {1,-32} {2}' -f $k, ($targets[$k] -replace '/healthz$', ''), $(if ($ok) { 'up' } else { 'NOT ANSWERING' })) -ForegroundColor $(if ($ok) { 'Green' } else { 'Red' })
}
& powershell -ExecutionPolicy Bypass -File scripts\info.ps1 -Quiet
if (-not $LlmKey) { Write-Host "No model key set: the assistant does not reply until one is set. Re-run with -LlmKey sk-or-..." -ForegroundColor Yellow }
if ($all) {
  Write-Host "READY. What to do now:" -ForegroundColor Green
  Write-Host "  1. Open http://localhost:$WebPort and sign up (the login code is shown in the test phones)."
  Write-Host "  2. Click Connect with Meta, then chat as a customer at http://localhost:$PortSim"
  Write-Host "  3. Watch it work: scripts\logs.ps1 -Follow      Everything again: scripts\info.ps1"
} else { Write-Host "Something did not answer (see NOT ANSWERING above). Run: scripts\logs.ps1 -Errors" -ForegroundColor Red; exit 1 }
