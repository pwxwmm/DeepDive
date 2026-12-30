#!/usr/bin/env bash
# Submit an artifact to Apple notarization. Uses App Store Connect API key when
# provided, otherwise Apple ID + app-specific password. Optionally staples the
# given path after success.
set -euo pipefail

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 /path/artifact.zip|.dmg [staple-path]" >&2
  exit 2
fi
ARTIFACT="$1"
STAPLE="${2:-}"
KEY_FILE=""
cleanup() {
  if [ -n "$KEY_FILE" ]; then rm -f "$KEY_FILE"; fi
}
trap cleanup EXIT

if [ -n "${APPLE_API_KEY_P8_BASE64:-}" ] && [ -n "${APPLE_API_KEY_ID:-}" ] && [ -n "${APPLE_API_ISSUER_ID:-}" ]; then
  KEY_FILE="$(mktemp "${TMPDIR:-/tmp}/deepdive-notary.XXXXXX")"
  printf '%s' "$APPLE_API_KEY_P8_BASE64" | /usr/bin/base64 --decode > "$KEY_FILE" 2>/dev/null || \
    printf '%s' "$APPLE_API_KEY_P8_BASE64" | /usr/bin/base64 -D > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  AUTH=(--key "$KEY_FILE" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER_ID")
elif [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_APP_PASSWORD:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ]; then
  AUTH=(--apple-id "$APPLE_ID" --password "$APPLE_APP_PASSWORD" --team-id "$APPLE_TEAM_ID")
else
  echo "Error: configure App Store Connect API key or Apple ID notarization secrets." >&2
  exit 1
fi

/usr/bin/xcrun notarytool submit "$ARTIFACT" "${AUTH[@]}" --wait
if [ -n "$STAPLE" ]; then
  /usr/bin/xcrun stapler staple "$STAPLE"
  /usr/bin/xcrun stapler validate "$STAPLE"
  /usr/bin/spctl --assess --type execute --verbose=2 "$STAPLE" || \
    /usr/bin/spctl --assess --type open --context context:primary-signature --verbose=2 "$STAPLE"
fi
