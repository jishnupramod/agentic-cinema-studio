#!/usr/bin/env bash
# usage: scripts/fetch_models.sh                       -> check what is missing (filmkit doctor)
#        scripts/fetch_models.sh download [--dir DIR]  -> download what is missing (filmkit setup models)
# The download list lives in the template manifests (src/filmkit/workflows/*.manifest.yaml).
set -euo pipefail
if [ "${1:-}" = "download" ]; then
  shift
  exec uv run filmkit setup models "$@"
fi
exec uv run filmkit doctor
