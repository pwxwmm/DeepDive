#!/usr/bin/env bash
# Sign every Mach-O inside DeepDive.app from deepest to root, then the bundle.
# Developer ID uses hardened runtime + timestamp + keychain; "-" is plain ad-hoc.
# Never uses --deep.
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 /path/DeepDive.app 'Developer ID Application: ...' [entitlements.plist]" >&2
  exit 2
fi

APP="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
IDENTITY="$2"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENT="${3:-$ROOT/packaging/entitlements.plist}"
KEYCHAIN="${DEEPDIVE_KEYCHAIN_PATH:-}"

if [ ! -d "$APP" ]; then
  echo "Error: app bundle not found: $APP" >&2
  exit 1
fi

# Deepest files first (frameworks, Python extension modules, dylibs, helpers).
python3 - "$APP" "$IDENTITY" "$ENT" "$KEYCHAIN" <<'PY'
import os
import subprocess
import sys
from pathlib import Path

app = Path(sys.argv[1])
identity, entitlements, keychain = sys.argv[2:5]
adhoc = identity == "-"
base = ["/usr/bin/codesign", "--force", "--sign", identity]
if not adhoc:
    base += ["--options", "runtime", "--timestamp"]
    if keychain:
        base += ["--keychain", keychain]

files = []
for root, _dirs, names in os.walk(app):
    for name in names:
        p = Path(root) / name
        if p.is_symlink() or not p.is_file():
            continue
        try:
            kind = subprocess.run(["file", "-b", str(p)], capture_output=True, text=True, timeout=8).stdout
        except Exception:
            continue
        if "Mach-O" in kind:
            files.append(p)
files.sort(key=lambda p: (len(p.parts), str(p)), reverse=True)
print(f"Signing {len(files)} Mach-O files inside {app.name} with {identity[:56]}…")
for i, p in enumerate(files, 1):
    cmd = list(base)
    is_lib = p.suffix in (".dylib", ".so") or p.name.startswith("lib")
    if not adhoc and not is_lib:
        cmd += ["--entitlements", entitlements]
    cmd.append(str(p))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        print(r.stderr[-1200:], file=sys.stderr)
        raise SystemExit(f"codesign failed for {p}")
    if i % 25 == 0:
        print(f"  signed {i}/{len(files)}")
PY

# Sign the containing bundle last (seals Info.plist + Resources).
CMD=(/usr/bin/codesign --force --sign "$IDENTITY")
if [ "$IDENTITY" != "-" ]; then
  CMD+=(--options runtime --timestamp --entitlements "$ENT")
  if [ -n "$KEYCHAIN" ]; then CMD+=(--keychain "$KEYCHAIN"); fi
fi
CMD+=("$APP")
"${CMD[@]}"
/usr/bin/codesign --verify --deep --strict --verbose=2 "$APP"
echo "Signed and verified: $APP"
