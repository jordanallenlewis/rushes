#!/usr/bin/env bash
# Check, test and build everything in Blood: the kernels as blood/dist/librushes_kernels.so (.dylib on a Mac, .dll on
# Windows) and every folder of blood/engines as the program blood/dist/rushes-engine-<folder>. See blood/README.md.
set -euo pipefail
cd "$(dirname "$0")"
want=$(cat BLOOD_VERSION)
have=$(blood --version | awk '{print $2}')
[ "$have" = "$want" ] || { echo "Blood $have is installed, this needs exactly $want" >&2; exit 1; }
exe=""
case "$(uname -s)" in
Darwin) ext=dylib ;;
MINGW* | MSYS*) ext=dll exe=.exe ;; # Git Bash
*) ext=so ;;
esac
mkdir -p dist
dist=$(cd dist && pwd)
rm -f "$dist/librushes_kernels.$ext" "$dist"/rushes-engine-* # never leave an old build behind a failed one

# build <folder> <file to write> <arguments of blood build>...
build() {
  local folder=$1 file=$2 out
  shift 2
  (cd "$folder" && blood check && blood lint && blood test)
  out=$(cd "$folder" && blood build "$@" -o "$file" 2>&1) || { echo "$out" >&2; exit 1; }
  echo "$out"
  # Blood names compiler versions that are known to build loops wrongly. This code is loops, so that is a failure here.
  case "$out" in
  *miscompile*)
    rm -f "$file"
    echo "set BLOOD_CC to a Clang without this fault" >&2
    exit 1
    ;;
  esac
}

build kernels "$dist/librushes_kernels.$ext" rushes_kernels --emit cdylib --emit-header "$dist/rushes_kernels.h"
for folder in engines/*/; do
  build "$folder" "$dist/rushes-engine-$(basename "$folder")$exe"
done
echo "RUSHES_NATIVE_LIB=$dist/librushes_kernels.$ext"
