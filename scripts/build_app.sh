#!/usr/bin/env bash
# Build a minimal macOS .app launcher bundle for DeepDive in ./dist (or $1).
# It wraps the local checkout + virtualenv and gives macOS a stable app identity
# (bundle id com.deepdive.client) for Screen Recording / Accessibility / Microphone grants.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
APP="$OUT/DeepDive.app"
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

cat > "$APP/Contents/MacOS/DeepDive" <<EOF
#!/bin/bash
# DeepDive launcher: exec into Python so LaunchServices sees a real NSApplication
# (a lingering bash parent would make Finder report "not responding" on reopen).
set -euo pipefail
ROOT="$ROOT"
PY="\$ROOT/.venv/bin/python"
if [ ! -x "\$PY" ]; then
  PY="\$(command -v python3)"
fi
exec "\$PY" "\$ROOT/scripts/app_entry.py" "\$@"
EOF
chmod +x "$APP/Contents/MacOS/DeepDive" "$ROOT/scripts/start.sh" "$ROOT/scripts/run_gateway.sh" "$ROOT/scripts/app_entry.py" 2>/dev/null || true

# Optional app icon: render a crisp .icns with Pillow + iconutil (skipped if unavailable).
ICONSET="$APP/Contents/Resources/AppIcon.iconset"
rm -rf "$ICONSET"
PY="$ROOT/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$(command -v python3 || true)"
fi
if [ -n "$PY" ] && command -v iconutil >/dev/null 2>&1; then
  mkdir -p "$ICONSET"
  if "$PY" - "$ICONSET" <<'PYICON'
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception:
    raise SystemExit(1)

out = Path(sys.argv[1])
base = 1024
img = Image.new("RGBA", (base, base), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((60, 60, base - 60, base - 60), radius=220, fill=(58, 124, 255, 255))
d.rounded_rectangle((94, 94, base - 94, base - 94), radius=188, outline=(255, 255, 255, 70), width=10)
font = None
for path in (
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/PingFang.ttc",
):
    try:
        font = ImageFont.truetype(path, 600)
        break
    except Exception:
        continue
if font is None:
    font = ImageFont.load_default()
try:
    bbox = d.textbbox((0, 0), "D", font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((base - w) / 2 - bbox[0], (base - h) / 2 - bbox[1] - 18), "D", font=font, fill=(255, 255, 255, 255))
except Exception:
    pass
sizes = {
    "icon_16x16.png": 16,
    "icon_16x16@2x.png": 32,
    "icon_32x32.png": 32,
    "icon_32x32@2x.png": 64,
    "icon_128x128.png": 128,
    "icon_128x128@2x.png": 256,
    "icon_256x256.png": 256,
    "icon_256x256@2x.png": 512,
    "icon_512x512.png": 512,
    "icon_512x512@2x.png": 1024,
}
for name, sz in sizes.items():
    img.resize((sz, sz), Image.LANCZOS).save(out / name)
PYICON
  then
    iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns" >/dev/null 2>&1 || true
  fi
  rm -rf "$ICONSET"
fi

echo "Built: $APP (v$VERSION)"
echo "Run:   open \"$APP\""
echo "Note:  the bundle wraps this checkout + .venv; re-run build_app.sh if you move the repo."
