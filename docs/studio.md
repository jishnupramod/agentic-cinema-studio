# Studio

![The storyboard: every beat's picture and line, approved](images/studio-storyboard.jpg)

*The storyboard. Each beat shows its picture and line; you approve, reroll or edit it in place.*

![The Render tab: preview and final video, each with Show in Finder](images/studio-render.jpg)

*Render. A quick preview for timing, then the full-quality video; Show in Finder opens the file's folder.*

![The Publish tab: the YouTube title, description, tags and thumbnails](images/studio-publish.jpg)

*Publish. The YouTube kit: title, description, tags and thumbnails, each ready to copy.*

`acs` is a local web app for reviewing and picking: every keyframe, video,
dialogue take, reference sheet, voice audition, sound cue and preview of a
film or story can be watched or heard in place, approved with a click or a
key, and rerolled as a background job whose progress you can see. It lists
the projects in `<root>/films/*` (folders with `film.yaml`) and
`<root>/stories/*` (folders with `story.yaml`).

Open it with:

```
acs               # --root DIR (default: your projects folder), --port N (default 8787), --no-open
```

`acs` prints a URL like `http://127.0.0.1:8787/?key=<hex>` and opens it
unless you pass `--no-open`. If the port is taken it uses the next free one.
It listens on 127.0.0.1 only.

**The key.** Every run makes a fresh random key. Opening the URL with `?key=`
sets an HttpOnly cookie and the page removes the key from the address bar;
every `/api` and `/media` request must carry it, otherwise it is refused
(401), and requests with an unexpected `Host` header are refused (403). That
keeps other web pages and other users of this machine from reading your
projects or starting jobs. Restarting `acs` makes a new key, so open the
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
voice, previews and renders run the `acs film` / `acs story` commands as background
jobs, one at a time, in order. Queued jobs can be removed and the running one
cancelled. Each job's output is written to `<root>/.studio/jobs/<id>.log`
and the history (last 200 jobs) to `<root>/.studio/jobs/index.json`. A job
still running when `acs` stops is marked failed ("studio restarted"). When
files change on disk outside the page's own actions, a bar offers to
refresh. Only one studio can run per root (a second one exits with a message); each
port has its own cookie, so studios on different ports don't clash.

## Running the pipeline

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
`fresh` (redraw everything, like `acs story board --fresh`). After an
interrupted re-storyboard the Storyboard row says "an interrupted
re-storyboard — run Storyboard to finish it". A stage that waits on your
review also has Approve all recommended, which approves what the reviewer
recommends and nothing else.

The Next banner sits above every tab. It shows the project's next step; for
a film it is the same one `acs film status` prints (`acs story status` does not
print one):

- **Next: ...** with Run (this one step) and Run until it needs me.
- **Needs you: ...** with Approve all recommended (where the stage has one)
  and a link to the tab where you review.
- **Blocked: ...** with a link to the run tab.
- **All done**, with a link to preview or render. Files are in `export/`.
- While a chain runs, **Chain running** and Stop.

Stories also have an Auto button, which runs `acs story auto`: it decides the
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
  `acs story sound` only drafts `sound.yaml` (Sound goes from "no sound.yaml
  yet" to "0 of 4 cues have sound"), so the chain runs it again to make the
  sounds.

The chain never approves anything; approving stays your click. There is one
chain per project. While it runs, starting a stage, an approve or Auto is
refused ("stop the chain first"), and a chain does not start while a stage
job of the project is queued or running. The chain's voices steps run
`acs film voices draft --pending` and `acs film voices audition --pending`, so
only the speakers still without a voice, or without auditions, are drafted
or auditioned. If `acs` stops or restarts, the chain
stops with "studio restarted" and its queued job is cancelled; chains never
resume. A stage whose service is down (ComfyUI, the voice engine, `claude`) fails
with that tool's own message in its log.

`acs film status` now ends with one line: `next: <command>`, `needs you:
<why>`, `blocked: <why>` or `all done`. `acs story status` is unchanged.

**Not yet.** The editors cannot add, remove, split or reorder beats, shots
or lines. A story's script can be edited (Inputs, under New projects) and
Storyboard then re-storyboards it, keeping what the edit didn't touch.

## New projects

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
  `[1945]`, `&amp;` for `&`). ACS undoes that escaping when it reads a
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
- The terminal commands still work: `acs film init` and `acs story new`
  (`acs story new … --no-music --no-sound` turns music and sound off).

## Setup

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
`~/.config/acs/settings.yaml` (or `$ACS_CONFIG_DIR/settings.yaml`).
Downloads go there, and the checks look there. `acs setup models` without
`--dir` needs this folder set first (on the Setup page, or pass `--dir`).

The Run tab also warns when a stage you are about to run needs something that
is missing. The warning never blocks a run.

The same checks and fixes are available in the terminal:

```
acs film doctor [-p films/my-film]      # check the machine, or one film
acs story doctor [-p stories/my-story]  # the same for a story
acs setup stable-audio [--dir DIR]
acs setup models [--template T]... [--dir DIR] [-p PROJECT]
acs setup ffmpeg                   # installs with Homebrew
```


## Editing in the studio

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

**Run redoes only stale items.** `acs film status` and the run tab count them
("· 1 stale" in a stage's detail). A stage with stale shots is not done: Run
makes new takes for those shots only and then waits for you to approve them.
A new keyframe makes the shot's video stale too, because the video was made
from the old keyframe. A shot chained from the previous shot's video waits
for that video: while the previous shot has no approved video, Keyframes shows
"· 1 waiting for the previous shot's video" and Run animates the previous shot
first, then chains this one again. `acs film direct keyframes` / `videos` and
`acs film dialogue` pick up stale shots by default. Stories already worked this way:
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

**What can still replace edited content.** `acs story board` and `acs film
breakdown --scene` rewrite whole files and can replace what you edited. The
studio offers them only while their stage is not done.
