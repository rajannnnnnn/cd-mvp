#!/usr/bin/env bash
# Run one part of the product as its own docker compose project (ADR 0025). Same four parts as scripts/stack.ps1.
#
#   scripts/stack.sh migrate                          run the database migrations (a one-off job; do this first and after every release)
#   scripts/stack.sh web                         the site, its API and its timer
#   scripts/stack.sh gateway                     the only part that talks to Meta
#   scripts/stack.sh agent                       the ChatDeal AI
#   scripts/stack.sh admin                       the founder's console (its own address and sign-in)
#   scripts/stack.sh agent --scale agent=3       run 3 copies of one service (agent | send | inbound | api ...)
#   scripts/stack.sh agent logs | ps | down      look at, or stop, a part
#   scripts/stack.sh all                         migrate, then web, admin, gateway and agent: everything on one machine
#   add --build to rebuild the image first
#
# Every part reads the ONE settings file deploy/.env (copy deploy/.env.example). deploy/<part>/.env.example lists the lines each part uses.
# An older installation's deploy/all.env is moved to deploy/.env once, on its own.
# The parts share the database and nothing else, so you can run any subset, on any machines.
set -euo pipefail

usage() { sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
[ $# -ge 1 ] || usage 1
part="$1"; shift
action=up; build=0; scales=()
while [ $# -gt 0 ]; do
  case "$1" in
    up|down|logs|ps) action="$1" ;;
    --build) build=1 ;;
    --scale) shift; [ $# -gt 0 ] || usage 1; scales+=(--scale "$1") ;;
    -h|--help) usage 0 ;;
    *) echo "unknown option: $1" >&2; usage 1 ;;
  esac
  shift
done

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/../deploy" && pwd)"
tmp_files=()
trap 'rm -f "${tmp_files[@]:-}"' EXIT          # a merged copy holds every secret: it never outlives the command

# Layered settings: later files win, but an EMPTY value never blanks one set earlier (a part's .env copied from its example is full of empty lines).
merge_env() {
  awk '/^[[:space:]]*[A-Z][A-Z0-9_]*=/ {
         line=$0; sub(/^[[:space:]]+/, "", line); k=substr(line, 1, index(line, "=") - 1); v=substr(line, index(line, "=") + 1)
         t=v; sub(/^[[:space:]]+/, "", t); if (t ~ /^#/) t=""
         if (t != "" || !(k in seen)) { if (!(k in seen)) order[++n]=k; val[k]=v; seen[k]=1 }
       }
       END { for (i = 1; i <= n; i++) print order[i] "=" val[order[i]] }' "$@"
}

# A deployment is not done when the containers start: it is done when each container has passed its OWN start-up checks. They are in the image
# (salesai/__main__.py, _startup_checks): before it serves, a container checks the database with each of its logins and every migration, and for
# its role a REAL call to the model, S3, SES, Meta or the simulator. A failure prints what is wrong and the container exits; Docker starts it again
# (restart: unless-stopped), so it comes up by itself once the problem is fixed. This script runs no check of its own: it only waits for healthy.
wait_part() {
  local deadline=$((SECONDS + 600)) ids id st bad wait      # a database far away makes the start-up checks slower
  while true; do
    ids="$("$@" ps -q --all)"; bad=""; wait=""
    [ -n "$ids" ] || { echo "no container is running"; return 1; }
    for id in $ids; do
      st="$(docker inspect -f '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.Name}}' "$id")"
      IFS='|' read -r s h n <<<"$st"
      if [ "$s" != running ]; then bad="$bad $n is $s;"; elif [ -n "$h" ] && [ "$h" != healthy ]; then wait="$wait $n ($h);"; fi
    done
    [ -z "$bad" ] || { echo "$bad"; return 1; }
    [ -n "$wait" ] || return 0
    [ $SECONDS -lt $deadline ] || { echo "not healthy after 600 s:$wait"; return 1; }
    sleep 3
  done
}

verify_part() {           # the migration job checks itself and exits non-zero on a failure (handled where it runs)
  local p="$1"; shift
  [ "$p" = migrate ] && { echo "[$p] verified."; return; }
  echo "[$p] waiting for its containers to pass their own start-up checks..."
  local why
  why="$(wait_part "$@")" || { echo "--- the containers' own reports:"; "$@" logs --tail 25; echo "DEPLOYMENT NOT DONE: [$p] $why. It keeps retrying by itself and comes up as soon as what it says above is fixed." >&2; exit 1; }
  echo "[$p] verified."
}

