#!/usr/bin/env bash
# Build the release wheel with the studio web UI inside (needs Node 20+ and uv). Attach dist/*.whl to the GitHub
# release as it is: the installer finds it by its versioned name.
set -euo pipefail
cd "$(dirname "$0")/.."
npm --prefix web ci
npm --prefix web run build
rm -rf dist
uv build --wheel
wheel="$(ls dist/agentic_cinema_studio-*-py3-none-any.whl | head -n 1)"
if ! unzip -l "$wheel" | grep -q "studio/static/index.html"; then
  echo "error: $wheel has no studio/static/index.html" >&2
  exit 1
fi
echo "built $wheel"
