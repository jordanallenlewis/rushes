#!/usr/bin/env bash
# Sign, notarize and staple the Mac disk image, with the secrets of docs/desktop.md, Signing setup. Tauri does the same for
# the app inside it, and removes its keychain when it ends, so this makes one of its own.
set -euo pipefail
dmg="$1"
folder="$(mktemp -d)"
keychain="$folder/dmg.keychain-db"
password="$(uuidgen)"
before="$(security list-keychains -d user | tr -d '"')"
# shellcheck disable=SC2086 # one word per keychain
clean() { security list-keychains -d user -s $before; security delete-keychain "$keychain" || true; rm -rf "$folder"; }
trap clean EXIT
umask 077
printf '%s' "$APPLE_CERTIFICATE" | base64 --decode > "$folder/certificate.p12"
printf '%s' "$APPLE_API_KEY_P8" > "$folder/notary.p8"
security create-keychain -p "$password" "$keychain"
security set-keychain-settings -lut 3600 "$keychain"
security unlock-keychain -p "$password" "$keychain"
security import "$folder/certificate.p12" -k "$keychain" -P "$APPLE_CERTIFICATE_PASSWORD" -T /usr/bin/codesign
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$password" "$keychain" > /dev/null
# shellcheck disable=SC2086
security list-keychains -d user -s "$keychain" $before
codesign --force --timestamp --sign "$APPLE_SIGNING_IDENTITY" --keychain "$keychain" "$dmg"
xcrun notarytool submit "$dmg" --key "$folder/notary.p8" --key-id "$APPLE_API_KEY" --issuer "$APPLE_API_ISSUER" --wait --timeout 45m
xcrun stapler staple "$dmg"
