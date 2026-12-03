#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
temporary="$(mktemp -d)"
trap 'rm -rf "$temporary"' EXIT

printf '%s\n' '#!/usr/bin/env bash' 'printf "<%s>\\n" "$@"' >"$temporary/procyon"
chmod +x "$temporary/procyon"

output="$({
  cd "$temporary"
  PROCYON_SKIP_GIT_IDENTITY=1 \
    PROCYON_WORKER_ARGS='--only analysis --analysis-only "Some Area"' \
    "$ROOT/scripts/docker-entrypoint" ./procyon work --loop
})"
expected=$'<work>\n<--loop>\n<--only>\n<analysis>\n<--analysis-only>\n<Some Area>'
test "$output" = "$expected"
echo "[OK ] worker options are appended as distinct arguments"

output="$({
  cd "$temporary"
  PROCYON_SKIP_GIT_IDENTITY=1 PROCYON_WORKER_ARGS='' \
    "$ROOT/scripts/docker-entrypoint" ./procyon work --loop
})"
test "$output" = $'<work>\n<--loop>'
echo "[OK ] an empty option setting leaves the worker command unchanged"

output="$({
  cd "$temporary"
  PROCYON_SKIP_GIT_IDENTITY=1 PROCYON_WORKER_ARGS='--only analysis' \
    "$ROOT/scripts/docker-entrypoint" ./procyon doctor
})"
test "$output" = '<doctor>'
echo "[OK ] worker options do not affect other container commands"

marker="$temporary/should-not-exist"
output="$({
  cd "$temporary"
  PROCYON_SKIP_GIT_IDENTITY=1 \
    PROCYON_WORKER_ARGS="--analysis-only '\$(touch $marker)'" \
    "$ROOT/scripts/docker-entrypoint" ./procyon work --loop
})"
test ! -e "$marker"
test "$output" = $'<work>\n<--loop>\n<--analysis-only>\n<$(touch '"$marker"$')>'
echo "[OK ] worker options are parsed without shell evaluation"

set +e
error="$(
  cd "$temporary"
  PROCYON_SKIP_GIT_IDENTITY=1 PROCYON_WORKER_ARGS="'" \
    "$ROOT/scripts/docker-entrypoint" ./procyon work --loop 2>&1
)"
status=$?
set -e
test "$status" -ne 0
[[ "$error" == procyon-entrypoint:*PROCYON_WORKER_ARGS*invalid\ quoting* ]]
[[ "$error" != *Traceback* ]]
echo "[OK ] malformed quoting fails closed with a useful error"
