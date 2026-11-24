# Agentic Cinema Studio

Agentic Cinema Studio turns a script into a narrated video on your own Mac. It
makes stories first: still pictures, a voice, music and sound, put together
into a video you can watch or edit further. Animated films are also possible,
but they are experimental. Your own Claude Code is the director: it reads your
script, plans the shots, checks each picture and asks for retakes. You review
and approve in a studio that opens in your browser.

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

## Commands

| Command | What it does |
| --- | --- |
| `acs` | Opens the studio in your browser. |
| `acs story ...` | Makes narrated story videos from the command line. |
| `acs film ...` | Makes animated films from the command line. |
| `acs setup ...` | Installs models, the voice runtime, Stable Audio and ffmpeg. |
| `acs doctor` | Checks that everything is installed. |

Add `--help` to any of them to see its options. The older `filmkit`,
`storykit` and `studio` commands still work.

Everything below is the full reference.

## Studio (web UI)

`studio` is a local web app for reviewing and picking: every keyframe, video,
dialogue take, reference sheet, voice audition, sound cue and preview of a
film or story can be watched or heard in place, approved with a click or a
key, and rerolled as a background job whose progress you can see. It lists
the projects in `<root>/films/*` (folders with `film.yaml`) and
`<root>/stories/*` (folders with `story.yaml`).

Build the frontend once (Node 20+ is needed only for this step):

```
scripts/build_web.sh        # npm ci + build, writes src/studio/static/
uv run studio               # --root DIR (default: current dir), --port N (default 8787), --no-open
```

`studio` prints a URL like `http://127.0.0.1:8787/?key=<hex>` and opens it
unless you pass `--no-open`. If the port is taken it uses the next free one,
and if the frontend isn't built it tells you to run `scripts/build_web.sh`.
It listens on 127.0.0.1 only.

**The key.** Every run makes a fresh random key. Opening the URL with `?key=`
sets an HttpOnly cookie and the page removes the key from the address bar;
every `/api` and `/media` request must carry it, otherwise it is refused
(401), and requests with an unexpected `Host` header are refused (403). That
keeps other web pages and other users of this machine from reading your
projects or starting jobs. Restarting `studio` makes a new key, so open the
newly printed URL.

**Layout.** Projects are cards on the home page. A project page has a list on
the left, the inspector for the selected item in the middle, and the jobs
column on the right. Film tabs: `run`, `shots`, `cast`, `sound`, `preview`. Story
tabs: `run`, `beats`, `cast`, `music`, `sound`, `render`. The URL holds your
selection, so reload and back/forward work.

**Keyboard.**

| Key | Does |
|---|---|
| ↑ / ↓ | previous / next item in the list |
| ← / → | previous / next take in the focused section |
| Space | play / pause the focused take |
| A | approve (films) or pick (stories) the focused take |
| R | reroll the focused section |
| E | edit the selected item |
| ⌘/Ctrl+Enter | save the edit form |
| Enter | run the selected stage (Run tab) |
| Esc | close an overlay, or cancel the edit form |
| ? | show this help |

**Instant actions and jobs.** Approving or picking a take is instant: it
calls the same code as the CLI and refreshes the view. If a take failed its
check you get the refusal message, and "Approve anyway" where the CLI would
allow `--force`. Rerolls, reviews, sheet drawing, auditions, drafting a
voice, previews and renders run the `filmkit` / `storykit` CLI as background
jobs, one at a time, in order. Queued jobs can be removed and the running one
cancelled. Each job's output is written to `<root>/.studio/jobs/<id>.log`
and the history (last 200 jobs) to `<root>/.studio/jobs/index.json`. A job
still running when `studio` stops is marked failed ("studio restarted"). When
files change on disk outside the page's own actions, a bar offers to
refresh. Only one studio can run per root (a second one exits with a message); each
port has its own cookie, so studios on different ports don't clash.

### Running the pipeline

The `run` tab is the first tab of every project. It lists the stages in
order (film: breakdown, sheets, voices, dialogue, keyframes, videos, sound,
preview, export; story: write, board, cast, voice, music, sound, images,
render, export). Each row shows its state (done, ready, needs you, blocked,
off, running, or failed when its last job failed and the stage is not done)
and a short detail line. Select a stage with ↑ / ↓ to see
what it does and its last job. Press Enter, or click Run, to start the whole
stage as one background job. Some stages have choices; breakdown, for
example, takes a mode (`auto`, `scenes`, `single`) and a pace (`normal`,
`sparse`, `dense`), and a story's Storyboard takes `keep` (the default:
re-storyboard a changed script, keeping what the edit didn't touch) or
`fresh` (redraw everything, like `storykit board --fresh`). After an
interrupted re-storyboard the Storyboard row says "an interrupted
re-storyboard — run Storyboard to finish it". A stage that waits on your
review also has Approve all recommended, which approves what the reviewer
recommends and nothing else.

The Next banner sits above every tab. It shows the project's next step; for
a film it is the same one `filmkit status` prints (`storykit status` does not
print one):

- **Next: ...** with Run (this one step) and Run until it needs me.
- **Needs you: ...** with Approve all recommended (where the stage has one)
  and a link to the tab where you review.
- **Blocked: ...** with a link to the run tab.
- **All done**, with a link to preview or render. Files are in `export/`.
- While a chain runs, **Chain running** and Stop.

Stories also have an Auto button, which runs `storykit auto`: it decides the
picks itself and lists what still needs you. The home page cards show each
project's next step and open the run tab.

**Run until it needs me** starts a chain: it runs the next step, and when
that job succeeds it looks at the project again and runs the one after. It
stops when:

- the next step needs you (the banner then says what),
- everything is done,
- a job fails (the banner shows why, with "see log"),
- a job is cancelled (the chain stops, and the banner says so),
- you press Stop (a running job finishes first; a job still queued is
  cancelled), or
