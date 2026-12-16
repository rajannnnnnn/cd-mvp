# Run one part of the product as its own docker compose project (ADR 0025). Same four parts as scripts/stack.sh.
# Usage (from the repository folder):
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 migrate                        run the database migrations (do this first, and after every release)
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 web                       the site, its API and its timer
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 gateway                   the only part that talks to Meta
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 agent                     the ChatDeal AI
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 agent -Service agent -Scale 3     run 3 copies of one service
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 admin                     the founder's console (its own address and sign-in)
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 edge                      ONE_SERVER=true: one HTTPS door for web, webhook and console on one server (ADR 0092)
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 all                       migrate, then web, admin, gateway and agent: everything on one machine
#   powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 gateway -Only receive,inbound   start only some of a part's services (also with -Action logs | down)
#   ... -Action logs | ps | down           -Build to rebuild the image first
# Every part reads the ONE settings file deploy\.env (copy deploy\.env.example). deploy\<part>\.env.example lists the lines each part uses.
# An older installation's deploy\all.env is moved to deploy\.env once, on its own.
# The parts share the database and nothing else, so you can run any subset, on any machines.   Frontend alone: scripts\dev-frontend.ps1
param(
  [Parameter(Mandatory)][ValidateSet('migrate', 'web', 'gateway', 'agent', 'admin', 'edge', 'all')][string]$Stack,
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
      admin = $db + @('CONSOLE_DATABASE_URL', 'ADMIN_JWT_SECRET', 'MASTER_KEY', 'JWT_SECRET', 'OTP_SECRET', 'ADMIN_ALLOWED_ORIGINS', 'ADMIN_1_USERNAME', 'ADMIN_1_PHONE', 'ADMIN_1_EMAIL', 'ADMIN_1_TOTP_SECRET', 'ADMIN_EMAIL_FROM')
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

# A deployment is not done when the containers start: it is done when each container has passed its OWN start-up checks. They are in the image
# (salesai/__main__.py, _startup_checks): before it serves, a container checks the database with each of its logins and every migration, and for
# its role a REAL call to the model, S3, SES, Meta or the simulator. A failure prints what is wrong and the container exits; Docker starts it again
# (restart: unless-stopped), so it comes up by itself once the problem is fixed. This script runs no check of its own: it only waits for healthy.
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

# The console is not deployed until each admin's second factor is on their phone (ADR 0080, 0085). An empty ADMIN_1_TOTP_SECRET is made here and saved
# in deploy\.env; so is ADMIN_2_TOTP_SECRET, but only when ADMIN_2_USERNAME, ADMIN_2_PHONE and ADMIN_2_EMAIL are set (no second admin, no secret).
# After the console passes its checks, a secret that was never confirmed on this machine shows its QR code and asks for the 6-digit code the app
# then shows; only a right code marks it done (deploy\.admin-mfa-done for admin 1, deploy\.admin-2-mfa-done for admin 2, each a hash of the secret,
# never the secret). No code: NOT DONE. A setting for a third admin (ADMIN_3_* or any other number) stops the deployment before anything starts.
function Get-SharedValue([string]$key) {
  $v = ''; foreach ($l in [System.IO.File]::ReadAllLines($shared)) { if ($l -match "^\s*$key=(.*)$") { $v = (($Matches[1].Trim() -replace '\s+#.*$', '') -replace '^#.*$', '') } }
  return $v
}
function Initialize-AdminSecret {
  $lines = [System.Collections.Generic.List[string]]([System.IO.File]::ReadAllLines($shared))
  $extra = @($lines | ForEach-Object { if ($_ -match '^\s*(ADMIN_(\d+)_[A-Z0-9_]*)=' -and $Matches[2] -ne '1' -and $Matches[2] -ne '2') { $Matches[1] } })
  if ($extra.Count) { throw "DEPLOYMENT NOT DONE: [admin] the console has at most two admins (ADMIN_1_*, ADMIN_2_*): remove $($extra -join ', ') from deploy\.env (ADR 0085)." }
  foreach ($n in 1, 2) {
    $key = "ADMIN_${n}_TOTP_SECRET"
    if ($n -eq 2 -and -not ((Get-SharedValue 'ADMIN_2_USERNAME') -and (Get-SharedValue 'ADMIN_2_PHONE') -and (Get-SharedValue 'ADMIN_2_EMAIL'))) { continue }
    $i = [array]::FindIndex($lines.ToArray(), [Predicate[string]]{ param($l) $l -match "^\s*$key=" })
    $cur = if ($i -ge 0) { (($lines[$i] -replace "^\s*$key=", '').Trim() -replace '\s+#.*$', '') -replace '^#.*$', '' } else { '' }
    if ($cur) { continue }
    $bytes = New-Object byte[] 20; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; $bits = ''; foreach ($b in $bytes) { $bits += [Convert]::ToString($b, 2).PadLeft(8, '0') }
    $secret = -join (0..31 | ForEach-Object { $abc[[Convert]::ToInt32($bits.Substring($_ * 5, 5), 2)] })
    if ($i -ge 0) { $lines[$i] = "$key=$secret" } else { $lines.Add("$key=$secret") }
    [System.IO.File]::WriteAllLines($shared, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "[admin] made admin ${n}'s authenticator secret ($key, saved in deploy\.env): its QR code is shown once the console is up." -ForegroundColor Cyan
  }
}

function Confirm-AdminMfa([string[]]$base) {
  foreach ($n in 1, 2) {
    $secret = Get-SharedValue "ADMIN_${n}_TOTP_SECRET"
    if ($n -eq 2 -and -not $secret) { continue }                 # no second admin
    $who = Get-SharedValue "ADMIN_${n}_USERNAME"
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $hash = -join ($sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($secret)) | ForEach-Object { $_.ToString('x2') })
    $marker = Join-Path $deploy $(if ($n -eq 1) { '.admin-mfa-done' } else { ".admin-$n-mfa-done" })
    if ((Test-Path $marker) -and ((Get-Content $marker -TotalCount 1) -eq $hash)) { Write-Host "[admin] second factor of admin $n ($who): already set up on their phone for this secret." -ForegroundColor Green; continue }
    Write-Host "[admin] admin $n ($who): scan this with YOUR authenticator app only if you are $who." -ForegroundColor Cyan
    $old = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
    try { docker @base exec -T api python -m salesai admin-enroll --show --admin $n } finally { [Console]::OutputEncoding = $old }
    if ($LASTEXITCODE -ne 0) { throw "DEPLOYMENT NOT DONE: [admin] could not show the authenticator QR code of admin $n (above)." }
    $confirmed = $false
    for ($try = 1; $try -le 3; $try++) {
      $code = try { (Read-Host "Admin $n ($who): scan it, then type the 6-digit code the app shows now ($try of 3)").Trim() } catch { '' }
      if (-not $code) { break }
      docker @base exec -T api python -m salesai admin-enroll --check $code --admin $n
      if ($LASTEXITCODE -eq 0) { Set-Content -Path $marker -Value $hash -Encoding ASCII; Write-Host "[admin] second factor confirmed: admin $n's phone holds their authenticator." -ForegroundColor Green; $confirmed = $true; break }
      Write-Host "   that code does not match (wait for the next code if it was about to change)" -ForegroundColor Yellow
    }
    if (-not $confirmed) { throw "DEPLOYMENT NOT DONE: [admin] the authenticator was not confirmed (admin $n, $who). Run scripts\stack.ps1 admin again to see the QR code." }
  }
}

# ONE_SERVER=true (ADR 0092): web, gateway and admin share one server behind the edge part, which alone holds ports 80/443 and the three certificates.
# Each of those parts then serves plain http on 127.0.0.1: its own domain is blanked in the temp copy only (deploy\.env is never written).
function Set-OneServer([string]$part, [string]$file) {
  if ((Get-SharedValue 'ONE_SERVER') -ne 'true') { return $file }
  $lines = [System.IO.File]::ReadAllLines($file)
  foreach ($k in 'WEB_PORT', 'WEB_TLS_PORT', 'WEBHOOK_PORT', 'WEBHOOK_TLS_PORT', 'ADMIN_PORT', 'ADMIN_TLS_PORT') {
    $v = ($lines | Where-Object { $_ -match "^$k=" } | Select-Object -Last 1) -replace "^$k=", ''
    if ($v -eq '80' -or $v -eq '443') { throw "DEPLOYMENT NOT DONE: ONE_SERVER=true: $k=$v, but ports 80 and 443 belong to the edge part. Use the defaults (8080, 8443, 8090, 8445, 8082, 8444)." }
  }
  if ($part -in 'web', 'gateway', 'admin') {
    $lines = $lines | ForEach-Object { $_ -replace '^(SITE_DOMAIN|WEBHOOK_DOMAIN|ADMIN_DOMAIN)=.*$', '$1=' -replace '^(WEB_BIND|WEBHOOK_BIND|ADMIN_BIND)=.*$', '$1=127.0.0.1' }
    [System.IO.File]::WriteAllLines($file, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
  }
  return $file
}

function Invoke-Part([string]$part) {
  $dir = Join-Path $deploy $part
  $envFile = Join-Path $dir '.env'
  $files = @(); if (Test-Path $shared) { $files += $shared }      # the ONE settings file (ADR 0071); an .env.example is never read
  if ($files.Count -eq 0) { throw "Missing deploy\.env. Run the one command (scripts\update.ps1): it asks for the keys and writes it." }
  Show-EnvReport $part $files
  $merged = $null
  $envArg = if ($files.Count -gt 1) { $merged = Merge-Env $files $part; $merged } else { $files[0] }
  $base = @('compose', '--env-file', (Set-OneServer $part (Get-ComposeSettings $envArg)), '-f', (Join-Path $dir 'docker-compose.yml'))
  try {
  switch ($Action) {
    'up' {
      if ($Build) { Invoke-Build ($base + @('build')) } elseif ($BuildOnly) { Invoke-Build ($base + @('build') + $BuildOnly) }
      if ($part -eq 'admin') { Initialize-AdminSecret; $base = @('compose', '--env-file', (Set-OneServer $part (Get-ComposeSettings $envArg)), '-f', (Join-Path $dir 'docker-compose.yml')) }
      if ($part -eq 'migrate') { docker @base run --rm migrate }
      else { $a = @('up', '-d', '--force-recreate'); if (-not ($Build -or $BuildOnly)) { $a += '--no-build' }; if ($Service) { $a += @('--scale', "$Service=$Scale") }; if ($Only) { $a += $Only }; docker @base @a }
      if ($LASTEXITCODE -ne 0) { throw "DEPLOYMENT NOT DONE: [$part] docker could not start it (above)." }
      if ($Only) { Write-Host "[$part] only some services were started (-Only): the verification is skipped; run this part again without -Only to verify it." -ForegroundColor Yellow }
      else { Test-Deployment $part $base; if ($part -eq 'admin') { Confirm-AdminMfa $base } }
    }
    'down' { if ($part -ne 'migrate') { if ($Only) { docker @base stop @Only } else { docker @base down } } }
    'logs' { if ($part -ne 'migrate') { $l = @('logs', '-f', '--tail', '50'); if ($Only) { $l += $Only }; docker @base @l } }
    'ps'   { if ($part -ne 'migrate') { docker @base ps } }
  }
  } finally { if ($merged) { Remove-Item -LiteralPath $merged -ErrorAction SilentlyContinue } }      # the merged copy holds every secret: it never outlives the command
}

Register-EngineEvent PowerShell.Exiting -Action { Remove-ComposeSettings } | Out-Null      # the noteless copy never outlives this script
if ($Stack -eq 'all') {
  $order = if ($Action -eq 'down') { @('agent', 'gateway', 'admin', 'web') } else { @('migrate', 'web', 'admin', 'gateway', 'agent') }
  if ((Get-SharedValue 'ONE_SERVER') -eq 'true') { $order = if ($Action -eq 'down') { @('edge') + $order } else { $order + @('edge') } }
  foreach ($p in $order) { $r = '=' * 72; Write-Host "`n$r`n  $($p.ToUpper())`n$r" -ForegroundColor Cyan; Invoke-Part $p }
} else { Invoke-Part $Stack }
if ($Action -eq 'up') { & (Join-Path $PSScriptRoot 'info.ps1') -Quiet }      # every start ends with the same clear picture: addresses, ports, database, model
