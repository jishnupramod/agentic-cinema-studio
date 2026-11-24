# Voices and sound for films

How films get their voices, dialogue, ambience and effects. Stories handle voice, music and sound on their own; see [Stories](stories.md).

## Voices

Films and stories speak through a voice runtime on this Mac. New projects
use it by default (`engine: qwen3`). It is Qwen3-TTS (a VoiceDesign model that
makes a voice from a description, and a Base model that clones it) plus
Whisper large-v3 to check each take. Install it once:

```
acs setup voice            # into ~/qwen3-voice
acs setup voice --dir DIR  # or somewhere else
```

It makes a Python 3.12 environment with `mlx-audio==0.5.8`,
`mlx-whisper==0.4.3` and `soundfile==0.14.0`, then downloads the models (about 10 GB). The studio's
Setup page has the same thing as an "Install the voice runtime" button, and
`acs film doctor` / `acs story doctor` show whether it is there.

Everything the runtime uses is commercially licensed:

| Part | Licence |
|---|---|
| Qwen3-TTS 1.7B VoiceDesign and Base | Apache-2.0 |
| Whisper large-v3 (checking only) | MIT |
| mlx-audio, mlx-whisper | MIT |

**Engines.** `audio.engine` in `film.yaml` (or `voice.engine` in `story.yaml`)
is one of:

- `qwen3`: the local runtime above.
- `voicestudio:<id>`: a VoiceStudio engine, for example
  `voicestudio:omnivoice`.
- a bare id such as `omnivoice`: the old spelling, the same as
  `voicestudio:omnivoice`. A project with no engine line loads as `omnivoice`,
  so older projects keep working as they were.

`runtime` (default `~/qwen3-voice`) says where the runtime is. A character's
`voice.yaml` can set its own `engine`, which overrides the project's. Only
VoiceStudio engines use `url`.

With `qwen3`, `effect_preset` is ignored (the takes are raw audio and the
render evens out loudness) and so are ACS's delivery hints (pace and
emphasis from the director); both only apply to VoiceStudio engines. Qwen3
speaks English, Chinese, Japanese, Korean, German, French, Russian,
Portuguese, Spanish and Italian (`en`, `zh`, `ja`, `ko`, `de`, `fr`, `ru`,
`pt`, `es`, `it`). For any other language, use a VoiceStudio engine; asking
Qwen3 for one stops with an error that says so.

**Re-voicing.** To move a project to Qwen3:

```
acs story revoice -p stories/my-story        # --engine qwen3 is the default
acs film voices revoice -p films/my-film
```

It checks every voice first and changes nothing if one can't be moved. A
voice made from a description has its auditions and reference set aside in
`voice.prev-<time>` beside its folder, and the project switches engine; the
next `cast` / `voices audition` makes the voice again and the next `voice` /
`dialogue` run re-speaks the lines. A voice you recorded yourself
(`source: clone`) is kept, and only its lines are re-spoken. In the studio, a
story's Cast tab shows a "Re-voice with Qwen3" button whenever a voice is on a
non-commercial or unchecked engine; it asks before it does anything.

## Dialogue with VoiceStudio

By default ACS speaks with its own voice runtime (see "Voices"). This
section is about the optional route: VoiceStudio, a separate app that renders
and transcribes audio. To use it, install it, start it, set the engine to
`voicestudio:<id>` and make sure it's reachable at the URL in your project's
`film.yaml` (`audio.url`, default `http://127.0.0.1:3900`) before running any
`acs film voices` command or `acs film dialogue`. The rest of this section
applies to every engine unless it says otherwise.

A shot gets dialogue by writing `SPEAKER: line` into its `dialogue` field in
`shots.yaml` (`acs film breakdown` does this for you from a screenplay). The
speaker must be one of the shot's `characters`, matched to a character id or
name; a leading `(whispering)` right after the colon is a delivery hint, not
spoken text. A shot with no `dialogue` is silent, exactly as before.

### Worked example

```
acs film voices draft -p films/my-film
```

One brain call drafts a plain-words voice description (gender, age, pitch,
accent, pace, texture, manner) for every character with a line, from the
bible entry and their lines, and writes it to
`bible/characters/<id>/voice/voice.yaml`. It never touches a `voice.yaml`
that already exists, so it's safe to re-run after adding a new speaking
character. Open the file and edit the description in your own words — it's
a starting point, not the final say.

