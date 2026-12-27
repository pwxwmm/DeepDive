#!/usr/bin/env bash
# Start DeepDive: local CPU gateway + macOS client (voice + overlay).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3)"
fi

# Load .env for shell-side defaults (both processes also load it themselves).
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

HOST="${DEEPDIVE_GATEWAY_HOST:-127.0.0.1}"
PORT="${DEEPDIVE_GATEWAY_PORT:-8151}"
export DEEPDIVE_GATEWAY_URL="${DEEPDIVE_GATEWAY_URL:-http://$HOST:$PORT}"

LOG="${DEEPDIVE_GATEWAY_LOG:-${TMPDIR:-/tmp}/deepdive-gateway.log}"
"$PY" -m uvicorn deepdive.server.app:app --host "$HOST" --port "$PORT" >"$LOG" 2>&1 &
GW_PID=$!
trap 'kill "$GW_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 40); do
  if curl -sf "http://$HOST:$PORT/api/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

echo "[DeepDive] gateway: http://$HOST:$PORT  (log: $LOG)"
exec "$PY" -m deepdive.client.app "$@"