- it gets stuck. The banner shows the reason, with "see log". This happens
  when the next step has no command the studio can run, when the same
  command comes back after it ran and its stage's detail did not change
  ("<command> ran and <stage> still has work (<why>); check its log, or run
  it again", so it does not loop), when the same command would run a fourth
  time in a row ("<command> ran 3 times in a row and <stage> still has
  work ..."), or when the next command is an approval (those are always
  yours). A command that comes back with new detail is progress: the first
  `storykit sound` only drafts `sound.yaml` (Sound goes from "no sound.yaml
  yet" to "0 of 4 cues have sound"), so the chain runs it again to make the
  sounds.

The chain never approves anything; approving stays your click. There is one
chain per project. While it runs, starting a stage, an approve or Auto is
refused ("stop the chain first"), and a chain does not start while a stage
job of the project is queued or running. The chain's voices steps run
`filmkit voices draft --pending` and `filmkit voices audition --pending`, so
only the speakers still without a voice, or without auditions, are drafted
or auditioned. If `studio` stops or restarts, the chain
stops with "studio restarted" and its queued job is cancelled; chains never
resume. A stage whose service is down (ComfyUI, the voice engine, `claude`) fails
with that tool's own message in its log.

`filmkit status` now ends with one line: `next: <command>`, `needs you:
<why>`, `blocked: <why>` or `all done`. `storykit status` is unchanged.

**Not yet.** The editors cannot add, remove, split or reorder beats, shots
or lines. A story's script can be edited (Inputs, under New projects) and
Storyboard then re-storyboards it, keeping what the edit didn't touch.

### New projects

The home page has **New film** and **New story** buttons.

- The film form takes a title and the screenplay. Paste it, or use **Load
  file…**. The new film starts at Breakdown.
- The story form takes a topic or a script, plus aspect, minutes, style, and
  Music and Sound on or off.
- With a script, **Script format** under the box lists the rules. **Create**
  checks the script the way the storyboard reads it: format errors, sentences
  over the pace limit, and notes that would be read aloud (bullet lists,
  "Frames"/"Narrator" labels, timecodes). It lists the problems by line;
  **Create anyway** skips the check.
- Scripts exported from other tools often escape Markdown (`&#91;1945\]` for
  `[1945]`, `&amp;` for `&`). storykit undoes that escaping when it reads a
  script, so such files work as they are.
- A story's inputs stay editable: the **Inputs**
  entry at the top of the Run tab opens them (title, topic or script, aspect,
  minutes, style, Music and Sound). Use it when Write or Storyboard fails, or
  to swap a topic for your own script. Saving checks an edited script like
  Create does, at the story's pace (**Save anyway** skips it). Files a change
  replaces are kept as `brief.prev.md` / `script.prev.md` (then `.prev.2.md`,
  …); a new topic sets the written script aside so Write runs again. Saving is refused while a job runs on the story.
  Before the storyboard everything is editable; once there are beats, the title, script, minutes, style
  and Music/Sound stay editable while the aspect and the topic/script switch and topic are locked. Saving a changed script asks you to run Storyboard, which keeps everything the edit
  didn't touch.
- The terminal commands still work: `filmkit init` and `storykit new`
  (`storykit new … --no-music --no-sound` turns music and sound off).

### Setup

The **Setup** link in the header opens a page that checks what the studio
needs. The Setup link gets a dot when something is missing. Each row says what
it checked and what to do:

- the tools: `ffmpeg` and `ffprobe`, and the `claude` command;
- ComfyUI, and the model files each workflow needs;
- the voice runtime (or VoiceStudio), for dialogue and narration;
- the Stable Audio runtime, for ambience and effects.

Some rows have a one-click fix: **Install Stable Audio**, **Download** (the
button names the files and the size) and **Install with Homebrew**. Each one asks before it does anything. They
run as jobs in the jobs column, apart from your film and story jobs, so a
download never holds up a run.

The models folder is a setting. Set it on the Setup page. It is saved in
`~/.config/filmkit/settings.yaml` (or `$FILMKIT_CONFIG_DIR/settings.yaml`).
Downloads go there, and the checks look there. `filmkit setup models` without
`--dir` needs this folder set first (on the Setup page, or pass `--dir`).

The Run tab also warns when a stage you are about to run needs something that
is missing. The warning never blocks a run.

The same checks and fixes are available in the terminal:

```
uv run filmkit doctor [-p films/my-film]      # check the machine, or one film
uv run storykit doctor [-p stories/my-story]  # the same for a story
uv run filmkit setup stable-audio [--dir DIR]
uv run filmkit setup models [--template T]... [--dir DIR] [-p PROJECT]
uv run filmkit setup ffmpeg                   # installs with Homebrew
```

**Frontend development.** Run `uv run studio --no-open`, then
`npm --prefix web run dev`, and open `http://localhost:5173/api/health?key=<the
key printed by studio>` once (the request is proxied, so it sets the cookie), then use
the app at `http://localhost:5173/`; `/api` and `/media` are proxied. See `web/README.md`.
Tests: `npm --prefix web test -- --run`.

### Editing in the studio

Fields can be fixed where you see them. Select an item and press Edit (key
`e`), change the fields, and save with ⌘/Ctrl+Enter (Esc cancels). Only the
fields you changed are sent.

What can be edited where:

- **Film, shots:** action, camera, duration, dialogue, characters, location.
- **Film, cast:** a character's description and tokens, a location's tokens.
  The first row, **Style**, holds the style preamble, negative and reminder.
- **Film, sound:** a cue's prompt and its span (`first`/`last` for ambience;
  `shot`, `at`, `seconds` for an effect).
- **Story, beats:** an image beat's picture, cast, move, overlay, hold (only
  for a beat without lines) and its lines' speaker and text; a card beat's
  title, subtitle, heading and body and its lines.
- **Story, cast:** a name and description. The first row, **Style & words**,
  holds the style, the negative and the pronunciations table.
- **Story, music and sound:** a music cue's tags, bpm and key; a sound cue's
  prompt and span.

Not editable: adding, removing, splitting or reordering beats, shots or lines;
`script.md`, `brief.md`, `sources.md`; sizes, templates, timing, voice, music
and sound settings; `voice.yaml`; character and location names.

