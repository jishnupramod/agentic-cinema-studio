# Stories

A story turns a topic or a script into a narrated video made of still
images: a narrator (and, if you like, a few characters) speaks over a
sequence of pictures that drift with a slow Ken Burns move, with title and
chapter cards, key-term cards, date/place overlays and captions. It covers
explainers, history stories and vertical shorts — the pictures are stills,
not animated clips.

You can do everything here from the studio (`acs`). The commands below do the
same from Terminal; `-p` takes the story's folder, so run them from your
projects folder (`cd ~/Movies/"Agentic Cinema Studio"`).

The title card shows the story's first picture behind the title in large
condensed capitals with the subtitle on an accent pill. Chapter cards show
each chapter's first picture, its number and name. Term cards show a "KEY
TERM" pill, the term and its definition. The text animates in over about a
second, then holds still. Over a picture, title and chapter text use the
lighter of `ink` and `paper`, so light themes stay readable. Overlays and
captions are unchanged.

## What you need

- **ComfyUI 0.6.0 or newer** running, with the Qwen-Image-Edit 2511 files
  (`acs setup models`, or Setup in the studio, fetches them: the 2511 model, its
  Lightning LoRA and the RealESRGAN x2 upscaler). Pictures are drawn at
  1024×576 and doubled to 2048×1152 by the upscaler. If the upscaler will
  not load, set `images.template: qwen_edit_2511_lightning` in `story.yaml`.
