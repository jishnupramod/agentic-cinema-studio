// Mirrors of the server's view models (src/studio/views/*.py, projects.py, jobs.py); snake_case kept.

export type ProjectKind = "film" | "story";

export interface ProjectSummary {
  kind: ProjectKind;
  name: string;
  title: string;
  thumb: string | null;
  status_line: string;
  modified: number; // epoch seconds
  next: string; // "Next: Keyframes", "Needs you: …", "Blocked: …", "All done" or ""
  beats?: number | null; // a story's beats; null for films and stories without a storyboard
  minutes?: number | null; // a story's length in minutes; null for films
  needs_you?: boolean; // the next step is waiting on the user
}

// ---- jobs ----
export type JobState = "queued" | "running" | "done" | "failed" | "cancelled";

export interface Job {
  id: string;
  kind: string;
  project: { kind: ProjectKind; name: string } | null;
  target: Record<string, string | number>;
  options: Record<string, string>;
  label: string;
  argv: string[];
  state: JobState;
  created: number;
  started: number | null;
  finished: number | null;
  exit_code: number | null;
  log_tail: string[];
  error: string | null;
}

// ---- film ----
export interface ReviewView {
  verdict: string;
  summary: string;
  problems: string[];
}

export interface TakeView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  error: string | null;
  review: ReviewView | null;
  approved: boolean;
  created: string | null;
}

export interface DialogueTakeView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  verdict: string | null;
  wer: number | null;
  transcript: string | null;
  reasons: string[];
  duration: number | null;
  approved: boolean;
}

export interface ShotRow {
  id: string;
  scene: string;
  status: string;
  duration: number;
  flags: string[];
  thumb: string | null;
  line: string | null; // the shot's action
  note: string | null; // Claude's pencilled note: the first review problem, or "approved ✓"
  needs_you: boolean;
  waiting: "keyframe" | "video" | null; // the kind of take that waits on you
}

export interface FilmView {
  name: string;
  title: string;
  fps: number;
  width: number;
  height: number;
  shots: ShotRow[];
  status_line: string;
  sound_line: string | null;
}

export interface ShotDetail {
  id: string;
  scene: string;
  duration: number;
  action: string;
  camera: string;
  characters: string[];
  location: string | null;
  dialogue: string | null;
  approved: Record<string, string | null>;
  keyframes: TakeView[];
  videos: TakeView[];
  dialogue_takes: DialogueTakeView[];
  sound_here: Record<string, unknown>[];
  stale: Record<string, string>;
  edit: EditField[];
}

export interface PreviewView {
  file: string | null;
  rendered: number | null;
}

// ---- story ----
export interface ImageTakeView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  error: string | null;
  verdict: string;
  problems: string[];
  picked: boolean;
  created: string | null;
}

export interface LineTakeView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  verdict: string;
  wer: number | null;
  transcript: string | null;
  reasons: string[];
  duration: number | null;
  picked: boolean;
}

export interface LineView {
  n: number;
  speaker: string;
  text: string;
  takes: LineTakeView[];
  picked: string | null;
  stale: boolean;
}

export interface BeatRow {
  id: string;
  kind: string;
  summary: string;
  image_picked: boolean;
  lines_voiced: number;
  lines_total: number;
  flags: string[];
  thumb: string | null;
  line: string | null; // the first narration line
  note: string | null; // Claude's pencilled note: the first review problem, or "approved ✓"
  needs_you: boolean;
  waiting: "image" | "line" | null; // what waits on you: a picture or a line to pick
}

export interface StoryView {
  name: string;
  title: string;
  aspect: string;
  beats: BeatRow[];
  status_line: string;
}

export interface BeatDetail {
  id: string;
  kind: string;
  picture: string;
  cast: string[];
  card: Record<string, unknown> | null;
  overlay: string | null;
  image_takes: ImageTakeView[];
  lines: LineView[];
  image_stale: boolean;
  edit: EditField[];
}

export interface RenderFile {
  file: string;
  rendered: number;
  path: string;            // relative to the story folder, e.g. export/story.mp4
}

export interface RenderView {
  preview: RenderFile | null;
  final: RenderFile | null;
}

// ---- cast ----
export type CastKind = "character" | "location" | "place" | "voice";

export interface SheetView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  error: string | null;
  approved: boolean;
  created: string | null;
}

export interface AuditionView {
  id: string;
  file: string | null;
  missing: boolean;
  text: string;
  instruct: string;
  verdict: string | null;
  reasons: string[];
  wer: number | null;
  duration: number | null;
  approved: boolean;
}

export interface VoiceView {
  description: string;
  instruct: string;
  source: string;
  approved: string | null;
  auditions: AuditionView[];
  licence?: { kind: string; text: string } | null;
}

export interface CastRow {
  id: string;
  token: string;
  kind: CastKind;
  name: string;
  needs_sheet: boolean;
  needs_voice: boolean;
  sheet_state: "approved" | "recommended" | "needs_you" | "none";
  voice_state: "approved" | "auditioned" | "none" | "n/a";
  voice_licence?: "noncommercial" | "unknown" | null;
}

export interface CastDetail {
  id: string;
  token: string;
  kind: CastKind;
  name: string;
  description: string;
  sheets: SheetView[];
  pick: Record<string, unknown> | null;
  refs: string[];
  voice: VoiceView | null;
  edit: EditField[];
}

export interface StyleDetail {
  edit: EditField[];
}
export interface SettingsDetail {
  edit: EditField[];
}