```
acs film voices audition mira -p films/my-film
```

Renders a handful of fresh candidates of that description saying a test line
(the character's first line by default) into
`bible/characters/mira/voice/auditions/`. The first time you audition a
character, only the first sentence of `description` — the fixed attributes
(gender, age, pitch, accent) — is turned into the voice design by
VoiceStudio's `/design/describe`; the rest of the sentence(s) are pace/
texture/manner notes for you, not for the parser. ACS prints the
result as `mira voice design: ...` before listing the audition files —
check it against what you meant. If an attribute is wrong or missing, edit
`instruct:` in `voice.yaml` directly, using words VoiceStudio recognizes
(for example "female, child, high pitch, indian accent"), and audition
again; any phrase from that first sentence that wasn't matched is listed
too ("not used from your description: ..."), so you can see what
VoiceStudio never saw.

With no character ids, `voices audition` auditions every speaker.
`--pending` auditions only the designed voices that are not ready and have
no auditions yet, and `voices draft --pending` drafts only the speakers with
no `voice.yaml`.

Each candidate is also transcribed and checked automatically, and printed
as `a001.wav (2.36s) pass` or `a002.wav (1.80s) FAIL: <reasons>` — a failing
candidate is usually buzz, not speech, so you don't need to listen to it to
know it's no good. A candidate must also say every word of its line and
nothing more: one that drops or adds a word fails with `words differ from
the text: dropped "really"` (or `added "…"`), even when its word error rate
is low. A word heard one-for-one as another (mostly the transcriber
misspelling a name: "Kalith" for "Kaelith", "IBSM" for "IBM") is left to
the word error rate, and so is a word split or joined that sounds the same
("every day" / "everyday"). Its line becomes the voice's
`ref_text`, the transcript the engine is told the reference says; a
reference that says something else makes the engine add or drop those
words in every line it speaks (an approved audition that dropped "Really."
made every line start "Really, …"). An audition saved as a pass before this
rule is read back the same way. Some attribute combinations make OmniVoice produce buzz
far more often than others: in one measurement, "female, child, indian
accent" spoke cleanly on 4 of 4 seeds, but adding "high pitch" dropped that
to 1 of 4 and "medium pitch" to 0 of 4. If most of a character's candidates
fail, ACS prints a hint to try removing the pitch (and, if that's still
not enough, the accent) from `instruct` in `voice.yaml` and auditioning
again. Listen to the candidates that did pass, then:

```
acs film voices approve mira a002 -p films/my-film
```

copies `a002.wav` to `bible/characters/mira/voice/reference.wav` and records
it as the character's approved reference. `approve` refuses a candidate
that failed its check unless you add `--force` — the message names why it
failed, so you can approve it anyway if you listened and it's actually
fine (the studio's Cast tab offers "Approve anyway"). A candidate that
dropped or added words keeps its line as `ref_text` even when forced, so
approve one of those only if the transcriber misheard it. Repeat draft/audition/approve for every speaking character, then:

```
acs film dialogue -p films/my-film
```

For every shot with a line and no approved take yet, this speaks it, checks
the result against the script, and retakes within a budget
(`audio.takes_per_line`) — the same generate-and-recommend idea as `acs film
direct`, except dialogue is never reviewed by the brain, only checked by
machine (see "What the check does — and doesn't", below). It prints a table
and writes `export/dialogue_report.md`: read the report, listen to the
recommended takes, then approve them —

```
acs film approve s01_sh01 d002 -p films/my-film
# or, for every shot at once:
acs film approve --recommended -p films/my-film
```

`--recommended` approves a shot's passing dialogue pick before its
keyframe/video pick, so approving dialogue first is the default order.
**Approving a shot's dialogue take, before it has any video yet, sets
the shot's `duration` to match the spoken line** (plus a little tail room,
`audio.tail_s`, clamped to `min_shot_s`/`max_shot_s`) — so by the time you
run `acs film keyframes`/`videos` (or `direct`), shot lengths already follow
what's actually said, instead of you guessing a duration up front and the
line running long or short. Approving dialogue after a video already exists
(a failed video attempt doesn't count) leaves the shot's length alone, and
warns if the line now runs past it; so does a line longer than the longest
shot allows.

Carry on exactly as before — `keyframes`/`videos`/`direct`/`approve` — then:

```
acs film export -p films/my-film
```

Approved dialogue gets its own audio lane in the exported timeline, next to
its shot's clip, so it imports into Resolve already in sync.

### Cloning a voice from your own recording

Instead of a designed voice, you can clone a real recording: drop a WAV
file at `bible/characters/<id>/voice/reference.wav` yourself (a few seconds
of clean, single-speaker speech is enough), then run

```
acs film voices transcribe mira -p films/my-film
```

to fill in the clone's `ref_text` from the recording (needed so the engine
knows what the reference audio says). `acs film voices list` shows a
character's voice as ready once that's done — no `audition`/`approve` step
for a clone, since there's no candidate to choose between.

If the character already has a `voice.yaml` (say `voices draft` wrote one
before you decided to use a recording), `voices transcribe` switches it to
your recording (`source: clone`). To go back to designed voices, set
`source: design` in `voice.yaml`. Your recording is never overwritten
behind your back: `voices approve` refuses to replace a `reference.wav`
that isn't a previously approved audition unless you add
`--replace-reference`.

### What the check does — and doesn't

After each take, ACS transcribes it back and compares the words to the
script (word error rate) and the length to what the shot can fit. A take
with words before the line's first word or after its last (a voice that
says "Really, …" before every line) fails with `extra words at the start:
"really"` (or `at the end`) even when its word error rate is under
`max_wer`; a single misheard word inside the line is left to the word error
rate. That catches an engine mumbling, dropping or adding words, or a line
that's too long for its clip — it does **not** catch a delivery that says the right words in the
wrong tone, at the wrong emotional pace, or a performance that just doesn't
feel right. **The check hears words and length, not emotion or quality —
listening to the recommended take yourself is still your job**,
the same way you're still the one who looks at a keyframe or watches a video
clip before approving it.