- **The voice runtime** installed (see [Voices](voices-and-sound.md#voices)); VoiceStudio only if you choose a VoiceStudio engine.
- **The `claude` CLI installed and logged in.** ACS uses it as its
  drafting and checking brain: it researches and writes topic-mode scripts,
  breaks a script into pictures, drafts voice descriptions and looks at each
  drawn image. Not needed with `ACS_FAKE_BRAIN=1`.
- ffmpeg and ffprobe on your machine.

## The flow

Two ways in. From a topic, ACS researches and writes the script (and a
`sources.md` listing where the facts came from); from your own script you
skip `write`.

```
acs story new stories/transistor --topic "the invention of the transistor" --minutes 5
acs story write -p stories/transistor     # topic mode only: script.md + sources.md
acs story board -p stories/transistor     # script -> storyboard.yaml + cast list
acs story cast -p stories/transistor      # reference sheets + voice auditions
acs story approve sheet bardeen s002 -p stories/transistor
acs story approve voice narrator a001 -p stories/transistor
acs story make -p stories/transistor      # speak, draw, render
```

From a script you already have:

```
acs story new stories/fall --script my-script.md --aspect 9:16 --title "The Fall"
acs story board -p stories/fall
acs story cast -p stories/fall
# approve, then:
acs story make -p stories/fall
```

`write` will not overwrite an existing `script.md` unless you pass
`--force`, which first keeps the old one as `script.prev.md`. `board` takes
`--pace sparse|normal|dense` (how often the picture changes). Re-running
`board` keeps the storyboard it replaces as `storyboard.prev.yaml`.

**Changing the script after the takes exist.**

- After you edit `script.md`, run `acs story board` again (or Storyboard in the studio). It re-storyboards and
  keeps what the edit didn't touch: unchanged chapters are reused as they are, changed chapters are redrafted
  with their previous beats as a guide, and pictures and voice lines carry over wherever their content is the
  same. A wording fix keeps the beat's picture and re-voices only that line. It prints what it kept, e.g.
  "reused 5 of 7 chapters; kept 38 of 42 pictures and 51 of 55 lines; 4 pictures and 6 lines to make".
  Music cues follow their chapters and sound cues their beats; new chapters and beats get planned by
  `acs story music` / `acs story sound`. The old takes stay in `beats.prev-<time>/` (and `storyboard.prev.yaml`,
  `sound.prev.yaml`, `music.prev.yaml`). `acs story board --fresh` redraws everything.
- A re-storyboard that was interrupted (the Mac slept, the process was killed) is finished by the next
  `acs story board`; until then `acs story status` says "an interrupted re-storyboard — run acs story board to
  finish it" (the studio: "… run Storyboard to finish it").

`make --preview` renders a half-size, 15 fps version quickly (missing images
become placeholders) so you can check timing before committing to the full
render. `render` on its own reassembles the video from what is already
picked.

## The script

Write the script as plain Markdown. Everything is narration unless the markup
says otherwise:

| Markup | Meaning |
|---|---|
| `# Title` (next line `_subtitle_`, optional) | title card (first line only) |
| `## Chapter name` | chapter card |
| `[1452]`, `[1452 — Rumeli Hisarı]` | date/place overlay on the next picture |
| `> **Term**` then `> body text` (a blockquote) | key-term / fact card |
| `NAME: spoken text` (NAME in capitals at the start of a paragraph) | a character speaks; NAME must match a cast id or name |
| any other paragraph | narration, spoken by the narrator |

The date/place overlay is drawn as a band at the top-left of the picture (its
top edge at 8 % of the height for 16:9, 12 % for 9:16), fading in and out at
the start of the beat, so it never meets the burned captions at the bottom.

## `story.yaml`

`new` writes this file; edit it any time.

| Field | Meaning |
|---|---|
| `aspect` | `16:9` (long-form, 1920×1080) or `9:16` (short, 1080×1920). |
| `minutes` | Target length; a topic-mode script is written to about 150 words a minute. |
| `pace` | `sparse`, `normal` or `dense`: how often the picture changes. |
| `style` | One sentence of visual style added to every picture prompt. |
| `pronounce` | Word to respelling map, used only for speech: `{SQL: sequel, Palaiologos: pah-lay-oh-loh-gos}`. Write respellings in lowercase — the voice engine reads capitals as letters ("OL" becomes "O. L."). Captions keep the original spelling. |
| `captions` | `srt`, `burn` or `both`. Default: `srt` for 16:9, `both` for 9:16. |
| `images.check` | `true` (default): the brain looks at each drawn image. |
| `images.template` | The ComfyUI template; default `qwen_edit_2511_lightning_2x`. |
| `images.takes_per_beat` | How many drawings a picture gets before it asks for you (default 3). |
| `voice.engine` | The voice engine (default `qwen3`; or `voicestudio:<id>`); `voice.runtime` and the other `voice.*` fields are as in the dialogue section. |
| `timing` | Card lengths, pauses and crossfade. |
| `cards` | Card colours (`ink`, `paper`, `accent`) and fonts (`font_serif`, `font_sans`, `font_display`, default Oswald). |

`font_display` defaults to Oswald (SIL OFL 1.1, bundled in `src/storykit/fonts/`).

## What you approve, and what is automatic

You approve **the cast, once**: `acs story cast` draws candidate reference
sheets for each character and place and auditions voices for the narrator and
each speaker. You choose one of each with `approve sheet <id> <take>` and
`approve voice <id> <audition>`. The sheets and voices are drawn from each
entry's `description` in `cast/<id>/cast.yaml` (the storyboard fills it in);
`cast` warns about any character or place whose description is still empty.

Everything after that runs by itself. Each spoken line is transcribed and
checked and retaken until it passes (the same check films use: the word error
rate, extra words before or after the line, and the speaking rate); each picture is drawn with the approved
sheets as references, looked at by the brain, and redrawn with a corrected
prompt if it has a blocking problem. When a line or a picture runs out of
takes, the best one is kept and marked "needs you".

When you dislike one, redo just that one:

```
acs story reroll b012 --image -p stories/transistor
acs story reroll b012 --line 2 -p stories/transistor
acs story pick b012 i002 -p stories/transistor              # any existing image take
acs story pick b012 t003 --line 2 -p stories/transistor     # or a line take
acs story render -p stories/transistor
```

Takes are never overwritten or deleted, so picking an older one always works.

## Unattended mode

`acs story auto DIR [--preview]` carries a story from wherever it is to a
finished video with no approvals: it writes the script (topic mode, when
`script.md` is missing), makes the storyboard, then makes the choices you
would make at `approve`. For each reference sheet the brain looks at the
candidates and picks the best; if every candidate misreads the description
(a metaphor drawn literally, say) it rewrites the description in
`cast/<id>/cast.yaml` more literally, draws a new batch and picks again
(this is the one place ACS overwrites your text; the old and new text are
logged). For each voice it takes the audition that passed its check (which
means it dropped and added no words), then one that could not be checked,
with the lowest word error and a speaking rate nearest 2.6 words a second.
When none passed it auditions one more round, and if still none passed it
approves nothing: the voice is marked "needs you" and the run stops before
speaking the lines, naming each voice and why, and pointing to
`export/decisions.md`. Listen to the auditions and approve one ("Approve
anyway" in the studio's Cast tab, or `acs story approve voice <id>
<audition> --force`), then run `auto` again. When `script.md` changed since
the storyboard (or a re-storyboard was interrupted), `auto` re-storyboards it
first, keeping what the edit didn't touch as `acs story board` does, and plans
music and sound for the new chapters and beats. It then
speaks the lines, makes the music, draws the pictures and renders. While
`music.enabled` is on (the default), it drafts `music.yaml` if it is missing,
makes candidates for each chapter and picks the best one (passed its check,
then the steadiest loudness); a chapter with your own `music/cNN/own.*` file
uses that. When the picture checker says a camera move crops the subject, the
beat's move is changed to a safe one.

Every choice goes into `export/decisions.md`, one section per run, with the
reason; anything it could not settle is marked "needs you" there and listed
when the command ends. Steps already done are skipped, so running `auto`
again on a finished story draws nothing new and just renders again.

Limits: it cannot hear voices or music, so it trusts the transcription
check; a picture whose problem comes from its reference sheet (a pose the
sheet forces, for example) is flagged, not fixed; and a line or picture that
runs out of takes keeps its best take and is flagged like in the manual flow.
A music cue whose candidates all failed their check keeps the best one and is
flagged too, on this run and on every later one until you pick another. Use
`reroll` and `pick` (and `approve music`) to fix the flagged ones. `auto`
checks that ComfyUI and the voice engine are reachable before it starts and, while
music is on, that ComfyUI has the ACE-Step files (`acs setup models`
fetches them; or set `music: {enabled: false}` in `story.yaml`). To
only re-render a finished story without them, use `acs story render`.

## Outputs and progress

`export/` holds `story.mp4` (or `preview.mp4`), `captions.srt` (all
narration, including lines spoken over cards; burned captions stay off the
cards), `contact_sheet.png` (every picture at a glance) and `report.md` (what
was picked, takes made per beat, image and voice time, anything needing you,
timing). `render` warns first when it is about to use stale picks.

```
acs story status -p stories/transistor
```

shows how many lines and images are picked and, while music is on, how many
music cues (`music: 1/2 picked`), what needs you or is stale (because the
script, cast, `music.yaml` or a chapter's length changed), a warning when
`music.yaml` cannot be read, and the next command to run.

## Music

Optional background music, one cue per chapter, made by ACE-Step 1.5 in
ComfyUI and mixed under the voice.

- **Prerequisites.** `acs setup models` fetches the four
  ACE-Step files (the turbo diffusion model, two Qwen text encoders and the
  VAE); ComfyUI must be running. The **voice runtime** (or VoiceStudio,
  if that is your engine) transcribes each candidate to check for vocals.
- **The plan.** `acs story music -p DIR` drafts `music.yaml` (one brain call:
  tags, bpm and key per chapter cue `c01`, `c02`, ...) if it is missing, then
  makes candidates for every cue and lists them to listen to. `music.yaml` is
  yours: edit the tags, bpm or key and run `music` again; ACS keeps your
  cues. `music` only adds cues for chapters without one (new chapters after a
  re-storyboard), and a re-storyboard renumbers and relabels cues to follow
  their chapters (the old file stays as `music.prev.yaml`; a removed chapter's
  cue folder and pick go to `music/.prev-<time>/`). If you edit `music.yaml`
  while `music` is planning new cues, it stops with "music.yaml changed while
  planning — run it again".
- **Choosing.** `acs story approve music c01 m002 -p DIR` picks a candidate
  (`--force` for one that failed its check). `acs story reroll c01 --music`
  makes another. Picks are kept in `music/picks.yaml`; takes are never
  overwritten.
- **Your own music.** Put a file at `music/c01/own.<ext>` (any audio format
  ffmpeg reads). It is used as that cue, with no generation and no check; it is
  trimmed, levelled, and looped with a crossfade if it is shorter than the
  chapter plus the second it plays into each neighbouring chapter. Replace the
  file and the next render uses the new one, even if it has an older date.
- **What the check means.** Each candidate is generated longer than the
  chapter needs and trimmed of silence. It is checked for *vocals* (the
  transcription finds more than `max_vocal_words`, default 3), *gaps* (silence
  of `gap_s` or more in the middle) and *fit* (long enough for the chapter
  plus the second it plays into each neighbour, where the chapters crossfade).
  Failing candidates are marked; the best passing one is suggested.
- **The mix.** Each bed is levelled to `bed_lufs` (default -24 LUFS), the music
  is ducked by `duck_db` (default 12 dB) under every spoken line with short
  ramps, and cues crossfade at chapter boundaries (fade in at the start, out
  at the end). `render` mixes it in automatically once cues are picked.
  Changing `bed_lufs` applies to music already made: the next render levels
  each bed again (a generated take's new bed sits beside it, e.g.
  `m001.bed-20.0.wav`; the take itself is never changed; your own file is
  prepared again).
- **Settings** (`music:` in `story.yaml`): `enabled` (set `false` to render
  with the voice only, exactly as before), `candidates`, `bed_lufs`,
  `duck_db`, `min_gen_s` (the shortest cue generated, default 30 s),
  `margin_s`, `max_gen_s`, `gap_s`, `silence_db`, `max_vocal_words`.
- **`make` and `auto`.** `make` leaves music to you (run `music` and approve,
  then `render`); `auto` makes and picks the music itself and records it in
  `decisions.md`.
- **Licence.** ACE-Step 1.5 is MIT-licensed per its model card (commercial
  use allowed; the authors state the training data is licensed, royalty-free
  or synthetic). The weights repository carries no LICENSE file, so keep a
  copy of the model card with your project notes.

## Sound

Optional ambience and spot effects, made by Stable Audio 3 Small SFX and mixed
quietly under the narration and music: a bed for where the story is (wind on
the Moon, a control room's murmur) and a few effects that land on a beat (a
launch, a door, applause).

- **Setup, once.** `acs setup stable-audio` (or Setup in the studio) clones Stability's runtime
  to `~/stable-audio-3` (pinned commit) and installs it. Accept the model
  licence at https://huggingface.co/stabilityai/stable-audio-3-small-sfx while
  signed in to the Hugging Face account this Mac uses. The first take
  downloads the weights (about 3.3 GB). The voice runtime (or VoiceStudio, if
  that is your engine) transcribes each candidate to check for speech.
- **The flow.** `acs story sound -p DIR` drafts `sound.yaml` (one brain call)
  if it is missing and stops. Edit it if you like, run `acs story sound` again
  to make candidates for every cue, listen to the files it lists, then
  `acs story approve sound CUE TAKE -p DIR` (`--force` for a take that failed
  its check). `acs story reroll CUE --sound` makes one more candidate. Picks are
  kept in `sound/picks.yaml`; takes are never overwritten. `auto` does all of
  it unattended and records each choice in `decisions.md`; `make` leaves sound
  to you.
- **`sound.yaml`.** Ambience cues cover a run of beats; effects sit on an image
  beat:

  ```yaml
  ambience:
    - id: a01
      first: b002        # first beat, inclusive
      last: b009         # last beat, inclusive
      prompt: wind over fine lunar dust, faint low radio static
  effects:
    - id: e01
      beat: b005
      at: 0.0            # seconds into the beat
      seconds: 6         # 1-10
      prompt: huge rocket engine ignition and liftoff roar
  ```

  Ids are `a01`... and `e01`...; ambience ranges may touch but not overlap.
  The brain's draft is capped at one effect per four picture beats (the
  earliest are kept); a plan you edit is not capped. ACS keeps your cues
  and reports problems in `sound.yaml` rather than fixing them. `sound` (and
  `auto`) only adds cues for beats a re-storyboard added, and a re-storyboard
  points cues at their beats' new ids (the old file stays as
  `sound.prev.yaml`; a cue that cannot follow its beats moves its takes to
  `sound/.dropped-<time>/`). If you edit `sound.yaml` while `sound` is
  planning new cues, it stops with "sound.yaml changed while planning — run it
  again".
- **What the check means.** Takes are trimmed of leading and trailing silence
  and levelled. A take fails if it is shorter than 0.2 s, if the transcriber
  hears more than `max_words` (default 2) words, or, for ambience, if there is
  a silent gap of `gap_s` (default 3 s) or more in the part that plays. It
  cannot judge how a sound sounds: that is your ears. If the transcriber is
  unavailable the take is marked unchecked, not failed.
- **The mix.** Ambience is levelled to `ambience_lufs` (default -34) and
  effects to `effect_lufs` (default -28), against music at -24. An effect gets
  one plain gain (no compression, so a hit keeps its attack); because a clip
  under 0.4 s cannot be measured, its loudness is read with silence padded to
  0.5 s, so a very short effect plays 1-2 dB hotter than its figure. An ambience
  bed shorter than its span is looped with a 2 s crossfade; beds fade in and
  out over 1.5 s and touching cues crossfade. Both tracks duck by `duck_db`
  (default 6 dB) under every spoken line. A cue with no pick, or a stale one,
  is left out and `render` says so; an effect that would run past the end of
  the story is faded and cut there.
- **If it stops.** A missing runtime or an unaccepted licence stops `acs story
  sound` and `auto` at once with the reason (the licence URL is in the
  message); to render without sound set `sound: {enabled: false}`. An ambience
  take shorter than 4 s fails ("too short to loop"). If `sound.yaml` names a
  beat that is no longer in the storyboard, delete `sound.yaml` to have it
  drafted again.
- **Settings** (`sound:` in `story.yaml`; defaults shown): `enabled: true`,
  `runtime: ~/stable-audio-3`, `model: small-sfx`, `candidates: 2`,
  `ambience_lufs: -34`, `effect_lufs: -28`, `duck_db: 6`, `max_words: 2`,
  `gap_s: 3`, `silence_db: -50`, `timeout_s: 300`. Set `enabled: false` to
  render exactly as before.
- **Resolve.** `acs story export` puts ambience on audio lane -3 and effects on
  lane -4 (role "effects"), each as the levelled sound at its timeline length
  and not ducked, so you can duck it in Resolve.
- **Why not ComfyUI.** ComfyUI 0.38 loads the Stable Audio 3 weights but its
  decoder turns every take into broadband noise on Apple Silicon (open issue
  Comfy-Org/ComfyUI#16087), so ACS runs Stability's official runtime
  (github.com/Stability-AI/stable-audio-3, MIT) instead.
- **Licence.** Stable Audio 3 Small SFX is under the Stability AI Community
  License: free for commercial use while your annual revenue is under US$1
  million; above that you need an enterprise licence from Stability AI.
- **Dry runs.** `ACS_FAKE_SOUND=1` (or `ACS_FAKE=1`) uses a fake
  backend that makes instant placeholder sounds; `ACS_FAKE_BRAIN=1` drafts
  a fixed plan.

## Publishing to YouTube

```
acs story publish -p stories/transistor
```

makes everything you need to upload by hand (there is no YouTube login or
upload). The first run asks the brain once for `publish.yaml` in the story
folder: a title (with two alternates), a description, tags, up to three
hashtags, a credits line and three thumbnails (a picture, a short hook and
the side the hook sits on). Edit it freely; later runs never ask the brain
again and keep your edits. `acs story publish --redraft` asks again and keeps
the old file as `publish.prev.yaml`. When the script has changed since the
draft, the status line and `kit.md` say so.

`export/publish/` is rebuilt as a whole each time and holds:

- `title.txt`, `tags.txt` (joined with ", ") and `description.txt`: your
  description, then `Chapters` (`0:00 Intro`, then one line per chapter, times
  taken from the rendered video), then `Sources` (one `Title — URL` per link
  in `sources.md`, topic stories only), your credits line and the hashtags.
- `thumbnail-1.jpg` to `thumbnail-3.jpg` (1280x720) and `cover-1.jpg` to
  `cover-3.jpg` (1080x1920, for Shorts): the picture at near full brightness,
  a dark fade on the text side and the hook in huge upper-case type, the last
  line in the accent colour. Three versions because YouTube's "Test & compare"
  takes up to three. A story with fewer than three pictures gets that many.
- `kit.md`: the title, alternates, description, tags, notes (chapters left out
  and why, thumbnails that need you, a changed script) and the upload
  checklist (upload `export/story.mp4` and `export/captions.srt`, paste the
  text, upload a thumbnail, then answer YouTube's altered-content, "made for
  kids" and category questions).

YouTube only turns timestamps into chapters when the first is 0:00, there are
at least three, and each chapter is at least 10 seconds long. When the first
chapter starts within 10 seconds of the title card, there is no `Intro` line:
that chapter starts at 0:00 instead. If the story still doesn't meet the
rules, the Chapters section is left out and `kit.md` says why.

Limits, checked when the kit is built (and when you save in the studio): title
1 to 100 characters; no `<` or `>` anywhere (title, alternates, tags,
hashtags, and the whole description: chapter and source titles too, while a
bracket in the credits line is named as the credits); description up to 5000
characters; tags up to 500 characters together, counted as YouTube does, with
the quotes it adds around a tag that has a space; up to 3 hashtags, without
spaces. A breach names the field and nothing is written. Hooks are 2 to 5
words and up to 28 characters; a hook that does not fit the picture is an
error naming the thumbnail. Pictures are saved as JPEG under 2 MB. A thumbnail
whose beat is gone, has no chosen picture or whose picture can't be read is
an error naming it; every failing thumbnail is listed at once and nothing is
written.

After drawing, the brain looks at all six images and flags any that are soft,
cut off, have the hook over a face or have low contrast. With ComfyUI up, a
flagged image is re-framed once with the story's image model (and a small
picture is first enlarged with RealESRGAN x2 when it would be stretched more
than 1.5 times); if it still looks weak it is marked "needs you" with the
reason. Rebuilding without edits makes no brain call, and only images that
changed are checked again. A re-frame remembers the picture it was made from:
when you pick another picture for the beat, the re-frame is dropped (`kit.md`
notes it) and the thumbnail is drawn from the new picture. When a Redo's new
re-frame looks worse than the original, the original is kept and `kit.md`
says so.

```
acs story publish --redo 2 -p stories/transistor            # re-frame thumbnail 2 on the GPU
acs story publish --redo 2 --cover -p stories/transistor    # the same for cover 2
acs story publish --accept 2 -p stories/transistor          # keep thumbnail 2 as it is
acs story publish --accept 2 --cover -p stories/transistor
```

ComfyUI is optional here. Without it the kit is still built (pictures are
enlarged without upscaling) and weak images are flagged with the check's
reason followed by "ComfyUI isn't running — start it and press Redo with GPU".
If the upscaler fails for another reason, the pictures are enlarged without it
and `kit.md` notes the error. `acs story doctor` lists publish under the claude
checks.

The kit counts as out of date when `publish.yaml`, `sources.md`, `story.yaml`,
the storyboard or any pick is newer than `export/publish/kit.md`; `acs story
status` then offers `acs story publish`. An edit saved while a build runs is
kept (the build adds only its thumbnail states to it), and the kit then reads
as out of date. When a re-storyboard removes a thumbnail's beat (or leaves it
without a picture), the Publish stage needs you and names the thumbnail, e.g.
"thumbnail 2: beat b031 no longer exists — pick another picture".

In the studio, the Publish stage and the Publish tab do the same: edit the
title (with the alternates as "use this" chips), description, tags, credits
and each thumbnail (picture, hook, side), with live counters against the
limits and a Copy button for the title, description and tags. A thumbnail
whose beat is gone shows "needs you" in the list and the reason in its
editor. Saving an edit
does not rebuild; press Rebuild kit. Redo with GPU and Accept work per
thumbnail and cover, and Redraft with the brain asks first. Changing a
thumbnail's picture clears its earlier re-frames. `acs story auto` (and Auto in
the studio) makes the kit after the pictures and before rendering; if making
the kit fails, Auto flags "publish kit" and still renders.

## Resolve export

```
acs story export -p stories/transistor
```

writes `export/resolve/` for DaVinci Resolve:

- `clips/`: one silent video clip per beat, with the camera move, cards and
  overlays baked in and handles for the dissolves.
- `music/`: each chapter's bed (e.g. `music/c01.wav`) at bed level, not ducked.
- `captions.srt`: all narration, timed to this export's timeline (import it
  in Resolve as subtitles).
- `timeline.fcpxml`: the clips on the video track, the spoken lines on a
  dialogue lane (linked from the story's own voice takes, not copied), the
  music on a music lane and chapter markers.

Cues with no music are left off the music lane with a warning.

In Resolve: File, Import, Timeline..., choose `export/resolve/timeline.fcpxml`.
The video clips, dialogue and music arrive on separate tracks, so you can
retime a beat, swap a picture or change the music level. Keep the whole story
folder where it is: the timeline links to `export/resolve/` and to the voice
takes inside the story folder (`beats/.../lines/...`). If you move it, relink
the media in Resolve. Dissolves between beats may import as plain cuts; add
them again in Resolve if you want them.

## Voice licences

New stories speak with `qwen3` (Apache-2.0), which is fine for a video you
will monetise. A story on OmniVoice (CC-BY-NC) or another unchecked
VoiceStudio engine gets a licence line in the story's report (`export/report.md`) and at the top of
the publish kit's notes, and a banner on the studio's Cast tab. To move it
to Qwen3, run `acs story revoice -p DIR` or press "Re-voice with Qwen3". See
[Voices](voices-and-sound.md#voices) and [Licence flags, and switching engines](voices-and-sound.md#licence-flags-and-switching-engines).

## Trying it offline

The same switches as films work here, so the whole chain runs without
ComfyUI, a voice engine or `claude`:

```
export ACS_FAKE=1 ACS_FAKE_VOICE=1 ACS_FAKE_BRAIN=1
acs story new /tmp/demo --topic "a fortress" --minutes 0.3 --aspect 9:16
acs story write -p /tmp/demo && acs story board -p /tmp/demo
acs story cast --count 1 -p /tmp/demo
acs story approve sheet old_tom s001 -p /tmp/demo
acs story approve voice old_tom a001 -p /tmp/demo
acs story approve voice narrator a001 -p /tmp/demo
acs story make -p /tmp/demo
```

`ACS_FAKE_BRAIN_FAIL=<beat id>` (for example `b003`) makes the fake image
checker fail that beat's first drawing once, to watch the retry.
