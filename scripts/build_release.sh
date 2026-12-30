#!/usr/bin/env bash
# Build a self-contained DeepDive.app (Python runtime + dependencies + models).
# Output defaults to dist/DeepDive.app; no repository checkout or ~/.venv needed
# on the target machine.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
OUT="${1:-$ROOT/dist}"
mkdir -p "$OUT"

PY="${PYTHON:-$ROOT/.venv/bin/python}"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3)"
fi
if ! "$PY" -c 'import PyInstaller' >/dev/null 2>&1; then
  echo "Error: PyInstaller is not installed. Run: $PY -m pip install -r requirements-build.txt" >&2
  exit 1
fi

if [ "${DEEPDIVE_SKIP_MODELS:-0}" != "1" ]; then
  "$PY" scripts/download_models.py
fi

rm -rf "$OUT/DeepDive.app" "$OUT/DeepDive"
"$PY" -m PyInstaller --noconfirm --clean --distpath "$OUT" --workpath "$ROOT/build/pyinstaller" DeepDive.spec

APP="$OUT/DeepDive.app"
if [ ! -x "$APP/Contents/MacOS/DeepDive" ]; then
  echo "Error: build completed without Contents/MacOS/DeepDive" >&2
  exit 1
fi

# Smoke check in a clean process: verifies native modules + bundled models/assets.
if ! "$APP/Contents/MacOS/DeepDive" --deepdive-selfcheck; then
  echo "Error: self-contained bundle failed --deepdive-selfcheck" >&2
  exit 1
fi

echo "Built self-contained bundle: $APP"
du -sh "$APP" || true
