#!/usr/bin/env bash
# Install Stability's Stable Audio 3 runtime (now `filmkit setup stable-audio`).
# Usage: scripts/setup_stable_audio.sh [DIR]   (default: ~/stable-audio-3)
set -euo pipefail
exec uv run filmkit setup stable-audio ${1:+--dir "$1"}
