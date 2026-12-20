#!/usr/bin/env bash
# Install Ubuntu packages on a GitHub-hosted runner. The runner image ships third-party apt repositories (Microsoft,
# Azure CLI) that Rushes never uses; when one of them fails ("403 Forbidden", "no longer signed"), apt-get update exits
# 100 and a green change goes red. Drop them first, then retry the update once for a transient mirror error.
set -euo pipefail
sudo rm -f /etc/apt/sources.list.d/microsoft-prod.* /etc/apt/sources.list.d/azure-cli.*
sudo apt-get update || { sleep 15; sudo apt-get update; }
sudo apt-get install -y --no-install-recommends "$@"