### Licence flags, and switching engines

`qwen3` is Apache-2.0: fine for a commercial release. OmniVoice
(`voicestudio:omnivoice`, or bare `omnivoice`) ships with VoiceStudio under a
**non-commercial licence** (CC-BY-NC) — fine for drafts, temp tracks and
anything you won't sell. Any other VoiceStudio engine is flagged as unknown:
check its licence before you monetise. The flag shows in `doctor`, in the
story or film report, first in the publish kit's notes and on the studio's Cast
tab. To change engine, set `audio.engine` in `film.yaml` (per character,
`voice.yaml`'s own `engine` field overrides it) or run `acs film voices
revoice` (see "Voices"). ACS doesn't ship, install or license any
VoiceStudio engine itself — that's VoiceStudio's and the engine's own terms.

### Config

```yaml
audio:
  engine: qwen3         # or voicestudio:<id>; see "Voices"
  runtime: ~/qwen3-voice
  url: http://127.0.0.1:3900   # VoiceStudio engines only
  language: auto        # or a language code, e.g. en
  effect_preset: raw
  takes_per_line: 3
  candidates: 4
  max_wer: 0.15
  max_speedup: 1.15
  tail_s: 0.3
  timeout_s: 300
```

| Field | Meaning |
|---|---|
| `engine` | Which engine to speak with: `qwen3` (default), `voicestudio:<id>` or a bare legacy id (see "Voices" and the licence note above); a character's `voice.yaml` can override it. |
| `runtime` | Where the voice runtime is installed (default `~/qwen3-voice`). |
| `url` | Where VoiceStudio is running; used only by VoiceStudio engines. |
| `language` | `auto` lets the engine detect it; a code (`en`, `ta`, …) is passed to both synthesis and transcription. |
| `effect_preset` | Passed through to VoiceStudio's `/generate`; ignored by `qwen3`. |
| `takes_per_line` | Retake budget per line before `dialogue` gives up and asks you. |
| `candidates` | Default number of candidates `voices audition` renders. |
| `max_wer` | Word error rate above which a take fails the check (words added before or after the line fail it at any rate). |
| `max_speedup` | How much a retake is allowed to compress a line's natural length while trying to make it fit; past this, the line needs splitting instead. |
| `tail_s` | Silence added after the spoken length when a dialogue approval sets the shot's duration. |
| `timeout_s` | Timeout for one voice call. |

### Dry runs without a voice engine

`ACS_FAKE_VOICE=1` swaps the voice engine for a scripted stand-in that
produces short placeholder audio instead of contacting it — the same idea as
`ACS_FAKE` for ComfyUI. Combine it with `ACS_FAKE_BRAIN=1` to also
skip `claude` for `voices draft`:

```
ACS_FAKE_VOICE=1 ACS_FAKE_BRAIN=1 acs film voices draft -p films/my-film
ACS_FAKE_VOICE=1 acs film dialogue -p films/my-film
```

## Sound: ambience and effects

Films can add ambience (a bed under a run of shots) and spot effects (a door,
footsteps, paper) to a film. They are made by Stable Audio 3 Small SFX, the
same runtime ACS uses, which is under the Stability AI Community
Licence. Run `acs setup stable-audio` once (or use Setup in the studio) and accept the licence on Hugging Face.

The flow:

```
acs film sound plan -p films/my-film      # draft sound.yaml
# review and edit films/my-film/sound.yaml
acs film sound make -p films/my-film      # make takes, pick the best passing one
acs film preview -p films/my-film         # export/preview.mp4 with all sound
acs film export -p films/my-film          # Resolve timeline with sound lanes
```

`sound.yaml` lives in the film folder:

```yaml
ambience:
  - id: a01
    first: s01_sh01        # first shot (inclusive)
    last: s01_sh03         # last shot (inclusive)
    prompt: quiet countryside morning, distant birds, light breeze in grass
effects:
  - id: e01
    shot: s01_sh02
    video: v001            # the approved clip the timing was read from (optional for hand-written effects)
    at: 1.6                # seconds into the shot
    seconds: 2             # 1–10
    prompt: running footsteps on dirt, then paper rustling
```

`sound plan` drafts the ambience for the whole film, then watches the approved
clip of each shot and times effects from what it sees. Every shot it has
watched is remembered in `sound/watched.yaml`, including shots it gave no
effect. When a shot gets a new approved video, run `sound plan` again: it adds
effects for those shots only and leaves everything already in `sound.yaml`
alone. It rewrites the file from its parsed form, so YAML comments are not
kept. If one scene could not be watched, the others still go through and
rerunning `sound plan` tries that scene again.

An effect is timed against one video take. If the shot's approved video
changes, the effect is reported as mistimed and left out of the preview and
the export, for example `e03: timed against v001, s01_sh02 now uses v003 —
delete it, or set video: v003 to keep it`. Delete it, or set `video:` to the
new take to accept its timing. If the shot list changes so that `sound.yaml`
names a shot that is gone, `sound make` stops and lists the problems; fix or
delete the entries, or delete `sound.yaml` to have it drafted again.

`sound make [CUE ...]` makes `sound.candidates` takes for each cue without a
usable one, checks them for speech, and picks the best passing take. A cue
with no passing take says "needs you":

```
acs film sound approve e01 x002 -p films/my-film          # pick a take
acs film sound approve e01 x002 --force -p films/my-film  # pick one that failed its checks
acs film sound reroll e01 -p films/my-film                # one more take
```

To have one shot watched again, delete its line from `sound/watched.yaml` and
run `acs film sound plan`.

Settings go in a `sound:` block in `film.yaml`; these are the defaults:

```yaml
sound:
  enabled: true
  runtime: ~/stable-audio-3
  model: small-sfx
  candidates: 2
  ambience_lufs: -34
  effect_lufs: -28
  duck_db: 6
  max_words: 2
  gap_s: 3
  silence_db: -50
  timeout_s: 300
```

With `enabled: false`, every `sound` command says sound is off and does
nothing, and `status` and `export` leave sound out.

`acs film preview` renders `export/preview.mp4`: the approved clips in order
with dialogue, ambience and effects. Ambience is ducked under speech by
`duck_db`. It needs no Stable Audio runtime, ComfyUI or voice engine, and works
with sound off or no `sound.yaml` (dialogue only). Cues that are missing,
stale or mistimed are left out and listed.

`acs film export` writes each ambience and effect to `export/sound/<cue>.wav`
at its prepared level, not ducked, and puts them in the Resolve timeline:
dialogue on lane −1, ambience on lane −2, effects on lane −3, all with the
`effects` audio role, so you can duck in Resolve. `acs film status` prints one
sound line under the table, and ends with a `next:` line (see [Running the
pipeline](studio.md#running-the-pipeline) in the Studio guide).

For a dry run with no models:

```
ACS_FAKE_SOUND=1 ACS_FAKE_BRAIN=1 ACS_FAKE_VOICE=1 acs film sound plan -p films/my-film
```

There is no video-to-audio model here. The ones tried voice mouth movements
instead of making sound.
