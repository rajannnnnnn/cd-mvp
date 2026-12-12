# One-time setup, run with Postgres SUPERUSER credentials (never stored): creates the database, the five app roles (with fresh passwords),
# writes the database URLs and the secrets you generate yourself into deploy\all.env (the one settings file, ADR 0071), and runs the migrations (the tables).
# The app parts only ever get their own limited logins; the superuser is used here and nowhere else.
#
#   Postgres in Docker (no psql needed on this PC):
#     powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -PgContainer chatdeal-pg -SuperPassword devpass
#   Postgres installed on this PC or elsewhere (needs psql on PATH):
#     powershell -ExecutionPolicy Bypass -File scripts\setup-db.ps1 -PgHost 127.0.0.1 -SuperUser postgres -SuperPassword yourpassword
#   Postgres anywhere, no psql on this PC (psql runs in a throwaway Docker container): add -ViaDocker, and -SslMode require for a cloud database
#
# Safe to run again: existing secrets (JWT, OTP, admin, master key, webhook token) are kept; only the database passwords are renewed.
# What it cannot fill in: Meta values, the model key, SMTP, your domain names. Those are yours (docs\DEPLOYMENT.md).
param(
  [string]$PgContainer = '',                       # a running Postgres container; commands run inside it
  [string]$PgHost = '127.0.0.1',
  [int]$PgPort = 5432,
  [string]$SuperUser = 'postgres',
  [string]$SuperPassword = '',
  [string]$Database = 'chatdeal',
  [string]$AdminDatabase = 'postgres',            # the database on the server the main login connects to first (the one in its URL)
  [string]$AppDbHost = 'host.docker.internal',     # how the app containers reach Postgres (use the machine's private address on other machines)
  [int]$AppDbPort = 5432,
  [switch]$ViaDocker,                               # psql runs in a throwaway postgres:16 container (no psql needed on this PC)
  [string]$SslMode = '',                            # e.g. require, for a cloud database; also put on every app login
  [switch]$SkipMigrate
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $PSScriptRoot '..'
$deploy = Join-Path $root 'deploy'
$parts = 'migrate', 'web', 'gateway', 'agent', 'admin'

function New-Hex([int]$bytes) { $b = New-Object byte[] $bytes; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); ($b | ForEach-Object { $_.ToString('x2') }) -join '' }
function New-Base64([int]$bytes) { $b = New-Object byte[] $bytes; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b) }
function Get-EnvValue([string]$part, [string]$key) {
  $f = Join-Path $deploy "$part\.env"
  if (-not (Test-Path $f)) { return '' }
  $m = Select-String -Path $f -Pattern "^$key=(.+)$" | Select-Object -First 1
  if (-not $m) { return '' }
  $v = $m.Matches[0].Groups[1].Value.Trim()
  if ($v.StartsWith('#')) { return '' }          # an untouched template line ("KEY=   # comment") holds no value
  return $v
}
function Keep-Or-New([string]$key, [scriptblock]$make) {
  $f = Join-Path $deploy 'all.env'
  if (Test-Path $f) { $m = Select-String -Path $f -Pattern "^$key=(.+)$" | Select-Object -First 1; if ($m -and -not $m.Matches[0].Groups[1].Value.Trim().StartsWith('#')) { return $m.Matches[0].Groups[1].Value.Trim() } }
  foreach ($p in $parts) { $v = Get-EnvValue $p $key; if ($v) { return $v } }
  return (& $make)
}

# A container reaches this computer as host.docker.internal, not localhost (localhost would be the container itself).
function Docker-Host([string]$h) { if ($h -in @('localhost', '127.0.0.1', '::1')) { 'host.docker.internal' } else { $h } }

# Run psql as the superuser: inside the container, in a throwaway container, or from this PC.
function Invoke-Psql([string]$db, [string[]]$psqlArgs, [string]$stdin = '') {
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'      # Windows PowerShell 5 treats any text a program writes to stderr as an error; the exit code is what counts
  if ($PgContainer) {
    $a = @('exec', '-i', $PgContainer, 'psql', '-U', $SuperUser, '-d', $db, '-v', 'ON_ERROR_STOP=1', '-q') + $psqlArgs
    if ($stdin) { $stdin | docker @a } else { docker @a }
  } elseif ($ViaDocker) {
    $a = @('run', '--rm', '-i', '-e', "PGPASSWORD=$SuperPassword", '-e', "PGSSLMODE=$(if ($SslMode) { $SslMode } else { 'prefer' })", 'postgres:16',
           'psql', '-h', (Docker-Host $PgHost), '-p', "$PgPort", '-U', $SuperUser, '-d', $db, '-v', 'ON_ERROR_STOP=1', '-q') + $psqlArgs
    if ($stdin) { $stdin | docker @a } else { docker @a }
  } else {
    $env:PGPASSWORD = $SuperPassword
    $a = @('-h', $PgHost, '-p', "$PgPort", '-U', $SuperUser, '-d', $db, '-v', 'ON_ERROR_STOP=1', '-q') + $psqlArgs
    if ($stdin) { $stdin | psql @a } else { psql @a }
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
  }
  $ErrorActionPreference = $prev
  if ($LASTEXITCODE -ne 0) { throw "psql failed (exit $LASTEXITCODE). Check the Postgres address and the superuser password." }
}

Write-Host 'What this does: creates the database and roles, writes the five deploy\<part>\.env files, and (without -SkipMigrate) builds the tables.'
Write-Host 'It needs from you right now: Postgres reachable and its superuser password. The Meta, model, mail and domain values are filled in afterwards and do not block this step.'
Write-Host '1/4  Checking Postgres ...'
Invoke-Psql $AdminDatabase @('-c', 'select 1') | Out-Null

