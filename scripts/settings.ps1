# Shared by the start scripts (dot-source it).
#
# Write-Settings: deploy\.env is always written in the layout of deploy\.env.example (ADR 0081): the same groups and order, plain KEY=value
# with this machine's values and no notes (the notes stay in the example), so plain `docker compose --env-file ../.env` reads it right. Nothing is copied from the example: a setting with no value here stays empty (KEY=). A setting the example
# does not list is kept at the end, under its own heading.
#
# Get-ComposeSettings: docker compose would read a note after an EMPTY value (KEY=     # note) as the value itself, so compose is given a
# copy without the notes. It lives in this user's temp folder, never in the project, and Remove-ComposeSettings deletes it when the script ends.
function Write-Settings([string]$path, $values, [string]$template) {
  $out = New-Object System.Collections.Generic.List[string]; $done = @{}
  foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path $template))) {
    if ($l -match '^([A-Z][A-Z0-9_]*)=(.*?)(?:(\s+)(#.*))?$') {        # a value may hold spaces (ALLOW_IPS); a note starts after spaces and #
      $k = $Matches[1]; $v = if ($values.Contains($k)) { [string]$values[$k] } else { '' }; $done[$k] = $true
      $note = [string]$Matches[4]
      if ($note -match 'KEEP SAFE|If lost') { $out.Add("# ${k}: $($note.TrimStart('#', ' '))") }    # the safety note, on its own line so it can never be read as the value
      $out.Add("$k=$v")                                # no note: plain docker compose would read a note after an empty value as the value
    } else { $out.Add($l) }
  }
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
