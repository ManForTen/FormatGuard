#!/bin/bash
# Pinned local installation for Apple Silicon only.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Expected macOS arm64" >&2; exit 1; }
mkdir -p .runtime
cd .runtime
archive=helm-v3.19.4-darwin-arm64.tar.gz
if [[ ! -s "$archive" ]]; then
  curl -fsSL --retry 3 "https://get.helm.sh/$archive" -o "$archive"
fi
echo "7e82ca63fe80a298cecefad61d0c10bc47963ff3551e94ab6470be6393a6a74b  $archive" | shasum -a 256 -c -
tar -xzf "$archive" darwin-arm64/helm
install -m 755 darwin-arm64/helm helm
./helm version
