#!/usr/bin/env bash
# Run the local DeepDive gateway in the foreground (used by app_entry.py / .app).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PY" ]]; then
  PY="$(command -v python3)"
fi

# shellcheck disable=SC1091
source "$ROOT/scripts/lib_env.sh"

HOST="${DEEPDIVE_GATEWAY_HOST:-$(envval DEEPDIVE_GATEWAY_HOST .env)}"
HOST="${HOST:-127.0.0.1}"
PORT="${DEEPDIVE_GATEWAY_PORT:-$(envval DEEPDIVE_GATEWAY_PORT .env)}"
PORT="${PORT:-8151}"
export DEEPDIVE_GATEWAY_HOST="$HOST"
export DEEPDIVE_GATEWAY_PORT="$PORT"

exec "$PY" -m uvicorn deepdive.server.app:app --host "$HOST" --port "$PORT"
