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

# A deployment is not done when the containers start: it is done when the part has really talked to what it depends on. After every `up`, each part runs the product's own check
# (`python -m salesai doctor <role> --deploy`): a login to the database with each of its logins, every migration applied, and, for the agent, a REAL call to the model with the configured
# key (the stand-in model fails it), for the gateway Meta reachable and the platform token accepted. Any failure stops here with a non-zero exit. There is no way to skip it.
wait_part() {
  local deadline=$((SECONDS + 180)) ids id st bad wait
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
    [ $SECONDS -lt $deadline ] || { echo "not healthy after 180 s:$wait"; return 1; }
    sleep 3
  done
}

verify_part() {
  local p="$1"; shift
  echo "[$p] verifying the deployment with real calls..."
  if [ "$p" = migrate ]; then
    "$@" run --rm migrate doctor migrate --deploy || { echo "DEPLOYMENT NOT DONE: [$p] a check failed (above). Fix what it says and run this again." >&2; exit 1; }
  else
    local why pair svc role pairs
    why="$(wait_part "$@")" || { "$@" stop >/dev/null 2>&1; echo "DEPLOYMENT NOT DONE: [$p] $why. It was stopped. See: scripts/stack.sh $p logs" >&2; exit 1; }
    # service:role pairs: the web part is checked twice, the API for the database and the timers for the alert destination
    case "$p" in web) pairs="api:api scheduler:scheduler" ;; gateway) pairs="send:worker" ;; agent) pairs="agent:worker" ;; admin) pairs="api:admin" ;; esac
    for pair in $pairs; do
      svc="${pair%%:*}"; role="${pair##*:}"
      "$@" exec -T "$svc" python -m salesai doctor "$role" --deploy || { "$@" stop >/dev/null 2>&1; echo "DEPLOYMENT NOT DONE: [$p] a check failed (above). The part was stopped. Fix what it says and run this again; nothing is deployed until every check is OK." >&2; exit 1; }
    done
  fi
  echo "[$p] verified."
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
  # compose would read a note after an EMPTY value (KEY=   # note) as the value: give it a cleaned copy (deploy/.env.compose, git-ignored)
  sed -E -e '/^[[:space:]]*#/d' -e '/^[[:space:]]*$/d' -e 's/^([A-Z][A-Z0-9_]*)=[[:space:]]*#.*$/\1=/' -e 's/[[:space:]]+#.*$//' "$envfile" > "$here/.env.compose"
  export CHATDEAL_SETTINGS="$here/.env.compose"
  local base=(docker compose --env-file "$CHATDEAL_SETTINGS" -f "$dir/docker-compose.yml")
  case "$action" in
    up)
      if [ "$p" = migrate ]; then
        [ "$build" = 1 ] && "${base[@]}" build
        "${base[@]}" run --rm migrate
      else
        local a=(up -d); [ "$build" = 1 ] && a+=(--build)
        "${base[@]}" "${a[@]}" "${scales[@]}"
      fi
      verify_part "$p" "${base[@]}" ;;
    down) [ "$p" = migrate ] || "${base[@]}" down ;;
    logs) [ "$p" = migrate ] || "${base[@]}" logs -f --tail 50 ;;
    ps)   [ "$p" = migrate ] || "${base[@]}" ps ;;
  esac
}

if [ "$part" = all ]; then
  if [ "$action" = down ]; then order=(agent gateway admin web); else order=(migrate web admin gateway agent); fi
  for p in "${order[@]}"; do echo "== $p =="; run_part "$p"; done
else
  run_part "$part"
fi
