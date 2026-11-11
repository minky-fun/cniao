#!/usr/bin/env bash
set -euo pipefail

probe_dir="$(cd "$(dirname "$0")" && pwd)"
output_path="${1:-$probe_dir/CNTrace.dylib}"
sdk_path="$(xcrun --sdk iphoneos --show-sdk-path)"
clang_path="$(xcrun --sdk iphoneos --find clang)"

"$clang_path" \
  -arch arm64 \
  -isysroot "$sdk_path" \
  -miphoneos-version-min=13.0 \
  -fno-objc-arc \
  -Wall -Wextra -Werror \
  -dynamiclib \
  -Wl,-install_name,@rpath/CNTrace.dylib \
  -framework Foundation \
  -o "$output_path" \
  "$probe_dir/CNTrace.m"

file "$output_path"
xcrun vtool -show-build "$output_path"
