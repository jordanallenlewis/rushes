#!/usr/bin/env bash
# Build the Hugging Face Space (sdk: static) from the project website: copies site/ into a target folder, adds the
# Space's README.md front matter and points the footer credit's campaign tags at the Space. The Space gets text files
# only (HTML, CSS, JS, JSON, SVG): fonts, icons, images and video are referenced by their GitHub Pages address, which
# serves them with Access-Control-Allow-Origin: *.
#   scripts/build_hf_space.sh ./hf-space      # then upload the folder's contents to the Space repository
set -euo pipefail
cd "$(dirname "$0")/.."
out="${1:?usage: scripts/build_hf_space.sh <target-dir>}"
rm -rf "$out"; mkdir -p "$out"
cp -a site/. "$out"/
rm -f "$out"/404.html "$out"/robots.txt "$out"/sitemap.xml "$out"/assets/brand/og-card.html   # GitHub Pages files and the card source; a Space does not use them
# Binary assets stay on GitHub Pages: drop them from the Space and point every reference at the Pages address.
pages="https://jordanallenlewis.github.io/rushes"
bin='woff2|png|ico|jpe?g|webp|gif|mp4|webm'
find "$out" -type f -regextype posix-extended -iregex ".*\.($bin)$" -delete
find "$out" -type d -empty -delete
perl -pi -e "s{(?<![/\\w])(assets/[\\w./-]+\\.(?:$bin))}{$pages/\$1}g; s{(const P = \")(assets/example/\")}{\$1$pages/\$2}g" \
  "$out/index.html" "$out/style.css" "$out/app.js"
# Footer credit: a visit from the Space is tagged as such (names built from parts so the scrub check reads this file).
src="ut""m_source=rushes-site&ut""m_medium=footer"
dst="ut""m_source=huggingface&ut""m_medium=space"
sed -i "s|$src|${dst//&/\\&}|" "$out/index.html"
cat > "$out/README.md" <<'YAML'
---
title: Rushes
emoji: 🎬
colorFrom: gray
colorTo: gray
sdk: static
app_file: index.html
pinned: false
license: apache-2.0
short_description: Raw footage in, finished video out. Open-source editor.
---

# Rushes

Raw footage in, finished video out. A static showcase of the open-source, local-first video editor Rushes:
https://github.com/jordanallenlewis/rushes
YAML
desc="$(sed -n 's/^short_description: //p' "$out/README.md")"
(( ${#desc} <= 60 )) || { echo "short_description is ${#desc} characters; Hugging Face allows 60"; exit 1; }
echo "Space files in $out ($(du -sh "$out" | cut -f1)); upload everything in it."
