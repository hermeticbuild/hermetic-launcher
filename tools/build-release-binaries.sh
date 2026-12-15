#!/usr/bin/env bash
# Fetch the pinned host tools only. Release builds need no sysroot or prior release.
set -euo pipefail
cd "$(dirname "$0")/.."
bazel_cmd="${BAZEL:-bazel}"
tools=("@llvm//tools:clang" "@llvm//tools:lld" "@llvm//tools:llvm-dlltool" "@llvm//tools:llvm-strip")
"$bazel_cmd" build --remote_download_toplevel "${tools[@]}"
root="$("$bazel_cmd" info execution_root)"
while read -r path; do
    case "$(basename "$path")" in
        clang) export HL_CLANG="$root/$path" ;;
        lld) export HL_LLD="$root/$path" ;;
        llvm-strip) export HL_STRIP="$root/$path" ;;
        llvm-dlltool) export HL_DLLTOOL="$root/$path" ;;
    esac
done < <("$bazel_cmd" cquery --output=files "set(${tools[*]})")
: "${HL_CLANG:?}" "${HL_LLD:?}" "${HL_DLLTOOL:?}" "${HL_STRIP:?}"
python3 tools/release/build.py "${1:-artifacts}"
