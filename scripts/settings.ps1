# Shared by the start scripts (dot-source it). deploy\.env may carry a note after a value on the same line (KEY=     # note).
# docker compose would read a note after an EMPTY value as the value itself, so compose is always given a cleaned copy:
# deploy\.env.compose (git-ignored), every note and comment line removed. The real file is never changed here.
function Get-ComposeSettings([string]$settings) {
  $out = Join-Path (Split-Path $settings -Parent) '.env.compose'
  $lines = foreach ($l in [System.IO.File]::ReadAllLines((Resolve-Path $settings))) {
    if ($l -match '^\s*([A-Z][A-Z0-9_]*)=(.*)$') {
      $k = $Matches[1]; $v = $Matches[2].Trim()
      if ($v.StartsWith('#')) { $v = '' }
      "$k=" + ($v -replace '\s+#.*$', '')
    }
  }
  [System.IO.File]::WriteAllLines($out, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
  $env:CHATDEAL_SETTINGS = (Resolve-Path $out).Path       # what each compose file's env_file reads
  return $env:CHATDEAL_SETTINGS
}
