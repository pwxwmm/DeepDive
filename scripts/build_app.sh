#!/usr/bin/env bash
# Build a minimal macOS .app launcher bundle for DeepDive in ./dist (or $1).
# It wraps the local checkout + virtualenv and gives macOS a stable app identity
# (bundle id com.deepdive.client) for Screen Recording / Accessibility / Microphone grants.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ "$#" -ge 1 ]; then
  OUT="$1"
  APP="$OUT/DeepDive.app"
elif [ "${DEEPDIVE_NO_INSTALL:-0}" != "1" ] && [ -d /Applications ] && [ -w /Applications ]; then
  OUT="/Applications"
  APP="/Applications/DeepDive.app"
else
  OUT="$ROOT/dist"
  APP="$OUT/DeepDive.app"
fi
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$ROOT/deepdive/__init__.py" | head -n 1)"
[ -n "$VERSION" ] || VERSION="0.0.0"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>DeepDive</string>
  <key>CFBundleDisplayName</key><string>DeepDive 深潜</string>
  <key>CFBundleIdentifier</key><string>com.deepdive.client</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleExecutable</key><string>DeepDive</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.productivity</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>DeepDive 需要麦克风用于本地语音识别，音频不会上传。</string>
  <key>NSAppleEventsUsageDescription</key><string>DeepDive 使用系统自动化切换应用窗口。</string>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
PLIST

# Resolve the real Homebrew/framework Python runtime + virtualenv assets BEFORE
# anything else. The launcher must stay a native Mach-O executable inside the
# bundle: a bash `exec` into Homebrew's python stub re-execs Python.app, which
# breaks RunningBoard/LaunchServices identity on macOS 26/27 (MenuBarAgent logs
# "mismatched pid version", the status item never appears, and TCC lists
# Python.app instead of DeepDive).
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  echo "Error: virtualenv not found at $PY (create .venv first)." >&2
  exit 1
fi
PY_LIB="$("$PY" - <<'PYLIB'
import os
import sys

candidates = [
    os.path.join(sys.base_prefix, "Python"),
    os.path.join(sys.base_prefix, "lib", f"libpython{sys.version_info.major}.{sys.version_info.minor}.dylib"),
]
for path in candidates:
    if os.path.exists(path):
        print(os.path.realpath(path))
        break
else:
    raise SystemExit("libpython not found under " + sys.base_prefix)
PYLIB
)"
if [ ! -f "$PY_LIB" ]; then
  echo "Error: Python runtime library not found." >&2
  exit 1
fi

CC_BIN="${CC:-$(command -v clang || command -v cc || true)}"
if [ -z "$CC_BIN" ]; then
  echo "Error: clang is required to compile the DeepDive.app launcher." >&2
  exit 1
fi

# Make the bundle self-identifying as a Python venv without copying the whole
# virtualenv: Contents/pyvenv.cfg + Contents/lib -> checkout .venv/lib.
rm -rf "$APP/Contents/pyvenv.cfg" "$APP/Contents/lib" "$APP/Contents/lib64"
if [ -f "$ROOT/.venv/pyvenv.cfg" ]; then
  cp "$ROOT/.venv/pyvenv.cfg" "$APP/Contents/pyvenv.cfg"
else
  "$PY" - <<'PYCFG' > "$APP/Contents/pyvenv.cfg"
import os
import sys
print(f"home = {os.path.dirname(sys._base_executable)}")
print("include-system-site-packages = false")
print(f"version = {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")
PYCFG
fi
VENV_LIB="$ROOT/.venv/lib"
[ -d "$VENV_LIB" ] || VENV_LIB="$ROOT/.venv/lib64"
if [ -d "$VENV_LIB" ]; then
  ln -sfn "$VENV_LIB" "$APP/Contents/lib"
fi

escape_c() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
PY_LIB_ESC="$(escape_c "$PY_LIB")"
ENTRY_ESC="$(escape_c "$ROOT/scripts/app_entry.py")"
LAUNCHER_C="$(mktemp "${TMPDIR:-/tmp}/deepdive-launcher.XXXXXX.c")"
cat > "$LAUNCHER_C" <<'CEOF'
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>

#ifndef PY_LIB_PATH
#error "PY_LIB_PATH must be defined"
#endif
#ifndef ENTRY_SCRIPT
#error "ENTRY_SCRIPT must be defined"
#endif

typedef int (*py_bytes_main_fn)(int, char **);

int main(int argc, char **argv) {
    void *handle = dlopen(PY_LIB_PATH, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) {
        fprintf(stderr, "DeepDive: failed to load Python runtime: %s\n", dlerror());
        return 1;
    }
    py_bytes_main_fn py_main = (py_bytes_main_fn)dlsym(handle, "Py_BytesMain");
    if (!py_main) {
        fprintf(stderr, "DeepDive: Py_BytesMain missing from %s\n", PY_LIB_PATH);
        return 1;
    }
    char **nargv = calloc((size_t)argc + 3, sizeof(char *));
    if (!nargv) {
        return 1;
    }
    nargv[0] = argv[0];
    nargv[1] = ENTRY_SCRIPT;
    for (int i = 1; i < argc; i++) {
        nargv[i + 1] = argv[i];
    }
    int rc = py_main(argc + 1, nargv);
    free(nargv);
    return rc;
}
CEOF
"$CC_BIN" -O2 -Wall -DPY_LIB_PATH="\"${PY_LIB_ESC}\"" -DENTRY_SCRIPT="\"${ENTRY_ESC}\"" "$LAUNCHER_C" -o "$APP/Contents/MacOS/DeepDive"
rm -f "$LAUNCHER_C"
chmod +x "$APP/Contents/MacOS/DeepDive" "$ROOT/scripts/start.sh" "$ROOT/scripts/run_gateway.sh" "$ROOT/scripts/app_entry.py" 2>/dev/null || true

# App icon: copy the prebuilt 16–512pt (@1x/@2x) twilight-purple whale-tail .icns.
ICON_SRC="$ROOT/deepdive/client/assets/DeepDive.icns"
if [ ! -f "$ICON_SRC" ]; then
  ICON_SRC="$ROOT/design/logo/DeepDive.icns"
fi
if [ -f "$ICON_SRC" ]; then
  cp "$ICON_SRC" "$APP/Contents/Resources/AppIcon.icns"
else
  echo "Warning: DeepDive.icns not found; app bundle will use the default icon." >&2
fi

echo "Built: $APP (v$VERSION)"
echo "Run:   open \"$APP\""
echo "Note:  the bundle wraps this checkout + .venv; re-run build_app.sh if you move the repo."
