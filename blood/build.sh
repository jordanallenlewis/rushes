#!/usr/bin/env bash
# Check, test and build the Blood kernels: blood/dist/librushes_kernels.so (.dylib on a Mac). See blood/README.md.
set -euo pipefail
cd "$(dirname "$0")"
want=$(cat BLOOD_VERSION)
have=$(blood --version | awk '{print $2}')
[ "$have" = "$want" ] || { echo "Blood $have is installed, this needs exactly $want" >&2; exit 1; }
case "$(uname -s)" in
Darwin) ext=dylib ;;
MINGW* | MSYS*) ext=dll ;; # Git Bash
*) ext=so ;;
esac
mkdir -p dist
rm -f "dist/librushes_kernels.$ext" # never leave an old build behind a failed one
cd kernels
blood check
blood lint
blood test
out=$(blood build rushes_kernels --emit cdylib --emit-header ../dist/rushes_kernels.h -o "../dist/librushes_kernels.$ext" 2>&1) || { echo "$out" >&2; exit 1; }
echo "$out"
# Blood names compiler versions that are known to build loops wrongly. These kernels are loops, so that is a failure here.
case "$out" in
*miscompile*)
  rm -f "../dist/librushes_kernels.$ext"
  echo "set BLOOD_CC to a Clang without this fault" >&2
  exit 1
  ;;
esac
echo "RUSHES_NATIVE_LIB=$(cd ../dist && pwd)/librushes_kernels.$ext"