// ---- sound / music ----
export type CueKind = "ambience" | "effect" | "music";

export interface CueRow {
  id: string;
  kind: CueKind;
  where: string; // display only (uses en dashes); never parse
  prompt: string;
  state: string;
  picked: string | null;
  note: string | null;
  running: boolean; // a reroll for this cue is queued or running
}

export interface CueTakeView {
  id: string;
  file: string | null;
  missing: boolean;
  outcome: string;
  error: string | null;
  verdict: string | null;
  reasons: string[];
  seconds: number | null;
  picked: boolean;
}

export interface CueList {
  cues: CueRow[];
  notes: string[];
  problems: string[];
}

export interface CueDetail {
  row: CueRow;
  takes: CueTakeView[];
  edit: EditField[];
}

// ---- editing ----
export interface EditField {
  path: string;
  label: string;
  kind: "text" | "textarea" | "number" | "select" | "multiselect" | "map";
  value: unknown;
  options: string[] | null;
  nullable: boolean;
  min: number | null;
  max: number | null;
  help: string | null;
}
export interface EditResponse<D> {
  detail: D;
  changed: string[];
  effects: string[];
  notes: string[];
}

// ---- action responses ----
export interface ActionResult<D> {
  detail: D;
  notes: string[];
}
export interface StoryPickResult {
  detail: BeatDetail;
}

// ---- run pipeline ----
export type StageState = "done" | "ready" | "needs_you" | "blocked" | "off";

export interface StageOption {
  name: string;
  values: string[];
  default: string;
}

export interface StageRow {
  id: string;
  label: string;
  state: StageState;
  skipped: boolean;     // off for now: waiting for something this Mac lacks (a story's sound without Stable Audio)
  detail: string;
  job: string | null;
  job_options: Record<string, string>;
  options: StageOption[];
  approve_job: string | null;
  running: boolean;
  last_job: Job | null;
}

export interface NextStepView {
  stage: string | null;
  label: string | null;
  why: string;
  needs_you: boolean;
  job: string | null;
  job_options: Record<string, string>;
  approve_job: string | null;
}

export type ChainState = "running" | "waiting" | "finished" | "failed" | "stopped" | "stuck";

export interface Chain {
  project: { kind: ProjectKind; name: string };
  state: ChainState;
  started: number;
  step: string | null;
  job_id: string | null;
  last_command: string | null;
  reason: string | null;
  history: { command: string; job_id: string; state: string }[];
  stop_requested: boolean;
}

export interface StagesView {
  stages: StageRow[];
  next: NextStepView;
  chain: Chain | null;
}

// ---- doctor / setup ----
export interface CheckResult {
  id: string;
  group: string;
  label: string;
  status: "ok" | "missing" | "warn" | "skipped";
  message: string;
  fix: string;
  action: "stable-audio" | "voice" | "models" | "ffmpeg" | "gguf-nodes" | "huggingface" | "models-folder" | null;
  action_args: Record<string, unknown>;
  needed_by: string[];
  used_for: string;
  note: string;
}

export interface DoctorView {
  checks: CheckResult[];
  models_dir?: string | null;
  /** The machine doctor only: the projects folder the studio uses when started without --root. */
  projects_dir?: string;
  /** A film's doctor only: what the film models download would fetch, null when they are all there. */
  film_models?: { bytes: number; minutes: number } | null;
}

/** A story's inputs (GET /api/stories/{name}/inputs); editable until the storyboard exists. */
export interface StoryInputValues {
  title: string;
  source: "topic" | "script";
  topic: string | null;
  script: string | null;     // a topic story's written script, null until Write has run
  aspect: "16:9" | "9:16";
  minutes: number;
  style: string;
  music: boolean;
  sound: boolean;
}

export interface StoryInputsView {
  editable: boolean;
  reason: string | null;
  locked_fields: string[];
  lock_reason: string | null;
  values: StoryInputValues;
  version: string;
}

export interface StoryInputsSaved {
  detail: StoryInputsView;
  changed: string[];
  notes: string[];
}

/** A story's YouTube kit as the Publish tab sees it (GET /api/stories/{name}/publish). */
export interface PublishThumb {
  n: number; beat: string; hook: string; side: "left" | "right";
  status: "ok" | "needs_you"; reason: string; cover_status: "ok" | "needs_you"; cover_reason: string;
  /** Why the kit can't be built from this thumbnail's beat (it is gone, or has no chosen picture). */
  problem: string | null;
  image: string | null; cover: string | null;
}

export interface PublishPlanView {
  title: string; alternates: string[]; description: string; tags: string[]; hashtags: string[]; credits: string;
  drafted_from: string;
  thumbnails: { beat: string; hook: string; side: "left" | "right" }[];
}

export interface PublishView {
  exists: boolean;
  plan: PublishPlanView | null;
  limits: { title: number; description: number; tags: number; hashtags: number; hook_chars: number };
  assembled: { title: string; description: string; tags: string } | null;
  assembled_error: string | null;
  description_length: number;
  notes: string[];
  fresh: boolean;
  thumbnails: PublishThumb[];
  pictures: { beat: string; url: string }[];
  checklist: string[];
  folder: string;          // the kit's folder, relative to the story folder
  files: { label: string; path: string; exists: boolean }[];
}

/** The Hugging Face sign-in for Stable Audio (GET/POST /api/setup/huggingface). */
export type HFStatus = "ok" | "no_token" | "bad_token" | "licence";
