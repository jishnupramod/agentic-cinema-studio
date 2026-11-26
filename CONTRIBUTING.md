# Contributing

Pull requests are welcome. Small, focused ones are easiest to review: one fix or one feature each, with tests.
For anything bigger, open an issue first so we can agree on the shape before you build it.

## Setting up

You need a Mac with Apple Silicon, [uv](https://docs.astral.sh/uv/), Node 20 or later, and ffmpeg
(`brew install ffmpeg`).

```
uv sync                      # Python packages
npm --prefix web ci          # Studio web UI packages
scripts/build_web.sh         # builds the Studio into src/studio/static
uv run acs                   # runs your checkout
```

To work on the Studio with live reload, run `uv run acs --no-open`, then `npm --prefix web run dev`, and open
`http://localhost:5173/api/health?key=<the key acs printed>` once (it's proxied, so it sets the cookie). Then use the
app at `http://localhost:5173/`. See `web/README.md`.

The landing page at acs.slickagent.ai lives in `site/`, with its own tests (`npm --prefix site test`); see
`site/README.md`.

## Running tests

```
uv run pytest                              # unit and pipeline tests; no GPU, ComfyUI or models needed
npm --prefix web test                      # Studio web UI tests
uv run pytest -m comfy tests/integration   # opt-in: needs a running ComfyUI
```

The other opt-in groups (`claude`, `voicestudio`, `stableaudio`, `qwen3voice`, `release`) are listed in
`pyproject.toml`; each needs the real app or runtime it names.

## House rules

- **Tests use fakes.** The default suite never calls ComfyUI, Claude, Hugging Face or a voice runtime; the fake
  backends stand in for them.
- **Tests never touch your real home folder.** `tests/conftest.py` points `HOME` at a temporary folder for every test.
  Keep it that way: no test may read or write `~/`, your real settings, runtimes or caches.
- **Plain English in the UI.** Buttons say what they do; errors say what happened and what to do next.
- **Films are experimental.** Stories are the main path; describe films that way.
- **Mac only, for now.** CI also runs the suite on Linux to catch mistakes early, but the app targets macOS on Apple
  Silicon. Tests that only make sense on macOS skip elsewhere with a reason.

## Pull requests

Describe what changed, why, and how you tested it (the template asks). Keep commits readable; they're squashed or
merged as they are.