# The console is not deployed until its second factor is on a phone (ADR 0080): an empty FOUNDER_TOTP_SECRET is made and saved; a secret never
# confirmed on this machine shows its QR code and asks for the app's 6-digit code. deploy/.admin-mfa-done keeps a hash of the secret, never the secret.
admin_secret() {
  local cur; cur="$(sed -nE 's/^[[:space:]]*FOUNDER_TOTP_SECRET=[[:space:]]*([A-Z2-7]*).*$/\1/p' "$here/.env" | head -1)"
  [ -n "$cur" ] && return
  local secret; secret="$(head -c 20 /dev/urandom | base32 | tr -d '=\n')"
  if grep -q '^[[:space:]]*FOUNDER_TOTP_SECRET=' "$here/.env"; then sed -i -E "s/^[[:space:]]*FOUNDER_TOTP_SECRET=.*/FOUNDER_TOTP_SECRET=$secret/" "$here/.env"
  else echo "FOUNDER_TOTP_SECRET=$secret" >> "$here/.env"; fi
  echo "[admin] made the console's authenticator secret (FOUNDER_TOTP_SECRET, saved in deploy/.env): its QR code is shown once the console is up."
}
admin_mfa() {
  local hash marker="$here/.admin-mfa-done" code try
  hash="$(sed -nE 's/^[[:space:]]*FOUNDER_TOTP_SECRET=[[:space:]]*([A-Z2-7]*).*$/\1/p' "$here/.env" | head -1 | tr -d '\n' | sha256sum | cut -d' ' -f1)"
  if [ -f "$marker" ] && [ "$(head -1 "$marker")" = "$hash" ]; then echo "[admin] second factor: already set up on your phone for this secret."; return; fi
  "$@" exec -T api python -m salesai admin-enroll --show || { echo "DEPLOYMENT NOT DONE: [admin] could not show the authenticator QR code (above)." >&2; exit 1; }
  for try in 1 2 3; do
    read -r -p "Scan it, then type the 6-digit code your app shows now ($try of 3): " code </dev/tty || code=""
    [ -n "$code" ] || break
    if "$@" exec -T api python -m salesai admin-enroll --check "$code"; then echo "$hash" > "$marker"; echo "[admin] second factor confirmed."; return; fi
    echo "   that code does not match (wait for the next code if it was about to change)"
  done
  echo "DEPLOYMENT NOT DONE: [admin] the authenticator was not confirmed. Run scripts/stack.sh admin again to see the QR code." >&2; exit 1
}

run_part() {
  local p="$1" dir="$here/$1"
  [ -d "$dir" ] || { echo "unknown part '$p' (migrate | web | gateway | agent | admin | all)" >&2; exit 1; }
  local files=()
  [ -f "$here/all.env" ] && [ ! -f "$here/.env" ] && mv "$here/all.env" "$here/.env" && echo "Moved deploy/all.env to deploy/.env (its new name)."
  [ -f "$here/.env" ] && files+=("$here/.env")
  [ ${#files[@]} -gt 0 ] || { echo "Missing $here/.env. Copy $here/.env.example to $here/.env and fill it in." >&2; exit 1; }
  local envfile="${files[0]}"
  if [ ${#files[@]} -gt 1 ]; then envfile="$(mktemp)"; tmp_files+=("$envfile"); merge_env "${files[@]}" > "$envfile"; fi
  [ "$p" = admin ] && [ "$action" = up ] && admin_secret
  # compose would read a note after an EMPTY value (KEY=   # note) as the value: give it a copy without the notes, in a temp file that is
  # removed when the script ends (never in the project; ADR 0081)
  rm -f "$here/.env.compose"
  local clean; clean="$(mktemp)"; tmp_files+=("$clean")
  sed -E -e '/^[[:space:]]*#/d' -e '/^[[:space:]]*$/d' -e 's/^([A-Z][A-Z0-9_]*)=[[:space:]]*#.*$/\1=/' -e 's/[[:space:]]+#.*$//' "$envfile" > "$clean"
  export CHATDEAL_SETTINGS="$clean"
  local base=(docker compose --env-file "$CHATDEAL_SETTINGS" -f "$dir/docker-compose.yml")
  case "$action" in
    up)
      if [ "$p" = migrate ]; then
        [ "$build" = 1 ] && "${base[@]}" build
        "${base[@]}" run --rm migrate || { echo "DEPLOYMENT NOT DONE: [migrate] the migrations or its own checks failed (above)." >&2; exit 1; }
      else
        local a=(up -d); [ "$build" = 1 ] && a+=(--build)
        "${base[@]}" "${a[@]}" "${scales[@]}"
      fi
      verify_part "$p" "${base[@]}"
      [ "$p" = admin ] && admin_mfa "${base[@]}" ;;
    down) [ "$p" = migrate ] || "${base[@]}" down ;;
    logs) [ "$p" = migrate ] || "${base[@]}" logs -f --tail 50 ;;
    ps)   [ "$p" = migrate ] || "${base[@]}" ps ;;
  esac
}

if [ "$part" = all ]; then
  if [ "$action" = down ]; then order=(agent gateway admin web); else order=(migrate web admin gateway agent); fi
  rule="$(printf '=%.0s' $(seq 72))"
  for p in "${order[@]}"; do printf '\n%s\n  %s\n%s\n' "$rule" "$(echo "$p" | tr a-z A-Z)" "$rule"; run_part "$p"; done
else
  run_part "$part"
fi
