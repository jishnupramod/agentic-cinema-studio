#!/bin/sh
# Agentic Cinema Studio installer. Safe to run again: it upgrades in place.
#   curl -fsSL https://acs.slickagent.ai/install.sh | sh
# It installs the wheel of the latest GitHub release; ACS_WHEEL may point at a local wheel path or a URL instead.
set -eu

RELEASE_API="https://api.github.com/repos/jishnupramod/agentic-cinema-studio/releases/latest"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "Agentic Cinema Studio needs a Mac with Apple Silicon."
  exit 1
fi

mem="$(sysctl -n hw.memsize 2>/dev/null || echo 0)"
if [ "$mem" -lt 34359738368 ]; then
  echo "This Mac has $((mem / 1073741824)) GB of memory. Stories need 32 GB to run well; films won't fit."
fi

if [ -z "${ACS_WHEEL:-}" ]; then
  # the release's wheel asset; one field per line, so compact and pretty-printed JSON both work (no jq needed)
  ACS_WHEEL="$(curl -fsSL "$RELEASE_API" 2>/dev/null | tr ',' '\n' |
    sed -n 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"\([^"]*-py3-none-any\.whl\)".*/\1/p' | head -n 1)"
  if [ -z "$ACS_WHEEL" ]; then
    echo "Couldn't find an Agentic Cinema Studio release to install. Check the internet connection and run this installer again."
    exit 1
  fi
fi

ORIGINAL_PATH="$PATH"
PATH="$HOME/.local/bin:$PATH"
export PATH
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv..."
  uv_installer="$(mktemp "${TMPDIR:-/tmp}/acs-uv.XXXXXX")"
  if curl -LsSf https://astral.sh/uv/install.sh -o "$uv_installer"; then
    sh "$uv_installer" || true
  fi
  rm -f "$uv_installer"
  if ! command -v uv >/dev/null 2>&1; then
    echo "Couldn't install uv. See https://docs.astral.sh/uv/ and run this installer again."
    exit 1
  fi
fi

echo "Installing Agentic Cinema Studio..."
uv tool install --force "$ACS_WHEEL"
uv tool update-shell || true

if ! command -v claude >/dev/null 2>&1; then
  echo "Install Claude Code and log in: https://claude.com/claude-code"
fi

# Stable Audio and the ComfyUI-GGUF nodes are installed with git; on a Mac without Apple's command-line tools,
# /usr/bin/git is only a stub that asks for them
git_path="$(command -v git 2>/dev/null || true)"
if [ -z "$git_path" ] || { [ "$git_path" = /usr/bin/git ] && ! xcode-select -p >/dev/null 2>&1; }; then
  echo "Install Apple's command-line tools: xcode-select --install"
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1 && [ -w "$(brew --prefix 2>/dev/null || echo /nonexistent)" ]; then
    brew install ffmpeg
  else
    echo "Install ffmpeg: brew install ffmpeg (or see https://ffmpeg.org/download.html)"
  fi
fi

acs setup projects-folder --if-unset "$HOME/Movies/Agentic Cinema Studio"

if ! (PATH="$ORIGINAL_PATH"; command -v acs) >/dev/null 2>&1; then
  echo "Open a new Terminal window before running acs."
fi

echo "Next:"
echo "  1. Install and open Comfy Desktop: https://www.comfy.org/download"
echo "  2. Run: acs"
echo "  3. On the studio's Setup page, set ComfyUI's models folder, then choose Get everything for stories."
