#!/usr/bin/env bash
# Refresh the whole matching set. Never mix parts of two releases.
set -euo pipefail
cd "${BUILD_WORKSPACE_DIRECTORY:-$(dirname "$0")/..}"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
if [[ "${1:-}" == "--tag" ]]; then
    gh release download "$2" -R hermeticbuild/hermetic-launcher --dir "$stage"
else
    bash tools/build-release-binaries.sh "$stage"
fi
python3 tools/release/verify.py "$stage"
cp "$stage"/* launcher/private/prebuilt/bin/
