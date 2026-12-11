# ChatDeal: THE ONE COMMAND. This file is the stable front door and is meant never to change its behaviour; everything that evolves lives in scripts\update.ps1 and the scripts it calls.
#
#   irm https://raw.githubusercontent.com/rajannnnnnn/cd-mvp/chatdeal-mvp-launch-ready/scripts/chatdeal.ps1 | iex
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/rajannnnnnn/cd-mvp/chatdeal-mvp-launch-ready/scripts/chatdeal.ps1))) -LlmKey sk-or-v1-...     (the key is saved, later runs do not need it)
#
# Run it in PowerShell, in the ChatDeal folder (or the folder that holds it), or in an empty folder:
#   in the ChatDeal folder          pulls the latest code, then updates (rebuilds and recreates only what changed) and checks everything with real calls
#   in a folder that has no ChatDeal  asks "Set it up now?"; on yes it downloads ChatDeal and sets up everything, from clone to live
# Options (also as $env:CHATDEAL_LLM_KEY): -LlmKey <key>   -Yes (answer yes to every question)
# No `param` block and no `exit` on purpose: it must work both when piped into iex and when called as a script block, and `exit` would close the person's window.
$LlmKey = $env:CHATDEAL_LLM_KEY; $Yes = $false
for ($i = 0; $i -lt $args.Count; $i++) {
  if ($args[$i] -eq '-LlmKey' -and $i + 1 -lt $args.Count) { $LlmKey = [string]$args[$i + 1]; $i++ }
  elseif ($args[$i] -eq '-Yes') { $Yes = $true }
}
$Repo = 'https://github.com/rajannnnnnn/cd-mvp.git'
$Branch = 'chatdeal-mvp-launch-ready'      # the branch everything is pushed to; the command always follows it
function Say($m, $c = 'Cyan') { Write-Host $m -ForegroundColor $c }
function Ask($q) { if ($Yes) { return $true }; return ((Read-Host "$q (y/N)") -match '^(y|yes)$') }
function Refresh-Path { $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') }

try {
  $ErrorActionPreference = 'Continue'      # native tools write progress to stderr: judge them by exit code, never by that
  Refresh-Path
  # the two tools it cannot do without: offer to install what is missing
  foreach ($t in @(@{ n = 'git'; id = 'Git.Git' }, @{ n = 'docker'; id = 'Docker.DockerDesktop' })) {
    if (-not (Get-Command $t.n -ErrorAction SilentlyContinue)) {
      Say "$($t.n) is not installed." 'Yellow'
      if ((Get-Command winget -ErrorAction SilentlyContinue) -and (Ask "Install $($t.n) now?")) { winget install -e --id $t.id --accept-package-agreements --accept-source-agreements; Refresh-Path }
      if (-not (Get-Command $t.n -ErrorAction SilentlyContinue)) { throw "$($t.n) is needed. Install it, close this window, open PowerShell again and run the same command." }
    }
  }
  # where is ChatDeal?
  $here = (Get-Location).Path
  $top = (git rev-parse --show-toplevel 2>$null | Out-String).Trim().Replace('/', '\')       # inside ChatDeal's folders (deploy, scripts, ...): use the project's root, whatever folder the person is in
  if ($top -and (Test-Path (Join-Path $top 'scripts\update.ps1'))) { $root = $top }
  elseif (Test-Path (Join-Path $here 'scripts\update.ps1')) { $root = $here }
  elseif (Test-Path (Join-Path $here 'cd-mvp\scripts\update.ps1')) { $root = Join-Path $here 'cd-mvp' }
  else {
    Say "ChatDeal is not set up in this folder: $here" 'Yellow'
    if (-not (Ask 'Set it up now? It downloads ChatDeal and starts everything (10 to 20 minutes the first time)')) { Say 'Nothing was changed.'; return }
    $empty = -not (Get-ChildItem -Force $here -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'chatdeal-setup.log' })
    $root = if ($empty) { $here } else { Join-Path $here 'cd-mvp' }
    git clone --branch $Branch $Repo $root
    if ($LASTEXITCODE -ne 0) { throw 'Could not download ChatDeal (git clone failed). Check the internet connection, a VPN or proxy, and run the same command again.' }
  }
  Set-Location $root
  # a second copy of ChatDeal on the same computer shares the same Docker containers and database, and setting it up would break the first one: say so and stop
  $running = (docker inspect chatdeal-web-api-1 2>$null | Out-String)
  if ($running.Trim()) {
    $wd = ''; try { $wd = [string](($running | ConvertFrom-Json)[0].Config.Labels.'com.docker.compose.project.working_dir') } catch {}
    $mine = (Join-Path $root 'deploy\web').TrimEnd('\').Replace('/', '\')
    # The same folder can be spelled differently (C: or c:, a short 8.3 name, / or \): drop a marker here and look for it there
    $same = $true
    if ($wd -and (Test-Path $wd) -and (Test-Path $mine)) {
      $probe = ".same-folder-$([guid]::NewGuid().ToString('N'))"
      try { New-Item -ItemType File -Path (Join-Path $mine $probe) -Force | Out-Null; $same = Test-Path (Join-Path $wd $probe) }
      finally { Remove-Item (Join-Path $mine $probe) -ErrorAction SilentlyContinue }
    } elseif ($wd -and -not (Test-Path $wd)) {
      Say "ChatDeal was last started from a folder that no longer exists ($wd); this folder takes over." 'Yellow'
    }
    if (-not $same) {
      throw "ChatDeal is already running on this computer from another folder:`n  $($wd -replace '\\deploy\\web$', '')`nTwo copies on one computer share the same database and would break each other. Run this command in that folder instead, or stop the other one first (Docker Desktop, Containers, delete the chatdeal group)."
    }
  }
  # always on the branch that gets the pushes (a computer set up from another branch is moved over)
  $cur = (git rev-parse --abbrev-ref HEAD 2>$null | Out-String).Trim()
  if ($cur -and $cur -ne $Branch) {
    Say "Switching to the $Branch branch (you were on $cur)." 'Yellow'
    git fetch origin $Branch 2>&1 | Out-Null
    git checkout $Branch 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { git checkout -b $Branch "origin/$Branch" 2>&1 | Out-Null }
    if ((git rev-parse --abbrev-ref HEAD 2>$null | Out-String).Trim() -ne $Branch) { throw "Could not switch to the $Branch branch: there are changes in this folder that are in the way. Ask the person who runs the project to help." }
  }
  $go = @(); if ($LlmKey) { $go += @('-LlmKey', $LlmKey) }
  & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\update.ps1') @go
  $global:LASTEXITCODE = $LASTEXITCODE
  if ($LASTEXITCODE -ne 0) { Say 'Not finished: read the red lines above. Fix what they say and run the same command again.' 'Red' } else { Say 'Done.' 'Green' }
} catch {
  Say "Stopped: $($_.Exception.Message)" 'Red'
  Say 'Run the same command again after fixing that.' 'Yellow'
}
