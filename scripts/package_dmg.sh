#!/usr/bin/env bash
# Create a compressed DMG from a DeepDive.app bundle.
set -euo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 /path/DeepDive.app /path/DeepDive.dmg [volume-name]" >&2
  exit 2
fi
APP="$1"
DMG="$2"
VOL="${3:-DeepDive}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/deepdive-dmg.XXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/DeepDive.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
mkdir -p "$(dirname "$DMG")"
/usr/bin/hdiutil create -volname "$VOL" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
echo "Created DMG: $DMG"
