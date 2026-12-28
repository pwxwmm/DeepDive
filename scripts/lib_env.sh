#!/usr/bin/env bash
# Safe .env value reader (no sourcing arbitrary shell, works with set -euo pipefail).
envval() {
  local key="$1"
  local file="${2:-.env}"
  [[ -f "$file" ]] || return 0
  {
    grep -E "^${key}=" "$file" 2>/dev/null | tail -n 1 | cut -d= -f2- | sed -E "s/^[\"']//; s/[\"']\$//"
  } || true
  return 0
}
