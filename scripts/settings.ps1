# Shared by the start scripts (dot-source it).
#
# Write-Settings: deploy\.env is always written in the layout of deploy\.env.example (ADR 0081): the same groups and order, plain KEY=value
# with this machine's values; of the notes only the safety ones (KEEP SAFE / If lost), as one block above their group (the rest stay in the example), so plain `docker compose --env-file ../.env` reads it right. Nothing is copied from the example: a setting with no value here stays empty (KEY=). A setting the example
# does not list is kept at the end, under its own heading.
#
# Get-ComposeSettings: docker compose would read a note after an EMPTY value (KEY=     # note) as the value itself, so compose is given a
# copy without the notes. It lives in this user's temp folder, never in the project, and Remove-ComposeSettings deletes it when the script ends.
function Write-Settings([string]$path, $values, [string]$template) {
  # Each group of settings stays together: the safety notes (KEEP SAFE / If lost) of a group are written as one block ABOVE it, settings that
  # share a note named together, never between the lines. No note follows a value: docker compose would read it as the value.
  $out = New-Object System.Collections.Generic.List[string]; $done = @{}
  $keys = New-Object System.Collections.Generic.List[string]; $notes = [ordered]@{}
  $flush = {
    foreach ($n in $notes.Keys) { $out.Add("# $($notes[$n] -join ', '): $n") }
    foreach ($kl in $keys) { $out.Add($kl) }
    $keys.Clear(); $notes.Clear()
  }
  foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path $template))) {
    if ($l -match '^([A-Z][A-Z0-9_]*)=(.*?)(?:(\s+)(#.*))?$') {        # a value may hold spaces (ALLOW_IPS); a note starts after spaces and #
      $k = $Matches[1]; $v = if ($values.Contains($k)) { [string]$values[$k] } else { '' }; $done[$k] = $true
      $note = [string]$Matches[4]
      $i = [Math]::Max($note.IndexOf('KEEP SAFE'), -1); if ($i -lt 0) { $i = $note.IndexOf('If lost') }
      if ($i -ge 0) { $safe = $note.Substring($i).Trim(); if (-not $notes.Contains($safe)) { $notes[$safe] = New-Object System.Collections.Generic.List[string] }; $notes[$safe].Add($k) }
      $keys.Add("$k=$v")
    } else { & $flush; $out.Add($l) }
  }
  & $flush
  $extra = @($values.Keys | Where-Object { -not $done.ContainsKey($_) })
  if ($extra.Count) {
    $bar = '# ' + ('=' * 78)
    $out.Add(''); $out.Add($bar); $out.Add('# Not in deploy/.env.example (kept as they are)'); $out.Add($bar)
    foreach ($k in $extra) { $out.Add("$k=$($values[$k])") }
  }
  [System.IO.File]::WriteAllLines($path, [string[]]$out, (New-Object System.Text.UTF8Encoding($false)))
}

$script:composeCopy = Join-Path ([System.IO.Path]::GetTempPath()) "chatdeal-compose-$PID.env"   # one per process: parts start at the same time and must not share (or delete) one copy
function Get-ComposeSettings([string]$settings) {
  $old = Join-Path (Split-Path $settings -Parent) '.env.compose'
  if (Test-Path $old) { Remove-Item -LiteralPath $old -Force -ErrorAction SilentlyContinue }          # the copy used to live next to the file
  $lines = foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path $settings))) {
    if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') {
      $k = $Matches[1]; $v = $Matches[2].Trim()
      if ($v.StartsWith('#')) { $v = '' }
      "$k=" + ($v -replace '\s+#.*$', '')
    }
  }
  [System.IO.File]::WriteAllLines($script:composeCopy, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
  return $script:composeCopy                            # given to compose as --env-file: it fills in each compose file's ${...}
}
function Remove-ComposeSettings { if (Test-Path $script:composeCopy) { Remove-Item -LiteralPath $script:composeCopy -Force -ErrorAction SilentlyContinue } }