**Edits keep your approvals and mark them stale.** Nothing approved is
unapproved. After a save, the inspector says what the edit made stale ("s01_sh02:
keyframe is now stale (action or camera changed)"), lists with a stale chip
show where, and the take you approved shows "stale — <reason>". Undoing an edit
makes the take fresh again. The old approval stays in use (preview and export
still play it, with one warning line per stale approval) until you approve a
replacement.

**Run redoes only stale items.** `filmkit status` and the run tab count them
("· 1 stale" in a stage's detail). A stage with stale shots is not done: Run
makes new takes for those shots only and then waits for you to approve them.
A new keyframe makes the shot's video stale too, because the video was made
from the old keyframe. A shot chained from the previous shot's video waits
for that video: while the previous shot has no approved video, Keyframes shows
"· 1 waiting for the previous shot's video" and Run animates the previous shot
first, then chains this one again. `filmkit direct keyframes` / `videos` and
`filmkit dialogue` pick up stale shots by default. Stories already worked this way:
a changed line, picture, cue or pronunciation is redone and the rest is kept.

Re-approving a reference sheet makes that subject's keyframes stale, so a Run
redraws them. A shot whose dialogue line was removed plays no dialogue, even
if a dialogue take is still approved.

**Conflicts.** Each save carries the values you started from. If the file
changed on disk since (a job, another edit, your text editor), nothing is
written and a bar shows the disk value beside yours: **Keep mine** saves
yours over it, **Use disk** resets the form. A value that does not validate
is shown under its field, and a file that does not parse stops the save with
"fix <file> first". Edits go in at once, even while jobs and chains run; a job
that started before an edit makes takes that show as stale, and the save says
when a job is working on the edited item.

**Unsaved changes.** The form is never replaced by a refresh while it has
unsaved changes. Switching to another item within a tab, and closing the page,
ask "Discard your changes?". Switching tabs does not.

**Takes made before this version.** A film take records what it was made from
(its action, camera, style, tokens, reference images and duration). Takes made
before this version do not, so they are checked by comparing their saved
prompt with the prompt the shot would give now. That misses three things on an
old take: an action edit when the take had a director prompt override, a
changed reference image, and a changed duration. New takes are checked fully.

**What can still replace edited content.** `storykit board` and `filmkit
breakdown --scene` rewrite whole files and can replace what you edited. The
studio offers them only while their stage is not done.

## Breaking a script into shots

If you'd rather start from a screenplay than write `shots.yaml` by hand,
`filmkit breakdown` reads a script and turns it into scenes, a shot list, and
stubs for any character or location the script needs that isn't in the bible
yet. It needs the `claude` CLI (see Prerequisites) to read the script and
propose a draft — but the draft has no authority: every id, duration and
limit is still checked and enforced in code before anything is written,
the same way `direct`'s reviewer never gets to write a take file directly.

### Worked example

```
uv run filmkit init films/my-film --title "My Film" --blank
```

`--blank` skips the sample bible and three example shots, since the
breakdown will write its own. Open `films/my-film/script.md` and write (or
paste in) your screenplay — a formatted screenplay, Fountain, prose or plain
scene-by-scene notes are all fine; filmkit only needs to recognise or infer
scene breaks and read the action/dialogue.

```
uv run filmkit breakdown -p films/my-film
```

This prints a per-scene table (status, shot count, screen time, estimated
render time) and totals, then writes `export/breakdown_report.md` and
`shots.yaml`. Read the report first: it lists every shot with why it exists,
any new bible stubs that need attention, and anything that failed. Then:

```
uv run filmkit validate -p films/my-film
```

Fix whatever it flags — mainly, review and edit the drafted `tokens` on any
new bible stub (they come from the script, so they are a starting point, not
the final look), and add at least one reference image under each new
`bible/characters/<id>/refs/` — and once it's clean, carry on exactly as in
Quick start, e.g.:

```
uv run filmkit direct keyframes -p films/my-film
```

### Modes

`--mode` picks how the script is drafted:

| Mode | Calls | Best for |
|---|---|---|
| `auto` (default) | whichever of the two below it picks | Not sure — let filmkit decide from the script's length |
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
uv run filmkit breakdown -p films/my-film --scene s02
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
generate. To have the line actually spoken, see "Voices" and "Dialogue with
VoiceStudio", below.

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
checked like any other. `filmkit breakdown` prints the same `brain: N call(s), T
turn(s), Xs, Y in / Z out tokens, $C` usage line as `review`/`direct` (or
`brain: fake` under `FILMKIT_FAKE_BRAIN=1`), and the report records it too.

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
sheet is one such image, drawn for you: `filmkit sheets` draws a few
candidates for each character and location, the brain recommends one, and you
approve it.

```
uv run filmkit sheets draw -p films/my-film                  # draw candidates, get a recommendation
# look at export/sheets.png and export/sheets_report.md
uv run filmkit sheets approve --recommended -p films/my-film # or: sheets approve ID TAKE
uv run filmkit sheets status -p films/my-film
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
  (run `filmkit breakdown` first, or name ids).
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
- **Dry run:** `FILMKIT_FAKE=1 FILMKIT_FAKE_BRAIN=1 uv run filmkit sheets draw -p films/my-film`.

## Project folder layout

```
my-film/
  film.yaml            # title, fps, width, height, keyframe/video template names,
                       # default backend, comfy_url
  script.md            # screenplay; read only by `filmkit breakdown` (see above), not the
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
(see "Editing in the studio"); `filmkit status` shows the stale count in the
stage's detail, and `preview` and `export` warn about each stale approval and
still use it.

## Reference images and `shots.yaml`

- **Reference image priority follows file-name order.** Within each refs
  folder, images are used in file-name order — number them (`01_front.png`,
  `02_side.png`, …) if you care which one the model sees first. When a shot
  has more candidate reference images available than the template accepts,
  filmkit prioritizes each listed character's first image, then the location
  reference, then the style reference, before adding any further images,
  up to the template's declared maximum.
- **`00_sheet.png` comes first.** `filmkit sheets approve` saves the approved
  sheet as `refs/00_sheet.png`, so it sorts ahead of your own `01_…` files.
- **`shots.yaml` is rewritten by the tool** every time you run a command that
  changes shot state (PyYAML, `sort_keys=False`). Any comments you add to
  `shots.yaml` by hand will be lost the next time filmkit writes it — keep
  notes somewhere else.

## `film.yaml` fps must match your video template

`film.yaml`'s `fps` has to match the native frame rate of whichever
`video_template` you selected, or clips will play at the wrong speed:

- `wan22_ti2v_5b` — native fps **24**
- `wan22_i2v_14b_lightning` — native fps **16**

## Adding a workflow template

You don't need to touch filmkit's code to add a new ComfyUI workflow:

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
   filmkit can pre-flight-check them before queueing a job).
3. Drop both the `.json` and the `.manifest.yaml` file into
   `<film>/workflows/` inside your project (per-project templates override
   the built-in ones of the same name), then reference the template's name
   (without extension) as `keyframe_template` or `video_template` in
   `film.yaml`.

## Letting filmkit review and retake

`filmkit direct keyframes` and `filmkit direct videos` do what `filmkit
keyframes`/`filmkit videos` do (generate a take), then hand the result to a
reviewer ("the brain") that judges continuity and quality, asks for revised
wording when a take fails, and generates a retake — looping within budgets
until a take passes or the budgets run out. **`direct` never approves
anything**, the same as `keyframes`/`videos`: it only recommends a take for
you (or `approve --recommended`, below) to approve.

Budgets and reviewer settings live in `film.yaml`'s `brain:` block:

| Field | Meaning |
|---|---|
| `model` | Reviewer model, passed to `claude -p --model <model>`. Default `sonnet`. |
| `effort` | Optional. How hard the reviewer thinks per call: `low`, `medium`, `high`, `xhigh` or `max`. Omitted (the default), filmkit passes no `--effort` at all and the `claude` CLI's own default applies. |
| `keyframe_takes` / `video_takes` | Takes allowed per shot per kind before `direct` gives up and asks you. |
| `max_retry_minutes` | Run-wide cap on time spent generating video *retakes* (the first take of each shot doesn't count against it). |
| `min_duration_s` | Floor a revision's shortened duration is raised to if it would go lower; a revision can only shorten a shot's duration, never lengthen it. |
| `frames_per_clip` / `image_px` | How many frames of a video the reviewer is shown, and the pixel size images/frames are downsized to before sending. |
| `call_timeout_s` | Timeout for one reviewer call. |

Run it the same way as `keyframes`/`videos`:

```
uv run filmkit direct keyframes -p films/my-film
uv run filmkit direct videos -p films/my-film
```

Named without shot ids, `direct` picks up every shot that still needs its
kind — `planned` *and* `keyframe_ready` for `direct keyframes`,
`keyframe_approved` *and* `video_ready` for `direct videos`. So a run cut
short (Ctrl-C, a usage limit, a closed laptop) is resumed by running the same
command again: takes already on disk are not regenerated, an ok take left
without a review is reviewed first, and shots the run never reached are
picked up where it stopped.

Or review takes you already have (from `filmkit keyframes`/`videos`, or an
earlier `direct` run) without generating anything new:

```
uv run filmkit review -p films/my-film                        # latest unreviewed take per shot/kind
uv run filmkit review s01_sh01 --kind keyframe --all-takes     # every ok take of one shot/kind
uv run filmkit review s01_sh01 --force                         # re-review even an already-reviewed take
```

`review` skips anything that already has a review, so re-running it is cheap.
`--force` overrides that and re-reviews the takes it selects — use it after
changing the reviewer model or `effort`, or when you think a verdict was
wrong. It costs a call per take and overwrites the existing review file.

### The review report

Every `review`/`direct` run (re)writes `export/review_report.md`: one section
per shot listing what was tried, the reviewer's verdict and problems, and the
recommended take with a ready-to-run `filmkit approve` command when it
passed. A run also adds a **This run** table naming every shot it touched and
why it stopped where it did (`retry time cap reached`, `nothing new to try`,
a brain error). `filmkit export`'s contact sheet marks each shot's thumbnail
PASS, FAIL or `?` (unreviewed) from the same recommendation; a shot whose
keyframe you have approved keeps its `✓`, and only carries a verdict mark
when the approved take is also the recommended one.

Approving a different keyframe retires the video takes made from the old one:
they no longer show the shot as it now is, so they stop being reviewed,
recommended or offered for approval, and `direct videos` animates the new
keyframe instead. The old clips stay on disk — nothing is ever deleted.

### `approve --recommended`

```
uv run filmkit approve --recommended -p films/my-film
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

`filmkit approve <shot> <take>` still approves one take by hand; naming a
take (e.g. `k001`) together with `--recommended` is a usage error.

### Quota

The reviewer is billed per call: one review call per take, plus one revise
call for each failed take that gets a retake (a chained shot, or a take
budget running out, skips the revise call — there's nothing left to try).
`review`/`direct` print a `brain: N call(s), T turn(s), Xs, Y in / Z out
tokens, $C` line (or `brain: fake` under `FILMKIT_FAKE_BRAIN`), and the same
totals are written into the review report's run summary. Turns are the
reviewer's own steps inside one call — mostly its image reads — so a call
whose turn count creeps up is one that is doing more work per take than it
needs to.

Each review call is deliberately lean: filmkit runs the `claude` CLI with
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
pose drift (see "Holding a pose", above). Approving a take made from such a
revision updates the shot's `duration`/`end_frame` in `shots.yaml` to match.
**Re-approving an older take afterwards does not restore the shot's earlier
duration or clear a set `end_frame`** — edit `shots.yaml` by hand if you want
those original values back.

### Dry runs without a real brain

`FILMKIT_FAKE_BRAIN=1` swaps the reviewer (or, for `filmkit breakdown`, the
script drafter) for a scripted stand-in that always passes, instead of
calling the `claude` CLI — independent of `FILMKIT_FAKE` (below), which
swaps the generation backend. Combine both to try `direct`/`review` without
either ComfyUI or Claude Code running:

```
FILMKIT_FAKE=1 FILMKIT_FAKE_BRAIN=1 uv run filmkit direct keyframes -p films/my-film
```

## Voices

filmkit and storykit speak through a voice runtime on this Mac. New projects
use it by default (`engine: qwen3`). It is Qwen3-TTS (a VoiceDesign model that
makes a voice from a description, and a Base model that clones it) plus
Whisper large-v3 to check each take. Install it once:

```
uv run filmkit setup voice            # into ~/qwen3-voice
uv run filmkit setup voice --dir DIR  # or somewhere else
```

It makes a Python 3.12 environment with `mlx-audio==0.5.8`,
`mlx-whisper==0.4.3` and `soundfile==0.14.0`, then downloads the models (about 10 GB). The studio's
Setup page has the same thing as an "Install the voice runtime" button, and
`filmkit doctor` / `storykit doctor` show whether it is there.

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
render evens out loudness) and so are filmkit's delivery hints (pace and
emphasis from the director); both only apply to VoiceStudio engines. Qwen3
speaks English, Chinese, Japanese, Korean, German, French, Russian,
Portuguese, Spanish and Italian (`en`, `zh`, `ja`, `ko`, `de`, `fr`, `ru`,
`pt`, `es`, `it`). For any other language, use a VoiceStudio engine; asking
Qwen3 for one stops with an error that says so.

**Re-voicing.** To move a project to Qwen3:

```
uv run storykit revoice -p stories/my-story        # --engine qwen3 is the default
uv run filmkit voices revoice -p films/my-film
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

By default filmkit speaks with its own voice runtime (see "Voices"). This
section is about the optional route: VoiceStudio, a separate app that renders
and transcribes audio. To use it, install it, start it, set the engine to
`voicestudio:<id>` and make sure it's reachable at the URL in your project's
`film.yaml` (`audio.url`, default `http://127.0.0.1:3900`) before running any
`filmkit voices` command or `filmkit dialogue`. The rest of this section
applies to every engine unless it says otherwise.

A shot gets dialogue by writing `SPEAKER: line` into its `dialogue` field in
`shots.yaml` (`filmkit breakdown` does this for you from a screenplay). The
speaker must be one of the shot's `characters`, matched to a character id or
name; a leading `(whispering)` right after the colon is a delivery hint, not
spoken text. A shot with no `dialogue` is silent, exactly as before.

### Worked example

```
uv run filmkit voices draft -p films/my-film
```

One brain call drafts a plain-words voice description (gender, age, pitch,
accent, pace, texture, manner) for every character with a line, from the
bible entry and their lines, and writes it to
`bible/characters/<id>/voice/voice.yaml`. It never touches a `voice.yaml`
that already exists, so it's safe to re-run after adding a new speaking
character. Open the file and edit the description in your own words — it's
a starting point, not the final say.

```
uv run filmkit voices audition mira -p films/my-film
```

Renders a handful of fresh candidates of that description saying a test line
(the character's first line by default) into
`bible/characters/mira/voice/auditions/`. The first time you audition a
character, only the first sentence of `description` — the fixed attributes
(gender, age, pitch, accent) — is turned into the voice design by
VoiceStudio's `/design/describe`; the rest of the sentence(s) are pace/
texture/manner notes for you, not for the parser. filmkit prints the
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
fail, filmkit prints a hint to try removing the pitch (and, if that's still
not enough, the accent) from `instruct` in `voice.yaml` and auditioning
again. Listen to the candidates that did pass, then:

```
uv run filmkit voices approve mira a002 -p films/my-film
```

copies `a002.wav` to `bible/characters/mira/voice/reference.wav` and records
it as the character's approved reference. `approve` refuses a candidate
that failed its check unless you add `--force` — the message names why it
failed, so you can approve it anyway if you listened and it's actually
fine (the studio's Cast tab offers "Approve anyway"). A candidate that
dropped or added words keeps its line as `ref_text` even when forced, so
approve one of those only if the transcriber misheard it. Repeat draft/audition/approve for every speaking character, then:

```
uv run filmkit dialogue -p films/my-film
```

For every shot with a line and no approved take yet, this speaks it, checks
the result against the script, and retakes within a budget
(`audio.takes_per_line`) — the same generate-and-recommend idea as `filmkit
direct`, except dialogue is never reviewed by the brain, only checked by
machine (see "What the check does — and doesn't", below). It prints a table
and writes `export/dialogue_report.md`: read the report, listen to the
recommended takes, then approve them —

```
uv run filmkit approve s01_sh01 d002 -p films/my-film
# or, for every shot at once:
uv run filmkit approve --recommended -p films/my-film
```

`--recommended` approves a shot's passing dialogue pick before its
keyframe/video pick, so approving dialogue first is the default order.
**Approving a shot's dialogue take, before it has any video yet, sets
the shot's `duration` to match the spoken line** (plus a little tail room,
`audio.tail_s`, clamped to `min_shot_s`/`max_shot_s`) — so by the time you
run `filmkit keyframes`/`videos` (or `direct`), shot lengths already follow
what's actually said, instead of you guessing a duration up front and the
line running long or short. Approving dialogue after a video already exists
(a failed video attempt doesn't count) leaves the shot's length alone, and
warns if the line now runs past it; so does a line longer than the longest
shot allows.

Carry on exactly as before — `keyframes`/`videos`/`direct`/`approve` — then:

```
uv run filmkit export -p films/my-film
```

Approved dialogue gets its own audio lane in the exported timeline, next to
its shot's clip, so it imports into Resolve already in sync.

### Cloning a voice from your own recording

Instead of a designed voice, you can clone a real recording: drop a WAV
file at `bible/characters/<id>/voice/reference.wav` yourself (a few seconds
of clean, single-speaker speech is enough), then run

```
uv run filmkit voices transcribe mira -p films/my-film
```

to fill in the clone's `ref_text` from the recording (needed so the engine
knows what the reference audio says). `filmkit voices list` shows a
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

After each take, filmkit transcribes it back and compares the words to the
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
storykit report, first in the publish kit's notes and on the studio's Cast
tab. To change engine, set `audio.engine` in `film.yaml` (per character,
`voice.yaml`'s own `engine` field overrides it) or run `filmkit voices
revoice` (see "Voices"). filmkit doesn't ship, install or license any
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

`FILMKIT_FAKE_VOICE=1` swaps the voice engine for a scripted stand-in that
produces short placeholder audio instead of contacting it — the same idea as
`FILMKIT_FAKE` for ComfyUI. Combine it with `FILMKIT_FAKE_BRAIN=1` to also
skip `claude` for `voices draft`:

```
FILMKIT_FAKE_VOICE=1 FILMKIT_FAKE_BRAIN=1 uv run filmkit voices draft -p films/my-film
FILMKIT_FAKE_VOICE=1 uv run filmkit dialogue -p films/my-film
```

## Sound: ambience and effects

filmkit can add ambience (a bed under a run of shots) and spot effects (a door,
footsteps, paper) to a film. They are made by Stable Audio 3 Small SFX, the
same runtime storykit uses, which is under the Stability AI Community
Licence. Run `scripts/setup_stable_audio.sh` once (it wraps `filmkit setup
stable-audio`) and accept the licence on Hugging Face.

The flow:

```
uv run filmkit sound plan -p films/my-film      # draft sound.yaml
# review and edit films/my-film/sound.yaml
uv run filmkit sound make -p films/my-film      # make takes, pick the best passing one
uv run filmkit preview -p films/my-film         # export/preview.mp4 with all sound
uv run filmkit export -p films/my-film          # Resolve timeline with sound lanes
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
uv run filmkit sound approve e01 x002 -p films/my-film          # pick a take
uv run filmkit sound approve e01 x002 --force -p films/my-film  # pick one that failed its checks
uv run filmkit sound reroll e01 -p films/my-film                # one more take
```

To have one shot watched again, delete its line from `sound/watched.yaml` and
run `filmkit sound plan`.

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

`filmkit preview` renders `export/preview.mp4`: the approved clips in order
with dialogue, ambience and effects. Ambience is ducked under speech by
`duck_db`. It needs no Stable Audio runtime, ComfyUI or voice engine, and works
with sound off or no `sound.yaml` (dialogue only). Cues that are missing,
stale or mistimed are left out and listed.

`filmkit export` writes each ambience and effect to `export/sound/<cue>.wav`
at its prepared level, not ducked, and puts them in the Resolve timeline:
dialogue on lane −1, ambience on lane −2, effects on lane −3, all with the
`effects` audio role, so you can duck in Resolve. `filmkit status` prints one
sound line under the table, and ends with a `next:` line (see "Running the
pipeline" under Studio).

For a dry run with no models:

```
FILMKIT_FAKE_SOUND=1 FILMKIT_FAKE_BRAIN=1 FILMKIT_FAKE_VOICE=1 uv run filmkit sound plan -p films/my-film
```

There is no video-to-audio model here. The ones tried voice mouth movements
instead of making sound; see `bench/NOTES.md`.

## Dry runs without ComfyUI

Set `FILMKIT_FAKE=1` to run any command against a fake backend that produces
instant placeholder images/clips instead of contacting ComfyUI — useful for
trying out the CLI, a new project layout, or the export/Resolve step without
waiting on real generation:

```
FILMKIT_FAKE=1 uv run filmkit keyframes -p films/my-film
```

## storykit: narrated still-image stories

`storykit` turns a topic or a script into a narrated video made of still
images: a narrator (and, if you like, a few characters) speaks over a
sequence of pictures that drift with a slow Ken Burns move, with title and
chapter cards, key-term cards, date/place overlays and captions. It is a
separate command from `filmkit` and lives in its own project folder. It
covers explainers, history stories and vertical shorts — the pictures are
stills, not animated clips.

The title card shows the story's first picture behind the title in large
condensed capitals with the subtitle on an accent pill. Chapter cards show
each chapter's first picture, its number and name. Term cards show a "KEY
TERM" pill, the term and its definition. The text animates in over about a
second, then holds still. Over a picture, title and chapter text use the
lighter of `ink` and `paper`, so light themes stay readable. Overlays and
captions are unchanged.

### What you need

- **ComfyUI 0.6.0 or newer** running, with the Qwen-Image-Edit 2511 files
  (`scripts/fetch_models.sh download` fetches them: the 2511 model, its
  Lightning LoRA and the RealESRGAN x2 upscaler). Pictures are drawn at
  1024×576 and doubled to 2048×1152 by the upscaler. If the upscaler will
  not load, set `images.template: qwen_edit_2511_lightning` in `story.yaml`.
- **The voice runtime** installed (see "Voices"); VoiceStudio only if you choose a VoiceStudio engine.
- **The `claude` CLI installed and logged in.** storykit uses it as its
  drafting and checking brain: it researches and writes topic-mode scripts,
  breaks a script into pictures, drafts voice descriptions and looks at each
  drawn image. Not needed with `FILMKIT_FAKE_BRAIN=1`.
- ffmpeg and ffprobe on your machine.

### The flow

Two ways in. From a topic, storykit researches and writes the script (and a
`sources.md` listing where the facts came from); from your own script you
skip `write`.

```
uv run storykit new stories/transistor --topic "the invention of the transistor" --minutes 5
uv run storykit write -p stories/transistor     # topic mode only: script.md + sources.md
uv run storykit board -p stories/transistor     # script -> storyboard.yaml + cast list
uv run storykit cast -p stories/transistor      # reference sheets + voice auditions
uv run storykit approve sheet bardeen s002 -p stories/transistor
uv run storykit approve voice narrator a001 -p stories/transistor
uv run storykit make -p stories/transistor      # speak, draw, render
```

From a script you already have:

```
uv run storykit new stories/fall --script my-script.md --aspect 9:16 --title "The Fall"
uv run storykit board -p stories/fall
uv run storykit cast -p stories/fall
# approve, then:
uv run storykit make -p stories/fall
```

`write` will not overwrite an existing `script.md` unless you pass
`--force`, which first keeps the old one as `script.prev.md`. `board` takes
`--pace sparse|normal|dense` (how often the picture changes). Re-running
`board` keeps the storyboard it replaces as `storyboard.prev.yaml`.

**Changing the script after the takes exist.**

- After you edit `script.md`, run `storykit board` again (or Storyboard in the studio). It re-storyboards and
  keeps what the edit didn't touch: unchanged chapters are reused as they are, changed chapters are redrafted
  with their previous beats as a guide, and pictures and voice lines carry over wherever their content is the
  same. A wording fix keeps the beat's picture and re-voices only that line. It prints what it kept, e.g.
  "reused 5 of 7 chapters; kept 38 of 42 pictures and 51 of 55 lines; 4 pictures and 6 lines to make".
  Music cues follow their chapters and sound cues their beats; new chapters and beats get planned by
  `storykit music` / `storykit sound`. The old takes stay in `beats.prev-<time>/` (and `storyboard.prev.yaml`,
  `sound.prev.yaml`, `music.prev.yaml`). `storykit board --fresh` redraws everything.
- A re-storyboard that was interrupted (the Mac slept, the process was killed) is finished by the next
  `storykit board`; until then `storykit status` says "an interrupted re-storyboard — run storykit board to
  finish it" (the studio: "… run Storyboard to finish it").

`make --preview` renders a half-size, 15 fps version quickly (missing images
become placeholders) so you can check timing before committing to the full
render. `render` on its own reassembles the video from what is already
picked.

### The script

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

### `story.yaml`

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

### What you approve, and what is automatic

You approve **the cast, once**: `storykit cast` draws candidate reference
sheets for each character and place and auditions voices for the narrator and
each speaker. You choose one of each with `approve sheet <id> <take>` and
`approve voice <id> <audition>`. The sheets and voices are drawn from each
entry's `description` in `cast/<id>/cast.yaml` (the storyboard fills it in);
`cast` warns about any character or place whose description is still empty.

Everything after that runs by itself. Each spoken line is transcribed and
checked and retaken until it passes (the check is filmkit's: the word error
rate, extra words before or after the line, and the speaking rate); each picture is drawn with the approved
sheets as references, looked at by the brain, and redrawn with a corrected
prompt if it has a blocking problem. When a line or a picture runs out of
takes, the best one is kept and marked "needs you".

When you dislike one, redo just that one:

```
uv run storykit reroll b012 --image -p stories/transistor
uv run storykit reroll b012 --line 2 -p stories/transistor
uv run storykit pick b012 i002 -p stories/transistor              # any existing image take
uv run storykit pick b012 t003 --line 2 -p stories/transistor     # or a line take
uv run storykit render -p stories/transistor
```

Takes are never overwritten or deleted, so picking an older one always works.

### Unattended mode

`storykit auto DIR [--preview]` carries a story from wherever it is to a
finished video with no approvals: it writes the script (topic mode, when
`script.md` is missing), makes the storyboard, then makes the choices you
would make at `approve`. For each reference sheet the brain looks at the
candidates and picks the best; if every candidate misreads the description
(a metaphor drawn literally, say) it rewrites the description in
`cast/<id>/cast.yaml` more literally, draws a new batch and picks again
(this is the one place storykit overwrites your text; the old and new text are
logged). For each voice it takes the audition that passed its check (which
means it dropped and added no words), then one that could not be checked,
with the lowest word error and a speaking rate nearest 2.6 words a second.
When none passed it auditions one more round, and if still none passed it
approves nothing: the voice is marked "needs you" and the run stops before
speaking the lines, naming each voice and why, and pointing to
`export/decisions.md`. Listen to the auditions and approve one ("Approve
anyway" in the studio's Cast tab, or `storykit approve voice <id>
<audition> --force`), then run `auto` again. When `script.md` changed since
the storyboard (or a re-storyboard was interrupted), `auto` re-storyboards it
first, keeping what the edit didn't touch as `storykit board` does, and plans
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
music is on, that ComfyUI has the ACE-Step files (`scripts/fetch_models.sh
download` fetches them; or set `music: {enabled: false}` in `story.yaml`). To
only re-render a finished story without them, use `storykit render`.

### Outputs and progress

`export/` holds `story.mp4` (or `preview.mp4`), `captions.srt` (all
narration, including lines spoken over cards; burned captions stay off the
cards), `contact_sheet.png` (every picture at a glance) and `report.md` (what
was picked, takes made per beat, image and voice time, anything needing you,
timing). `render` warns first when it is about to use stale picks.

```
uv run storykit status -p stories/transistor
```

shows how many lines and images are picked and, while music is on, how many
music cues (`music: 1/2 picked`), what needs you or is stale (because the
script, cast, `music.yaml` or a chapter's length changed), a warning when
`music.yaml` cannot be read, and the next command to run.

### Music

Optional background music, one cue per chapter, made by ACE-Step 1.5 in
ComfyUI and mixed under the voice.

- **Prerequisites.** `scripts/fetch_models.sh download` fetches the four
  ACE-Step files (the turbo diffusion model, two Qwen text encoders and the
  VAE); ComfyUI must be running. The **voice runtime** (or VoiceStudio,
  if that is your engine) transcribes each candidate to check for vocals.
- **The plan.** `storykit music -p DIR` drafts `music.yaml` (one brain call:
  tags, bpm and key per chapter cue `c01`, `c02`, ...) if it is missing, then
  makes candidates for every cue and lists them to listen to. `music.yaml` is
  yours: edit the tags, bpm or key and run `music` again; storykit keeps your
  cues. `music` only adds cues for chapters without one (new chapters after a
  re-storyboard), and a re-storyboard renumbers and relabels cues to follow
  their chapters (the old file stays as `music.prev.yaml`; a removed chapter's
  cue folder and pick go to `music/.prev-<time>/`). If you edit `music.yaml`
  while `music` is planning new cues, it stops with "music.yaml changed while
  planning — run it again".
- **Choosing.** `storykit approve music c01 m002 -p DIR` picks a candidate
  (`--force` for one that failed its check). `storykit reroll c01 --music`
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

### Sound

Optional ambience and spot effects, made by Stable Audio 3 Small SFX and mixed
quietly under the narration and music: a bed for where the story is (wind on
the Moon, a control room's murmur) and a few effects that land on a beat (a
launch, a door, applause).

- **Setup, once.** `scripts/setup_stable_audio.sh` (a wrapper for `filmkit setup
  stable-audio`) clones Stability's runtime
  to `~/stable-audio-3` (pinned commit) and installs it. Accept the model
  licence at https://huggingface.co/stabilityai/stable-audio-3-small-sfx while
  signed in to the Hugging Face account this Mac uses. The first take
  downloads the weights (about 3.3 GB). The voice runtime (or VoiceStudio, if
  that is your engine) transcribes each candidate to check for speech.
- **The flow.** `storykit sound -p DIR` drafts `sound.yaml` (one brain call)
  if it is missing and stops. Edit it if you like, run `storykit sound` again
  to make candidates for every cue, listen to the files it lists, then
  `storykit approve sound CUE TAKE -p DIR` (`--force` for a take that failed
  its check). `storykit reroll CUE --sound` makes one more candidate. Picks are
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
  earliest are kept); a plan you edit is not capped. storykit keeps your cues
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
- **If it stops.** A missing runtime or an unaccepted licence stops `storykit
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
- **Resolve.** `storykit export` puts ambience on audio lane -3 and effects on
  lane -4 (role "effects"), each as the levelled sound at its timeline length
  and not ducked, so you can duck it in Resolve.
- **Why not ComfyUI.** ComfyUI 0.38 loads the Stable Audio 3 weights but its
  decoder turns every take into broadband noise on Apple Silicon (open issue
  Comfy-Org/ComfyUI#16087), so storykit runs Stability's official runtime
  (github.com/Stability-AI/stable-audio-3, MIT) instead.
- **Licence.** Stable Audio 3 Small SFX is under the Stability AI Community
  License: free for commercial use while your annual revenue is under US$1
  million; above that you need an enterprise licence from Stability AI.
- **Dry runs.** `STORYKIT_FAKE_SOUND=1` (or `FILMKIT_FAKE=1`) uses a fake
  backend that makes instant placeholder sounds; `FILMKIT_FAKE_BRAIN=1` drafts
  a fixed plan.

### Publishing to YouTube

```
uv run storykit publish -p stories/transistor
```

makes everything you need to upload by hand (there is no YouTube login or
upload). The first run asks the brain once for `publish.yaml` in the story
folder: a title (with two alternates), a description, tags, up to three
hashtags, a credits line and three thumbnails (a picture, a short hook and
the side the hook sits on). Edit it freely; later runs never ask the brain
again and keep your edits. `storykit publish --redraft` asks again and keeps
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
uv run storykit publish --redo 2 -p stories/transistor            # re-frame thumbnail 2 on the GPU
uv run storykit publish --redo 2 --cover -p stories/transistor    # the same for cover 2
uv run storykit publish --accept 2 -p stories/transistor          # keep thumbnail 2 as it is
uv run storykit publish --accept 2 --cover -p stories/transistor
```

ComfyUI is optional here. Without it the kit is still built (pictures are
enlarged without upscaling) and weak images are flagged with the check's
reason followed by "ComfyUI isn't running — start it and press Redo with GPU".
If the upscaler fails for another reason, the pictures are enlarged without it
and `kit.md` notes the error. `storykit doctor` lists publish under the claude
checks.

The kit counts as out of date when `publish.yaml`, `sources.md`, `story.yaml`,
the storyboard or any pick is newer than `export/publish/kit.md`; `storykit
status` then offers `storykit publish`. An edit saved while a build runs is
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
thumbnail's picture clears its earlier re-frames. `storykit auto` (and Auto in
the studio) makes the kit after the pictures and before rendering; if making
the kit fails, Auto flags "publish kit" and still renders.

### Resolve export

```
uv run storykit export -p stories/transistor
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

### Voice licences

New stories speak with `qwen3` (Apache-2.0), which is fine for a video you
will monetise. A story on OmniVoice (CC-BY-NC) or another unchecked
VoiceStudio engine gets a licence line in `storykit report` and at the top of
the publish kit's notes, and a banner on the studio's Cast tab. To move it
to Qwen3, run `storykit revoice -p DIR` or press "Re-voice with Qwen3". See
"Voices" and "Licence flags, and switching engines".

### Trying it offline

The same switches as filmkit work here, so the whole chain runs without
ComfyUI, a voice engine or `claude`:

```
export FILMKIT_FAKE=1 FILMKIT_FAKE_VOICE=1 FILMKIT_FAKE_BRAIN=1
uv run storykit new /tmp/demo --topic "a fortress" --minutes 0.3 --aspect 9:16
uv run storykit write -p /tmp/demo && uv run storykit board -p /tmp/demo
uv run storykit cast --count 1 -p /tmp/demo
uv run storykit approve sheet old_tom s001 -p /tmp/demo
uv run storykit approve voice old_tom a001 -p /tmp/demo
uv run storykit approve voice narrator a001 -p /tmp/demo
uv run storykit make -p /tmp/demo
```

`FILMKIT_FAKE_BRAIN_FAIL=<beat id>` (for example `b003`) makes the fake image
checker fail that beat's first drawing once, to watch the retry.

## Running tests

```
uv run pytest                          # unit + pipeline tests, no GPU/ComfyUI needed
uv run pytest -m comfy tests/integration   # opt-in: needs a running ComfyUI
```

## Measured generation times on this machine

From `bench/report.md` (Apple M5 Max, 36 GB unified memory, ComfyUI/Metal —
no CUDA). These are the numbers that picked the defaults in `film.yaml`:

| config | kind | template | size | frames | time | peak memory |
|---|---|---|---|---|---|---|
| kf-qwen-720p | image | `qwen_edit_2509_lightning` | 1248x720 | – | 72 s | 32.2 GB |
| vid-14b-lightning-480p | video | `wan22_i2v_14b_lightning` | 832x480 | 65 | 22.0 min | 33.4 GB |
| vid-14b-lightning-360p | video | `wan22_i2v_14b_lightning` | 640x368 | 65 | 8.5 min | 33.3 GB |
| vid-5b-480p | video | `wan22_ti2v_5b` | 832x480 | 97 | 14.7 min | 31.5 GB |
| vid-5b-704p | video | `wan22_ti2v_5b` | 1280x704 | 97 | 57.6 min | 33.1 GB |

Chosen defaults: keyframes with `qwen_edit_2509_lightning` (~72 s at
1248x720); video with `wan22_i2v_14b_lightning` at 832x480, 16 fps. In the
6-shot acceptance film produced on this machine, a 4-second shot (65 frames)
took about 23–24 minutes, a 3-second shot (49 frames) about 11–13 minutes,
and a 2-second shot (33 frames) about 7 minutes; dropping to 640x368
brought a 4-second shot down to about 8.5 minutes. Memory peaks around
33 GB of this machine's 36 GB, so don't run other heavy applications while
generating.

**`wan22_ti2v_5b` produces corrupted frames on this Mac (MPS)** — the first
frame is fine but later frames degrade into color noise. Don't use this
template until that's fixed; `wan22_i2v_14b_lightning` is the working
default.

## Tips from the acceptance run

- **Always give a shot a `location`.** Without one, the keyframe model has
  nothing to ground the background in and tends to produce something
  abstract.
- **The 4-step lightning LoRAs run at cfg 1**, so the text prompt steers
  motion only weakly during video generation, and the model tends to relax
  held poses or expressions over the clip. For "hold this pose/expression"
  shots, keep the duration short (2 seconds) and describe the stillness
  explicitly in the action line, or trim the clip down in Resolve.
- **Say what must *not* change.** e.g. "the door stays open, she is the only
  person in the scene." Leaving this unstated gives the model room to
  invent action (like closing a door) that reveals content you didn't ask
  for.
- **Review more than one frame before approving a video take** — play the
  clip, or at least look at several frames, since the first, middle, and
  last frames can each hide artifacts the others don't show.
- **Spend your retakes on keyframes, not videos.** `--takes N` on
  `filmkit keyframes` is cheap (about a minute per extra take); a video
  retake costs the full generation time above. Iterate on the still first.
- **A `previous_shot`-chained shot inherits whatever is in the previous
  clip's last frame** — including any mistakes in it — since that frame
  becomes its starting image.
- **A character sheet generated with no input image may get a checkerboard
  background** instead of the requested solid color. In testing this did
  not leak into downstream keyframes, but keep an eye on it.

### Holding a pose / animating between two keyframes

Set a shot's `end_frame` to condition the video on an end image as well as
the start image, using `end_frame_template` (`wan22_flf_14b_lightning` by
default) instead of `video_template`:

- **`end_frame: hold`** — the clip ends on the same approved keyframe it
  started from. Use this for a "hold this pose/expression" shot instead of
  (or in addition to) shortening the duration: with an end frame pinned down
  as well as the start frame, the 4-step lightning LoRA has much less room to
  relax the pose over the clip, since it's already steering weakly at cfg 1.
- **A second keyframe as the end frame** — run `filmkit keyframes <shot_id>`
  again to add another keyframe take to the same shot (e.g. `k002`), then set
  that shot's `end_frame: k002`. The clip animates from the approved keyframe
  to that one, which is a good way to get a specific, controlled amount of
  motion instead of leaving it to the prompt.
- **Identical start and end frames give a near-static clip** — useful for a
  "hold" shot, but if that's not what you want, make sure the second keyframe
  actually differs from the first.

## Interruption and resuming

`filmkit keyframes` and `filmkit videos` run one job at a time and write
`shots.yaml` and each take's sidecar atomically after every job. If you
Ctrl-C mid-run, at most the one job in flight is lost — everything already
finished stays done. Re-running the same command picks up only the
unfinished shots.

- Ctrl-C also cancels the in-flight ComfyUI job (a best-effort
  `POST /interrupt` to the server) before the command exits, so re-running
  afterwards queues a fresh job instead of piling up behind the one that was
  still running on the server.
- **`--takes N` only adds retakes to shots that are still eligible** (e.g.
  `planned` for `filmkit keyframes`, `keyframe_approved` for
  `filmkit videos`) — a shot that already advanced past that status from a
  previous run won't get more takes just by re-running the bare command with
  a larger `--takes`. Name the shot explicitly to add more takes to it, e.g.
  `filmkit keyframes s01_sh01 --takes 3`.
- It is safe to run `filmkit approve` from a second terminal while a batch
  (`filmkit keyframes`/`filmkit videos`) is running in another. Every state
  change is a locked read-modify-write of a single shot in `shots.yaml`, so
  the two processes cannot clobber each other's updates — this is also what
  the future web UI will rely on to run alongside a batch.
