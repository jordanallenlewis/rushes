#!/usr/bin/env bash
# Install Ubuntu packages on a GitHub-hosted runner. The runner image ships third-party apt repositories (Microsoft,
# Azure CLI) that Rushes never uses; when one of them fails ("403 Forbidden", "no longer signed"), apt-get update exits
# 100 and a green change goes red. Drop them first, then try each step three times for a transient mirror error. A
# mirror can also stop answering without an error, so every try has a time limit.
set -euo pipefail
sudo rm -f /etc/apt/sources.list.d/microsoft-prod.* /etc/apt/sources.list.d/azure-cli.*

try() { # try <seconds> <command...>
  local limit=$1 n
  shift
  for n in 1 2 3; do
    sudo timeout -k 10 "$limit" "$@" && return
    echo "try $n of 3 failed: $*" >&2
    if [ "$n" -lt 3 ]; then
      sleep "${APT_RETRY_WAIT:-15}"
      sudo dpkg --configure -a || true # an install cut off by the limit can leave packages half configured
    fi
  done
  return 1
}

try 120 apt-get -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 update
try 300 env DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::http::Timeout=20 -o Acquire::https::Timeout=20 install -y --no-install-recommends "$@"
