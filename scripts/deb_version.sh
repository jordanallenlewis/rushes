#!/usr/bin/env bash
# Tauri writes 0.4.0-beta.1 into a .deb as it is. To Debian that is newer than 0.4.0, so the finished version would not
# install over a beta. Debian's own spelling, 0.4.0~beta.1, sorts before it. The file keeps its name.
set -euo pipefail
for deb in "$@"; do
  version="$(dpkg-deb -f "$deb" Version)"
  case "$version" in *-alpha.*|*-beta.*|*-rc.*|*-0.*) ;; *) echo "$deb: $version is fine"; continue ;; esac
  fixed="${version/-/\~}"
  dpkg --compare-versions "$fixed" lt "${version%%-*}"
  at="$(mktemp -d)"
  dpkg-deb -R "$deb" "$at/package"
  sed -i "s/^Version: .*/Version: $fixed/" "$at/package/DEBIAN/control"
  dpkg-deb --root-owner-group -Zxz -b "$at/package" "$at/new.deb" > /dev/null
  mv "$at/new.deb" "$deb"
  rm -r "$at"
  echo "$deb: $version is now $(dpkg-deb -f "$deb" Version)"
done
