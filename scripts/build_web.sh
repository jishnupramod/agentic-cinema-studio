#!/usr/bin/env bash
# Build the studio frontend into src/studio/static (needs Node 20+).
set -euo pipefail
cd "$(dirname "$0")/.."
npm --prefix web ci
npm --prefix web run build
echo "built src/studio/static"
