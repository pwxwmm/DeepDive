#!/usr/bin/env bash
# Build a minimal macOS .app launcher bundle for DeepDive in ./dist (or $1).
# It wraps the local checkout + virtualenv and gives macOS a stable app identity
# (bundle id com.deepdive.client) for Screen Recording / Accessibility / Microphone grants.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
APP="$OUT/DeepDive.app"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>DeepDive</string>
  <key>CFBundleDisplayName</key><string>DeepDive 深潜</string>
  <key>CFBundleIdentifier</key><string>com.deepdive.client</string>
  <key>CFBundleVersion</key><string>0.1.0</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleExecutable</key><string>DeepDive</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>DeepDive 需要麦克风用于本地语音识别，音频不会上传。</string>
  <key>NSAppleEventsUsageDescription</key><string>DeepDive 使用系统自动化切换应用窗口。</string>
  <key>NSPrincipalClass</key><string>NSApplication</string>
</dict>
</plist>
PLIST

cat > "$APP/Contents/MacOS/DeepDive" <<EOF
#!/bin/bash
# DeepDive launcher: starts local CPU gateway + macOS client from the project checkout.
set -euo pipefail
ROOT="\$(cd "\$(dirname "\${BASH_SOURCE[0]}")/../../../.." 2>/dev/null && pwd || true)"
if [ ! -x "\$ROOT/scripts/start.sh" ]; then
  ROOT="$ROOT"
fi
exec "\$ROOT/scripts/start.sh" "\$@"
EOF
chmod +x "$APP/Contents/MacOS/DeepDive" "$ROOT/scripts/start.sh" 2>/dev/null || true
echo "Built: $APP"
echo "Run:   open \"$APP\""
echo "Note:  the bundle wraps this checkout + .venv; re-run build_app.sh if you move the repo."
