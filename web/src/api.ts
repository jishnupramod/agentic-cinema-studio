import type { Chain, DoctorView, HFStatus, Job, ProjectKind } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string, public canForce = false, public data: unknown = null) {
    super(message);
  }
}

// FastAPI validation errors: {"detail": [{loc: [...], msg: "..."}, ...]} -> one readable line.
function describeDetail(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return null;
  const parts = detail.map((d) => {
    if (typeof d === "string") return d;
    if (d && typeof d === "object" && "msg" in d) {
      const loc = Array.isArray((d as { loc?: unknown[] }).loc)
        ? (d as { loc: unknown[] }).loc.filter((x) => x !== "body").join(".")
        : "";
      const msg = String((d as { msg: unknown }).msg);
      return loc ? `${loc}: ${msg}` : msg;
    }
    return JSON.stringify(d);
  });
  return parts.length ? parts.join("; ") : null;
}

let lastActionAt = 0;
/** When this page last sent a change (POST/DELETE); used to tell our own file changes from outside ones. */
export const lastActionTime = () => lastActionAt;

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (method !== "GET") lastActionAt = Date.now();
  const res = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let data: any = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    const message =
      (typeof data?.error === "string" ? data.error : null) ??
      describeDetail(data?.detail) ??
      (res.statusText || `HTTP ${res.status}`);
    throw new ApiError(res.status, message, !!data?.can_force, data);
  }
  return data as T;
}

export const api = {
  get: <T>(p: string) => call<T>("GET", `/api${p}`),
  post: <T>(p: string, b: unknown) => call<T>("POST", `/api${p}`, b),
  put: <T>(p: string, b: unknown) => call<T>("PUT", `/api${p}`, b),
  patch: <T>(p: string, b: unknown) => call<T>("PATCH", `/api${p}`, b),
  del: <T>(p: string) => call<T>("DELETE", `/api${p}`),
  startChain: (kind: ProjectKind, name: string) => startChain(kind, name),
  stopChain: (kind: ProjectKind, name: string) => stopChain(kind, name),
  getChain: (kind: ProjectKind, name: string) => getChain(kind, name),
  log: async (id: string) => {
    const res = await fetch(`/api/jobs/${encodeURIComponent(id)}/log`, { credentials: "same-origin" });
    if (!res.ok) throw new ApiError(res.status, res.statusText || `HTTP ${res.status}`);
    return res.text();
  },
};

/** Shows a file (or opens a folder) of a project in Finder; `path` is relative to the project folder. */
export const revealInFinder = (kind: ProjectKind, name: string, path: string) =>
  api.post<{ path: string }>(`/${kind === "film" ? "films" : "stories"}/${encodeURIComponent(name)}/reveal`, { path });

export const mediaUrl = (path: string | null, version?: string | number | null) =>
  path ? `${path}${version ? `?v=${encodeURIComponent(String(version))}` : ""}` : null;

/** Job kinds and the target keys each one takes (the server validates the ids). */
export interface JobTargets {
  "film.keyframe": { shot: string };
  "film.video": { shot: string };
  "film.review_keyframe": { shot: string };
  "film.review_video": { shot: string };
  "film.dialogue": { shot: string };
  "film.sheets": { token: string };
  "film.audition": { cid: string };
  "film.draft_voice": { cid: string };
  "film.sound": { cue: string };
  "film.preview": Record<string, never>;
  "story.image": { beat: string };
  "story.line": { beat: string; line: number };
  "story.music": { cue: string };
  "story.sound": { cue: string };
  "story.sheets": { cid: string };
  "story.audition": { cid: string };
  "story.revoice": Record<string, never>;
  "story.render_preview": Record<string, never>;
  "story.render": Record<string, never>;
  "story.publish": Record<string, never>;
  "story.thumbnail_redo": { n: string; shape: "thumbnail" | "cover" };
  "story.thumbnail_accept": { n: string; shape: "thumbnail" | "cover" };
}

/** Any job kind is accepted (the stage jobs have no listed targets); the listed ones keep their target types. */
export function submitJob<K extends string>(
  project: { kind: ProjectKind; name: string },
  job: K,
  target: K extends keyof JobTargets ? JobTargets[K] : Record<string, string | number>,
  options?: Record<string, string>,
): Promise<Job> {
  return api.post<Job>("/jobs", options === undefined ? { project, job, target } : { project, job, target, options });
}

const chainPath = (kind: ProjectKind, name: string) =>
  `/${kind === "film" ? "films" : "stories"}/${encodeURIComponent(name)}/chain`;
export const startChain = (kind: ProjectKind, name: string) => api.post<Chain>(chainPath(kind, name), {});
export const stopChain = (kind: ProjectKind, name: string) => api.del<Chain>(chainPath(kind, name));
export const getChain = (kind: ProjectKind, name: string) => api.get<Chain | null>(chainPath(kind, name));

export const getDoctor = (scope?: { kind: ProjectKind; name: string }, fresh = false) =>
  api.get<DoctorView>(
    (scope ? `/${scope.kind === "film" ? "films" : "stories"}/${encodeURIComponent(scope.name)}/doctor` : "/doctor") +
      (fresh ? "?fresh=1" : ""),
  );
export type FolderSettings = { models_dir?: string; projects_dir?: string };
export const putSettings = (body: FolderSettings) => api.put<FolderSettings>("/settings", body);
/** Without confirm the server answers 409 with {error, bytes, minutes}; with it, the three setup jobs. */
export const setupStories = (confirm: boolean) =>
  api.post<{ jobs: Job[]; bytes: number; minutes: number }>("/setup/stories", confirm ? { confirm: true } : {});
export const getHuggingFace = (check = false) =>
  api.get<{ status: HFStatus; licence_url?: string; tokens_url?: string }>(`/setup/huggingface${check ? "?check=1" : ""}`);
/** The token goes only in the request body, never in a URL. */
export const signInHuggingFace = (token: string) => api.post<{ status: HFStatus }>("/setup/huggingface", { token });
export const runSetup = (action: "stable-audio" | "voice" | "models" | "ffmpeg" | "gguf-nodes", body: Record<string, unknown> = {}) =>
  api.post<Job>(`/setup/${action}`, body);
export const createProject = (body: Record<string, unknown>) =>
  api.post<{ kind: ProjectKind; name: string }>("/projects", body);
