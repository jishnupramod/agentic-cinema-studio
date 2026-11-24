# Getting started

Everything you need to make your first story: what your Mac needs, how to install, and the first run.

## What you need

- A Mac with Apple Silicon (M1 or later), running macOS.
- 32 GB of memory or more is recommended.
- About 50 GB of free disk space for stories: story models about 34 GB, the
  voice runtime about 10 GB, Stable Audio about 3.3 GB. Films need about 42 GB
  more, downloaded only when a film needs them.
- [Claude Code](https://claude.com/claude-code), installed and logged in. The
  `claude` command is the director.
- [Comfy Desktop](https://www.comfy.org/download), which makes the pictures.
- A free Hugging Face account, for sound. Setup walks you through signing in
  and accepting the Stable Audio licence. Without it, stories still finish
  with narration and music.

## Install

Paste this into Terminal:

```
curl -fsSL https://acs.slickagent.ai/install.sh | sh
```

It installs `uv` if you don't have it, then adds the `acs` command. It may ask
you to open a new Terminal window when it finishes.

## Your first story

1. Open Comfy Desktop and leave it running.
2. In Terminal, run `acs`. The studio opens in your browser.
3. Go to Setup and set ComfyUI's models folder, where the models are
   downloaded. Setup offers the one Comfy Desktop uses when it can find it;
   it's the folder holding checkpoints, diffusion_models and loras (newer
   Comfy Desktop keeps it in ~/ComfyUI-Shared/models).
4. Choose "Get everything for stories". It shows the download size and how
   long it will take before it starts.
5. Choose New story and paste or write your script.
6. Choose "Run until it needs me". The studio works through the story and stops
   when it needs a decision from you.

Your projects are saved in `~/Movies/Agentic Cinema Studio/`, in `stories/`
and `films/`.
