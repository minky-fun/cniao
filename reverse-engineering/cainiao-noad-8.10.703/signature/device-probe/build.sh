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
  -framework UIKit \
  -o "$output_path" \
  "$probe_dir/CNTrace.m"

# Reject the ARC helpers that previously retained raw native plugin arguments and crashed the app.
undefined_symbols="$(xcrun nm -u "$output_path")"
if [[ "$undefined_symbols" == *"_objc_retain"* || "$undefined_symbols" == *"_objc_storeStrong"* ]]; then
  echo "Unexpected ARC retain helper in CNTrace" >&2
  exit 1
fi

file "$output_path"
xcrun vtool -show-build "$output_path"
