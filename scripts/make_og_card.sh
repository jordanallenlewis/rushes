#!/usr/bin/env bash
# Render site/assets/brand/og-card.png (1200x630) from og-card.html with headless Chromium or Chrome.
#   scripts/make_og_card.sh [path-to-chrome]
set -euo pipefail
cd "$(dirname "$0")/.."
chrome="${1:-${CHROME:-$(command -v chromium chromium-browser google-chrome 2>/dev/null | head -1)}}"
[[ -x "$chrome" ]] || { echo "pass the path to Chromium or Chrome (or set CHROME)"; exit 1; }
out="site/assets/brand/og-card.png"
"$chrome" --headless=new --no-sandbox --disable-gpu --hide-scrollbars --force-device-scale-factor=1 \
  --window-size=1200,630 --virtual-time-budget=3000 --allow-file-access-from-files \
  --screenshot="$PWD/$out" "file://$PWD/site/assets/brand/og-card.html" >/dev/null 2>&1
echo "wrote $out ($(stat -c %s "$out") bytes)"