Write-Host "2/4  Creating database '$Database' and the five app roles ..."
$exists = if ($PgContainer) { docker exec -i $PgContainer psql -U $SuperUser -d $AdminDatabase -tAc "select 1 from pg_database where datname='$Database'" }
          elseif ($ViaDocker) { docker run --rm -e "PGPASSWORD=$SuperPassword" -e "PGSSLMODE=$(if ($SslMode) { $SslMode } else { 'prefer' })" postgres:16 psql -h (Docker-Host $PgHost) -p $PgPort -U $SuperUser -d $AdminDatabase -tAc "select 1 from pg_database where datname='$Database'" }
          else { $env:PGPASSWORD = $SuperPassword; psql -h $PgHost -p $PgPort -U $SuperUser -d $AdminDatabase -tAc "select 1 from pg_database where datname='$Database'"; Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue }
if (-not ("$exists".Trim() -eq '1')) { Invoke-Psql $AdminDatabase @('-c', "create database $Database") }
$pw = @{}
foreach ($r in 'owner', 'user', 'pricing', 'system', 'console') { $pw[$r] = New-Hex 16 }
# Run on every update: a login that already has a password keeps it (nothing running breaks); only a missing one gets a new password.
$keyFor = @{ owner = 'MIGRATION_DATABASE_URL'; user = 'DATABASE_URL'; pricing = 'PRICING_DATABASE_URL'; system = 'SYSTEM_DATABASE_URL'; console = 'CONSOLE_DATABASE_URL' }
foreach ($r in @($keyFor.Keys)) { $old = Keep-Or-New $keyFor[$r] { '' }; if ($old -match "^postgres(ql)?://app_${r}:([^@]+)@") { $pw[$r] = $Matches[2] } }
$sql = Get-Content -Raw (Join-Path $root 'db\bootstrap_roles.sql')
Invoke-Psql $Database @('-v', "owner_pw=$($pw.owner)", '-v', "user_pw=$($pw.user)", '-v', "pricing_pw=$($pw.pricing)", '-v', "system_pw=$($pw.system)", '-v', "console_pw=$($pw.console)") $sql

Write-Host '3/4  Writing the database logins into deploy\all.env (the one settings file; existing secrets are kept) ...'
function Url([string]$role, [string]$pass) { "postgresql://app_${role}:$pass@${AppDbHost}:$AppDbPort/$Database" + $(if ($SslMode) { "?sslmode=$SslMode" } else { '' }) }
$values = [ordered]@{
  DATABASE_URL = Url 'user' $pw.user; SYSTEM_DATABASE_URL = Url 'system' $pw.system; PRICING_DATABASE_URL = Url 'pricing' $pw.pricing
  CONSOLE_DATABASE_URL = Url 'console' $pw.console
  MIGRATION_DATABASE_URL = Url 'owner' $pw.owner        # the schema owner's login: in the one file, but only the migration job's compose passes it on (ADR 0050)
  JWT_SECRET = Keep-Or-New 'JWT_SECRET' { New-Hex 32 }; OTP_SECRET = Keep-Or-New 'OTP_SECRET' { New-Hex 32 }
  ADMIN_JWT_SECRET = Keep-Or-New 'ADMIN_JWT_SECRET' { New-Hex 32 }; MASTER_KEY = Keep-Or-New 'MASTER_KEY' { New-Base64 32 }
  META_VERIFY_TOKEN = Keep-Or-New 'META_VERIFY_TOKEN' { New-Hex 16 }
}
$allFile = Join-Path $deploy 'all.env'
$text = if (Test-Path $allFile) { [System.IO.File]::ReadAllText($allFile) } else { '' }
foreach ($k in $values.Keys) {
  $line = "$k=$($values[$k])"
  if ($text -match "(?m)^$k=") { $text = [regex]::Replace($text, "(?m)^$k=.*$", { param($m) $line }) } else { $text = $text.TrimEnd() + "`r`n$line`r`n" }
}
[System.IO.File]::WriteAllText($allFile, $text.TrimStart(), (New-Object System.Text.UTF8Encoding($false)))
Write-Host '     wrote deploy\all.env'

if ($SkipMigrate) { Write-Host '4/4  Skipped the migrations (-SkipMigrate).' }
else {
  Write-Host '4/4  Running the migrations (builds the backend image the first time: a few minutes) ...'
  & powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'stack.ps1') db
  if ($LASTEXITCODE -ne 0) { throw 'The migrations failed. Read the message above.' }
}

Write-Host ''
Write-Host 'Done. The database, roles, tables and the secrets you generate yourself are in place. Still yours to fill in (see docs\DEPLOYMENT.md):'
Write-Host '  web:     ALLOWED_ORIGINS, invoice details, SMTP / alert email'
Write-Host '  gateway: META_APP_ID, META_APP_SECRET, META_CONFIG_ID, platform WhatsApp number id and token'
Write-Host '  agent:   LLM_PROVIDER, the model API key (and base URL)'
Write-Host '  admin:   ADMIN_ALLOWED_ORIGINS'
Write-Host 'Back up deploy\gateway\.env and deploy\admin\.env (MASTER_KEY): if it is lost, every shop must reconnect WhatsApp.'
Write-Host 'Next: scripts\stack.ps1 web ... gateway ... agent ... admin, then python -m salesai doctor.'
