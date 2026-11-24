# Films (experimental)

Films are experimental: animated clips made from keyframes, with dialogue and sound. They need more memory, more downloads and more of your time than stories, and the results vary. Stories are the main path; see [Stories](stories.md).

The commands below take the film's folder with `-p`; run them from your projects folder
(`cd ~/Movies/"Agentic Cinema Studio"`), or do the same from the studio (`acs`).

## Breaking a script into shots

If you'd rather start from a screenplay than write `shots.yaml` by hand,
`acs film breakdown` reads a script and turns it into scenes, a shot list, and
stubs for any character or location the script needs that isn't in the bible
yet. It needs the `claude` CLI (see Prerequisites) to read the script and
propose a draft — but the draft has no authority: every id, duration and
limit is still checked and enforced in code before anything is written,
the same way `direct`'s reviewer never gets to write a take file directly.

### Worked example

```
acs film init films/my-film --title "My Film" --blank
```

`--blank` skips the sample bible and three example shots, since the
breakdown will write its own. Open `films/my-film/script.md` and write (or
paste in) your screenplay — a formatted screenplay, Fountain, prose or plain
scene-by-scene notes are all fine; ACS only needs to recognise or infer
scene breaks and read the action/dialogue.

```
acs film breakdown -p films/my-film
```

This prints a per-scene table (status, shot count, screen time, estimated
render time) and totals, then writes `export/breakdown_report.md` and
`shots.yaml`. Read the report first: it lists every shot with why it exists,
any new bible stubs that need attention, and anything that failed. Then:

```
acs film validate -p films/my-film
```

Fix whatever it flags — mainly, review and edit the drafted `tokens` on any
new bible stub (they come from the script, so they are a starting point, not
the final look), and add at least one reference image under each new
`bible/characters/<id>/refs/` — and once it's clean, carry on exactly as in
Quick start, e.g.:

```
acs film direct keyframes -p films/my-film
```

### Modes

`--mode` picks how the script is drafted:

| Mode | Calls | Best for |
|---|---|---|
| `auto` (default) | whichever of the two below it picks | Not sure — let ACS decide from the script's length |
| `single` | 1 call for the whole script | A short script; `auto` picks this under ~600 words |
| `scenes` | 1 outline call, then 1 call per scene | A longer or multi-scene script — each scene gets its own focused call and can be resumed/redone independently |
| `agent` | 1 confined coding agent run, capped by turns and budget | A script whose structure is worth letting the model work through step by step; slower and costlier than the other two |

`--pace sparse|normal|dense` controls how much coverage each scene gets:
`sparse` keeps only the beats the story can't lose (merging what it can),
`normal` is conventional coverage (an establishing shot where needed, the
beats, a reaction where it matters), and `dense` adds cutaways, inserts and
extra reaction shots. Default comes from `film.yaml`'s `breakdown.pace`
(`normal` unless you change it).

Only `scenes` mode resumes: every outline and scene it drafts is saved under
`brain/breakdown/`, and a later run reuses whatever still matches the current
script and pace instead of paying for it again. A `single` or `agent`
whole-film run is one call for the whole script, so re-running one always
re-asks for the whole thing — but a `--scene sNN` redo is per-scene in every
mode: it works from the saved outline and asks only for that one scene (see
Redoing one scene).

### What's never touched

- **An existing bible entry is never opened for writing.** A breakdown only
  adds a stub for a character or location the script needs that doesn't
  exist yet; anything already in `bible/` — including one you've since
  edited — is left exactly as it is.
- **A shot that already has a take, or has moved past `planned`, is never
  removed or changed.** Redrafting a scene (below) only replaces that
  scene's untouched, `planned` shots — your own hand edits to those shots
  are replaced along with them — while any shot with a take, or past
  `planned`, is kept, and so is the shot a kept one continues straight out
  of. New shots are numbered after the scene's highest existing shot number,
  so a shot id is never reused for a different shot.

### Redoing one scene

A whole-script run only works once — it refuses, before spending a single
call, if `shots.yaml` already has shots. To change one scene afterwards (a
redraft, or after editing the script), redo just that scene:

```
acs film breakdown -p films/my-film --scene s02
```

