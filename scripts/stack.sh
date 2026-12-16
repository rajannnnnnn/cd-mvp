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
#   scripts/stack.sh edge                        ONE_SERVER=true: the one HTTPS door for web, webhook and console on one server (ADR 0092)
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

# The console is not deployed until each admin's second factor is on their phone (ADR 0080, 0085): an empty ADMIN_1_TOTP_SECRET is made and saved,
# and ADMIN_2_TOTP_SECRET only when ADMIN_2_USERNAME, _PHONE and _EMAIL are set; a secret never confirmed on this machine shows its QR code and asks for
# the app's 6-digit code. deploy/.admin-mfa-done (admin 1) and deploy/.admin-2-mfa-done (admin 2) keep a hash of the secret, never the secret.
# A setting for a third admin (ADMIN_3_* or any other number) stops the deployment.
shared_value() { sed -nE "s/^[[:space:]]*$1=[[:space:]]*([^#[:space:]]*).*$/\1/p" "$here/.env" | tail -1; }
admin_secret() {
  local extra; extra="$(grep -oE '^[[:space:]]*ADMIN_[0-9]+_[A-Z0-9_]*=' "$here/.env" | tr -d ' =' | grep -vE '^ADMIN_[12]_' | tr '\n' ' ')"
  [ -z "$extra" ] || { echo "DEPLOYMENT NOT DONE: [admin] the console has at most two admins (ADMIN_1_*, ADMIN_2_*): remove $extra from deploy/.env (ADR 0085)." >&2; exit 1; }
  local n key cur secret
  for n in 1 2; do
    key="ADMIN_${n}_TOTP_SECRET"
    if [ "$n" = 2 ] && { [ -z "$(shared_value ADMIN_2_USERNAME)" ] || [ -z "$(shared_value ADMIN_2_PHONE)" ] || [ -z "$(shared_value ADMIN_2_EMAIL)" ]; }; then continue; fi
    cur="$(sed -nE "s/^[[:space:]]*$key=[[:space:]]*([A-Z2-7]*).*$/\1/p" "$here/.env" | head -1)"
    [ -n "$cur" ] && continue
    secret="$(head -c 20 /dev/urandom | base32 | tr -d '=\n')"
    if grep -q "^[[:space:]]*$key=" "$here/.env"; then sed -i -E "s/^[[:space:]]*$key=.*/$key=$secret/" "$here/.env"
    else echo "$key=$secret" >> "$here/.env"; fi
    echo "[admin] made admin $n's authenticator secret ($key, saved in deploy/.env): its QR code is shown once the console is up."
  done
}
admin_mfa() {
  local n hash marker code try who secret ok
  for n in 1 2; do
    secret="$(sed -nE "s/^[[:space:]]*ADMIN_${n}_TOTP_SECRET=[[:space:]]*([A-Z2-7]*).*$/\1/p" "$here/.env" | head -1)"
    [ "$n" = 2 ] && [ -z "$secret" ] && continue
    who="$(shared_value "ADMIN_${n}_USERNAME")"
    hash="$(printf '%s' "$secret" | sha256sum | cut -d' ' -f1)"
    if [ "$n" = 1 ]; then marker="$here/.admin-mfa-done"; else marker="$here/.admin-$n-mfa-done"; fi
    if [ -f "$marker" ] && [ "$(head -1 "$marker")" = "$hash" ]; then echo "[admin] second factor of admin $n ($who): already set up on their phone for this secret."; continue; fi
    echo "[admin] admin $n ($who): scan this with YOUR authenticator app only if you are $who."
    "$@" exec -T api python -m salesai admin-enroll --show --admin "$n" || { echo "DEPLOYMENT NOT DONE: [admin] could not show the authenticator QR code of admin $n (above)." >&2; exit 1; }
    ok=""
    for try in 1 2 3; do
      read -r -p "Admin $n ($who): scan it, then type the 6-digit code the app shows now ($try of 3): " code </dev/tty || code=""
      [ -n "$code" ] || break
      if "$@" exec -T api python -m salesai admin-enroll --check "$code" --admin "$n"; then echo "$hash" > "$marker"; echo "[admin] second factor of admin $n confirmed."; ok=1; break; fi
      echo "   that code does not match (wait for the next code if it was about to change)"
    done
    [ -n "$ok" ] || { echo "DEPLOYMENT NOT DONE: [admin] the authenticator was not confirmed (admin $n, $who). Run scripts/stack.sh admin again to see the QR code." >&2; exit 1; }
  done
}

# ONE_SERVER=true (ADR 0092): web, gateway and admin share one server behind the edge part, which alone holds ports 80/443 and the three
# certificates. Each of those parts then serves plain http on 127.0.0.1 (its own domain blanked, in the temp copy only: deploy/.env is never written).
one_server() { [ "$(shared_value ONE_SERVER)" = true ]; }
one_server_settings() {
  one_server || return 0
  local k v
  for k in WEB_PORT WEB_TLS_PORT WEBHOOK_PORT WEBHOOK_TLS_PORT ADMIN_PORT ADMIN_TLS_PORT; do
    v="$(sed -nE "s/^$k=(.*)$/\1/p" "$2" | tail -1)"
    if [ "$v" = 80 ] || [ "$v" = 443 ]; then echo "DEPLOYMENT NOT DONE: ONE_SERVER=true: $k=$v, but ports 80 and 443 belong to the edge part. Use the defaults (8080, 8443, 8090, 8445, 8082, 8444)." >&2; exit 1; fi
  done
  case "$1" in web|gateway|admin)
    sed -i -E -e 's/^(SITE_DOMAIN|WEBHOOK_DOMAIN|ADMIN_DOMAIN)=.*/\1=/' -e 's/^(WEB_BIND|WEBHOOK_BIND|ADMIN_BIND)=.*/\1=127.0.0.1/' "$2" ;;
  esac
}

run_part() {
  local p="$1" dir="$here/$1"
  [ -d "$dir" ] || { echo "unknown part '$p' (migrate | web | gateway | agent | admin | edge | all)" >&2; exit 1; }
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
  one_server_settings "$p" "$clean"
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
  if one_server; then if [ "$action" = down ]; then order=(edge "${order[@]}"); else order+=(edge); fi; fi
  rule="$(printf '=%.0s' $(seq 72))"
  for p in "${order[@]}"; do printf '\n%s\n  %s\n%s\n' "$rule" "$(echo "$p" | tr a-z A-Z)" "$rule"; run_part "$p"; done
else
  run_part "$part"
fi
