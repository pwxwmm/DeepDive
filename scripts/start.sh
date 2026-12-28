#!/usr/bin/env bash
# Start DeepDive: local CPU gateway + macOS client (voice + overlay).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3)"
fi

# Read simple KEY=VALUE lines from .env without sourcing arbitrary shell code.
# shellcheck disable=SC1091
source "$ROOT/scripts/lib_env.sh"

HOST="${DEEPDIVE_GATEWAY_HOST:-$(envval DEEPDIVE_GATEWAY_HOST .env)}"
HOST="${HOST:-127.0.0.1}"
PORT="${DEEPDIVE_GATEWAY_PORT:-$(envval DEEPDIVE_GATEWAY_PORT .env)}"
PORT="${PORT:-8151}"
GW_URL="${DEEPDIVE_GATEWAY_URL:-$(envval DEEPDIVE_GATEWAY_URL .env)}"
GW_URL="${GW_URL:-http://$HOST:$PORT}"
export DEEPDIVE_GATEWAY_URL="$GW_URL"
export DEEPDIVE_GATEWAY_HOST="$HOST"
export DEEPDIVE_GATEWAY_PORT="$PORT"

LOG="${DEEPDIVE_GATEWAY_LOG:-${TMPDIR:-/tmp}/deepdive-gateway.log}"
"$PY" -m uvicorn deepdive.server.app:app --host "$HOST" --port "$PORT" >"$LOG" 2>&1 &
GW_PID=$!
cleanup_gateway() {
  kill "$GW_PID" 2>/dev/null || true
  wait "$GW_PID" 2>/dev/null || true
}
trap cleanup_gateway EXIT INT TERM

HEALTH_OK=0
for _ in $(seq 1 40); do
  CODE="$(curl -s -m 2 -o /dev/null -w '%{http_code}' "http://$HOST:$PORT/api/health" 2>/dev/null || true)"
  if [[ "$CODE" == "200" || "$CODE" == "401" ]]; then
    HEALTH_OK=1
    break
  fi
  sleep 0.25
done

if [[ "$HEALTH_OK" -ne 1 ]]; then
  echo "[DeepDive] gateway did not become healthy; log tail ($LOG):" >&2
  tail -n 20 "$LOG" >&2 || true
fi

echo "[DeepDive] gateway: http://$HOST:$PORT  (log: $LOG)"
# Client process never receives the model API key; only the gateway does.
export DEEPDIVE_CLIENT_ONLY=1
# Do not `exec`: keep this shell alive so the EXIT trap stops the gateway.
set +e
"$PY" -m deepdive.client.app "$@"
CLIENT_RC=$?
set -e
exit "$CLIENT_RC"
