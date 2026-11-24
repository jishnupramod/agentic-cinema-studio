#!/bin/sh
# Install the local Qwen3-TTS voice runtime (now `filmkit setup voice`).
# Usage: scripts/setup_voice.sh [DIR]   (default: ~/qwen3-voice)
set -eu
exec uv run filmkit setup voice ${1:+--dir "$1"}
