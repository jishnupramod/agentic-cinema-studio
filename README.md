# Agentic Cinema Studio

Agentic Cinema Studio turns a script into a narrated video on your own Mac. It
makes stories first: still pictures, a voice, music and sound, put together
into a video you can watch or edit further. Animated films are also possible,
but they are experimental. Your own Claude Code is the director: it reads your
script, plans the shots, checks each picture and asks for retakes. You review
and approve in a studio that opens in your browser.

[![AI in film making: a one-minute story made with Agentic Cinema Studio](docs/images/thumbnail.jpg)](https://youtu.be/gPmgTh4SNJE)

*A one-minute story made with Agentic Cinema Studio. The pictures, narration, music, sound and captions were all
made on a Mac.*

<p>
  <a href="docs/studio.md"><img src="docs/images/studio-storyboard.jpg" width="32%" alt="The studio's storyboard: every beat's picture and line, approved"></a>
  <a href="docs/studio.md"><img src="docs/images/studio-render.jpg" width="32%" alt="The Render tab: preview and final video, each with Show in Finder"></a>
  <a href="docs/studio.md"><img src="docs/images/studio-publish.jpg" width="32%" alt="The Publish tab: the YouTube title, description, tags and thumbnails"></a>
</p>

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

## Guides

- [Getting started](docs/getting-started.md): what you need, install, your first story.
- [Stories](docs/stories.md): scripts, voices, music, sound, publishing to YouTube, Resolve export.
- [Studio](docs/studio.md): the app that opens in your browser, for reviewing, approving and running everything.
- [Films (experimental)](docs/films.md): animated films from a screenplay, shot by shot.
- [Voices and sound for films](docs/voices-and-sound.md): dialogue, ambience and effects.
- [Troubleshooting and tips](docs/troubleshooting.md): `acs doctor` and what to try when something's off.
- [Command reference](docs/reference.md): every `acs` command.

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setting up a checkout and running the tests,
and [SECURITY.md](SECURITY.md) for reporting security problems privately.

## Licence

Agentic Cinema Studio is licensed under [Apache-2.0](LICENSE). The models and apps it downloads or drives have their
own licences, and some are non-commercial; see [THIRD_PARTY.md](THIRD_PARTY.md) before you monetise a video.