The named scene is always re-asked: its saved draft is never reused, so
`--scene s02` twice in a row costs two calls and can give you two different
drafts. The scene before it is not re-asked — its saved draft only supplies
the continuity of what came just before.

`--force` re-asks a scene even though its saved draft (under
`brain/breakdown/`) still matches the current script and pace — useful,
without `--scene`, after changing the bible or `film.yaml`'s `breakdown:`
config. It never overrides the "shots already exist" refusal above, and
never lifts the never-touched rule: a `--force`d redraft still leaves any
shot with a take, or past `planned`, alone.

A redo keeps the scene ids already in `shots.yaml` meaning what they mean.
While the script is unchanged the saved outline is used as-is (`--force`
never re-asks it). Once you've edited the script, the outline is re-asked
and compared: if the script still breaks into the same scenes, and the one
you're redoing is still in the same place under the same heading, the redo
goes ahead. If it doesn't — you added an opening scene, say, so every id
after it would shift — the run refuses, prints both scene lists and writes
nothing. Either put the script back and start a fresh project for the new
structure, or, having read the two lists, re-run with `--accept-outline` to
draft against the new outline anyway; the report records what changed.

### Dialogue and the Resolve clip note

A shot's dialogue (written as `SPEAKER: line`) is saved to `shots.yaml`'s
`dialogue` field, never into a generation prompt — it only shows up later as
a text note on that clip in the exported FCPXML, so an editor can see the
line in Resolve without it ever influencing what the keyframe/video models
generate. To have the line actually spoken, see [Voices](voices-and-sound.md#voices) and [Dialogue with
VoiceStudio](voices-and-sound.md#dialogue-with-voicestudio), below.

### Quota

Cost is billed per call, same as `review`/`direct`: `scenes` mode is one
outline call plus one call per scene; `single` is one call for the whole
script. Those calls answer with a structured reply and get the read-only
file tool and your project folder, with no session persistence and none of
your own MCP servers, skills, slash commands or hooks loaded — they read,
they never write. `agent` mode is instead a single confined coding agent
run, capped by `breakdown.agent_max_turns` and `breakdown.agent_budget_usd`
in `film.yaml` (default 40 turns, $2) — it runs with only
`Read`/`Write`/`Edit`/`Glob`/`Grep`, the same lean session, and is confined
entirely to `<project>/brain/breakdown/staging` (never your project root or
anywhere else on disk); its draft is read back out of the staging folder and
checked like any other. `acs film breakdown` prints the same `brain: N call(s), T
turn(s), Xs, Y in / Z out tokens, $C` usage line as `review`/`direct` (or
`brain: fake` under `ACS_FAKE_BRAIN=1`), and the report records it too.

### Config

```yaml
breakdown:
  mode: auto            # auto | scenes | single | agent
  pace: normal          # sparse | normal | dense
  min_shot_s: 2
  max_shot_s: 4
  agent_max_turns: 40
  agent_budget_usd: 2.0
  render_minutes: {keyframe: 1.2, video: {2: 6.5, 3: 12, 4: 23}}
```

`--mode`/`--pace` on the command line override `mode`/`pace` here for one
run. `min_shot_s`/`max_shot_s` clamp every drafted shot's duration in code,
regardless of what the model proposes. `render_minutes` feeds the same
render-time estimate printed by the table and totals, and written into the
report — shots, screen time, and estimated render time for one keyframe and
one video take per shot (retakes are extra). Model, `effort` and the call
timeout come from the existing `brain:` block, not from `breakdown:`.

## Reference sheets

Characters and places should look the same from shot to shot, and the
reviewer compares each keyframe against their reference images. A reference
sheet is one such image, drawn for you: `acs film sheets` draws a few
candidates for each character and location, the brain recommends one, and you
approve it.

```
acs film sheets draw -p films/my-film                  # draw candidates, get a recommendation
# look at export/sheets.png and export/sheets_report.md
acs film sheets approve --recommended -p films/my-film # or: sheets approve ID TAKE
acs film sheets status -p films/my-film
```

- **What gets drawn.** From the `tokens` in the bible (the same words every
  keyframe prompt uses), never the name or the `description`, so a sheet shows
  what the keyframes ask for. For a character, a turnaround on a plain
  light-grey background (front and three-quarter views plus a head-and-shoulders
  close-up). For a location, a wide establishing view with no people. Images
  are drawn at the keyframe size, with the first image in `bible/style/` as a
  style reference (used only when the keyframe template takes references;
  every built-in image template does). With no ids, `draw` covers every
  character and location used by a shot that has no reference image yet; name
  ids to draw others. Running it again resumes: a subject whose recommendation
  is still waiting for approval is skipped and listed, and is redrawn only if
  you name its id. If no shot uses a character or location yet, it says so
  (run `acs film breakdown` first, or name ids).
  When a character and a location share an id, write `character:ID` or
  `location:ID`.
- **The brain recommends, never approves.** It looks at the candidates and
  picks one per subject. If none fits, it may redraw once from a literal
  description of what it wants (appearance only: no layout or style). That
  description is printed as a suggestion and written to the report; paste it
  into the `tokens` of `character.yaml` or `location.yaml` if you agree. The
  bible is never edited.
- **Approving** copies the candidate to `refs/00_sheet.png`, which sorts ahead
  of your own `01_…` files. Your own files are kept. `approve --recommended`
  with no ids leaves alone a subject you approved by hand after its
  recommendation, and goes on past one that cannot be approved. The command lists shots
  whose keyframes were drawn before the sheet, since those may not match it.
- **Without a sheet.** A location with no reference image is a warning;
  a character with none still blocks keyframes.
- **Config** in `film.yaml`:

  ```yaml
  sheets:
    candidates: 4     # 1-8 per character or location
  ```

  Each candidate takes about 72 s on this Mac, plus one brain call per subject
  (two when it redraws).
- **Dry run:** `ACS_FAKE=1 ACS_FAKE_BRAIN=1 acs film sheets draw -p films/my-film`.

## Project folder layout

```
my-film/
  film.yaml            # title, fps, width, height, keyframe/video template names,
                       # default backend, comfy_url
  script.md            # screenplay; read only by `acs film breakdown` (see above), not the
                       # generation pipeline
  bible/
    style/             # style.yaml (preamble, negative prompt) + reference images
    characters/<id>/   # character.yaml (name, description, prompt tokens) + refs/*.png
                       # + sheets/ (candidates, pick.json, approved.json)
    locations/<id>/    # location.yaml + refs/*.png (optional)
                       # + sheets/ (candidates, pick.json, approved.json)
  shots.yaml           # ordered list of shots, each tagged with its scene
  takes/<shot_id>/
    keyframe/k001.png  k001.json ...
    video/v001.mp4     v001.json  v001_last.png ...
  export/              # timeline.fcpxml, contact_sheet.png, sheets.png, sheets_report.md
  workflows/           # optional per-project template overrides
  shots.yaml.lock      # lock file used while shots.yaml is updated; safe to ignore or delete when idle
```

## Shot fields and status lifecycle

Each entry in `shots.yaml` is one shot:

| Field | Meaning |
|---|---|
| `id` | Unique id; also used as the take-folder and clip name. |
| `scene` | Scene id, used to place markers on the exported timeline. |
| `duration` | Planned length in seconds. |
| `characters` | List of character ids under `bible/characters`. |
| `location` | Optional location id under `bible/locations`. |
| `action` | What happens in the shot. |
| `camera` | Framing / camera movement, in words. |
| `start_from` | `keyframe` (default, generate a still) or `previous_shot` (chain from the previous shot's approved last frame). |
| `end_frame` | Optional. `hold` (the clip ends on the same approved keyframe it starts from) or a keyframe take id of this shot (e.g. `k002`, the clip ends on that keyframe). Uses `film.yaml`'s `end_frame_template` instead of `video_template`. Omit for a normal one-sided (start image only) clip. |
| `backend` | Routing hook; only `local` exists today. |
| `status` | See below — set by the tool, not by you. |
| `approved` | `{keyframe: <take id or null>, video: <take id or null>}` |

A shot's `status` moves only forward through:

```
planned → keyframe_ready → keyframe_approved → video_ready → approved
```

The one exception: approving a *different* keyframe take resets the shot back
to `keyframe_approved` and clears `approved.video`, since the video was made
from the old keyframe.

Editing a shot (or the style, a character or a location it uses) does not
change its status or approvals. The approved takes are marked stale instead
(see [Editing in the studio](studio.md#editing-in-the-studio)); `acs film status` shows the stale count in the
stage's detail, and `preview` and `export` warn about each stale approval and
still use it.

## Reference images and `shots.yaml`

- **Reference image priority follows file-name order.** Within each refs
  folder, images are used in file-name order — number them (`01_front.png`,
  `02_side.png`, …) if you care which one the model sees first. When a shot
  has more candidate reference images available than the template accepts,
  ACS prioritizes each listed character's first image, then the location
  reference, then the style reference, before adding any further images,
  up to the template's declared maximum.
- **`00_sheet.png` comes first.** `acs film sheets approve` saves the approved
  sheet as `refs/00_sheet.png`, so it sorts ahead of your own `01_…` files.
- **`shots.yaml` is rewritten by the tool** every time you run a command that
  changes shot state (PyYAML, `sort_keys=False`). Any comments you add to
  `shots.yaml` by hand will be lost the next time ACS writes it — keep
  notes somewhere else.

## `film.yaml` fps must match your video template

`film.yaml`'s `fps` has to match the native frame rate of whichever
`video_template` you selected, or clips will play at the wrong speed:

- `wan22_ti2v_5b` — native fps **24**
- `wan22_i2v_14b_lightning` — native fps **16**

## Adding a workflow template

You don't need to touch ACS's code to add a new ComfyUI workflow:

1. Build and test the workflow in ComfyUI's own graph editor, then export it
   as **API-format JSON** (not the normal "Save" format).
2. Write a small manifest next to it (see
   `src/filmkit/workflows/qwen_edit_2509_lightning.manifest.yaml` for a real
   example) naming: `kind` (`image` or `video`), the `workflow` JSON file,
   `slots` (which node id / input receives each of prompt, negative, seed,
   width, height, frames, fps, start_image, filename_prefix), `ref_nodes`
   (the `LoadImage` node ids used for reference images, in priority order),
   `frames` (`multiple`, `offset`, `max`, for video templates), and
   `requires` (the custom node types and model files the workflow needs, so
   ACS can pre-flight-check them before queueing a job).
3. Drop both the `.json` and the `.manifest.yaml` file into
   `<film>/workflows/` inside your project (per-project templates override
   the built-in ones of the same name), then reference the template's name
   (without extension) as `keyframe_template` or `video_template` in
   `film.yaml`.

## Letting ACS review and retake

`acs film direct keyframes` and `acs film direct videos` do what `acs film
keyframes`/`acs film videos` do (generate a take), then hand the result to a
reviewer ("the brain") that judges continuity and quality, asks for revised
wording when a take fails, and generates a retake — looping within budgets
until a take passes or the budgets run out. **`direct` never approves
anything**, the same as `keyframes`/`videos`: it only recommends a take for
you (or `approve --recommended`, below) to approve.

Budgets and reviewer settings live in `film.yaml`'s `brain:` block:

| Field | Meaning |
|---|---|
| `model` | Reviewer model, passed to `claude -p --model <model>`. Default `sonnet`. |
| `effort` | Optional. How hard the reviewer thinks per call: `low`, `medium`, `high`, `xhigh` or `max`. Omitted (the default), ACS passes no `--effort` at all and the `claude` CLI's own default applies. |
| `keyframe_takes` / `video_takes` | Takes allowed per shot per kind before `direct` gives up and asks you. |
| `max_retry_minutes` | Run-wide cap on time spent generating video *retakes* (the first take of each shot doesn't count against it). |
| `min_duration_s` | Floor a revision's shortened duration is raised to if it would go lower; a revision can only shorten a shot's duration, never lengthen it. |
| `frames_per_clip` / `image_px` | How many frames of a video the reviewer is shown, and the pixel size images/frames are downsized to before sending. |
| `call_timeout_s` | Timeout for one reviewer call. |

Run it the same way as `keyframes`/`videos`:

```
acs film direct keyframes -p films/my-film
acs film direct videos -p films/my-film
```

Named without shot ids, `direct` picks up every shot that still needs its
kind — `planned` *and* `keyframe_ready` for `direct keyframes`,
`keyframe_approved` *and* `video_ready` for `direct videos`. So a run cut
short (Ctrl-C, a usage limit, a closed laptop) is resumed by running the same
command again: takes already on disk are not regenerated, an ok take left
without a review is reviewed first, and shots the run never reached are
picked up where it stopped.

Or review takes you already have (from `acs film keyframes`/`videos`, or an
earlier `direct` run) without generating anything new:

```
acs film review -p films/my-film                        # latest unreviewed take per shot/kind
acs film review s01_sh01 --kind keyframe --all-takes     # every ok take of one shot/kind
acs film review s01_sh01 --force                         # re-review even an already-reviewed take
```

`review` skips anything that already has a review, so re-running it is cheap.
`--force` overrides that and re-reviews the takes it selects — use it after
changing the reviewer model or `effort`, or when you think a verdict was
wrong. It costs a call per take and overwrites the existing review file.

### The review report

Every `review`/`direct` run (re)writes `export/review_report.md`: one section
per shot listing what was tried, the reviewer's verdict and problems, and the
recommended take with a ready-to-run `acs film approve` command when it
passed. A run also adds a **This run** table naming every shot it touched and
why it stopped where it did (`retry time cap reached`, `nothing new to try`,
a brain error). `acs film export`'s contact sheet marks each shot's thumbnail
PASS, FAIL or `?` (unreviewed) from the same recommendation; a shot whose
keyframe you have approved keeps its `✓`, and only carries a verdict mark
when the approved take is also the recommended one.

Approving a different keyframe retires the video takes made from the old one:
they no longer show the shot as it now is, so they stop being reviewed,
recommended or offered for approval, and `direct videos` animates the new
keyframe instead. The old clips stay on disk — nothing is ever deleted.

### `approve --recommended`

```
acs film approve --recommended -p films/my-film
```

Moves every shot (or only the ones you name — `approve --recommended
s01_sh01 s01_sh02` takes any number of shot ids) one step forward: a video,
when the keyframe is approved, no video is yet, and a passing video take
exists; otherwise a passing keyframe, when no keyframe is approved yet.

**It never re-decides something you already approved.** A newer passing take
does not supersede your choice, so re-running it on a finished shot changes
nothing — if you want the newer take, approve it by hand. Shots with nothing
new to approve are listed with their flag instead of being touched, as is a
shot whose take can't be approved (its media has gone missing, say) — the
rest of the shots still go through. An unknown shot id is refused before
anything at all is approved.

`acs film approve <shot> <take>` still approves one take by hand; naming a
take (e.g. `k001`) together with `--recommended` is a usage error.

### Quota

The reviewer is billed per call: one review call per take, plus one revise
call for each failed take that gets a retake (a chained shot, or a take
budget running out, skips the revise call — there's nothing left to try).
`review`/`direct` print a `brain: N call(s), T turn(s), Xs, Y in / Z out
tokens, $C` line (or `brain: fake` under `ACS_FAKE_BRAIN`), and the same
totals are written into the review report's run summary. Turns are the
reviewer's own steps inside one call — mostly its image reads — so a call
whose turn count creeps up is one that is doing more work per take than it
needs to.

Each review call is deliberately lean: ACS runs the `claude` CLI with
only the `Read` tool, no session persistence, and **none of your own MCP
servers, skills, slash commands, hooks or browser loaded**. The reviewer is a
one-shot JSON judge that only needs to look at images, and everything else
would be re-sent as input tokens on every single call. Your normal
interactive `claude` sessions are unaffected; a project-level MCP server or
skill you rely on simply isn't there during a review, by design.

### What the reviewer can't see

The reviewer judges `frames_per_clip` sampled frames from a video, not every
frame — motion between the frames it's shown, and anything in the clip's
audio, is invisible to it. Treat a pass as "the sampled frames look right,"
not a full watch-through; spot-check clips yourself before committing to them
in Resolve.

### Approving a restructured take

A revision may shorten a shot's duration, or set `end_frame: hold` to fight
pose drift (see [Holding a pose](troubleshooting.md#holding-a-pose--animating-between-two-keyframes)). Approving a take made from such a
revision updates the shot's `duration`/`end_frame` in `shots.yaml` to match.
**Re-approving an older take afterwards does not restore the shot's earlier
duration or clear a set `end_frame`** — edit `shots.yaml` by hand if you want
those original values back.

### Dry runs without a real brain

`ACS_FAKE_BRAIN=1` swaps the reviewer (or, for `acs film breakdown`, the
script drafter) for a scripted stand-in that always passes, instead of
calling the `claude` CLI — independent of `ACS_FAKE` (below), which
swaps the generation backend. Combine both to try `direct`/`review` without
either ComfyUI or Claude Code running:

```
ACS_FAKE=1 ACS_FAKE_BRAIN=1 acs film direct keyframes -p films/my-film
```

## Dry runs without ComfyUI

Set `ACS_FAKE=1` to run any command against a fake backend that produces
instant placeholder images/clips instead of contacting ComfyUI — useful for
trying out the CLI, a new project layout, or the export/Resolve step without
waiting on real generation:

```
ACS_FAKE=1 acs film keyframes -p films/my-film
```

## Interruption and resuming

`acs film keyframes` and `acs film videos` run one job at a time and write
`shots.yaml` and each take's sidecar atomically after every job. If you
Ctrl-C mid-run, at most the one job in flight is lost — everything already
finished stays done. Re-running the same command picks up only the
unfinished shots.

- Ctrl-C also cancels the in-flight ComfyUI job (a best-effort
  `POST /interrupt` to the server) before the command exits, so re-running
  afterwards queues a fresh job instead of piling up behind the one that was
  still running on the server.
- **`--takes N` only adds retakes to shots that are still eligible** (e.g.
  `planned` for `acs film keyframes`, `keyframe_approved` for
  `acs film videos`) — a shot that already advanced past that status from a
  previous run won't get more takes just by re-running the bare command with
  a larger `--takes`. Name the shot explicitly to add more takes to it, e.g.
  `acs film keyframes s01_sh01 --takes 3`.
- It is safe to run `acs film approve` from a second terminal while a batch
  (`acs film keyframes`/`acs film videos`) is running in another. Every state
  change is a locked read-modify-write of a single shot in `shots.yaml`, so
  the two processes cannot clobber each other's updates — this is also what
  the future web UI will rely on to run alongside a batch.

## How long film clips take

Measured with `acs film bench` on an Apple M5 Max with 36 GB of memory (ComfyUI on Metal). These are the numbers
that picked the defaults in `film.yaml`:

| config | kind | template | size | frames | time | peak memory |
|---|---|---|---|---|---|---|
| kf-qwen-720p | image | `qwen_edit_2509_lightning` | 1248x720 | – | 72 s | 32.2 GB |
| vid-14b-lightning-480p | video | `wan22_i2v_14b_lightning` | 832x480 | 65 | 22.0 min | 33.4 GB |
| vid-14b-lightning-360p | video | `wan22_i2v_14b_lightning` | 640x368 | 65 | 8.5 min | 33.3 GB |
| vid-5b-480p | video | `wan22_ti2v_5b` | 832x480 | 97 | 14.7 min | 31.5 GB |
| vid-5b-704p | video | `wan22_ti2v_5b` | 1280x704 | 97 | 57.6 min | 33.1 GB |

Chosen defaults: keyframes with `qwen_edit_2509_lightning` (~72 s at
1248x720); video with `wan22_i2v_14b_lightning` at 832x480, 16 fps. In a
6-shot test film on that Mac, a 4-second shot (65 frames)
took about 23–24 minutes, a 3-second shot (49 frames) about 11–13 minutes,
and a 2-second shot (33 frames) about 7 minutes; dropping to 640x368
brought a 4-second shot down to about 8.5 minutes. Memory peaks around
33 GB of the 36 GB, so don't run other heavy applications while
generating.

**`wan22_ti2v_5b` produces corrupted frames on Apple Silicon (MPS)** — the first
frame is fine but later frames degrade into color noise. Don't use this
template until that's fixed; `wan22_i2v_14b_lightning` is the working
default.
