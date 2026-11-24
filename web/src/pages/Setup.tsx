import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, getDoctor, getHuggingFace, putSettings, runSetup, signInHuggingFace, type FolderSettings } from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import { GetEverything, needsSignIn } from "../components/GetEverything";
import { JobsColumn } from "../components/JobsColumn";
import { StudioBar } from "../components/StudioBar";
import { useEvents } from "../events";
import type { CheckResult, DoctorView, HFStatus, Job, ProjectKind } from "../types";

const GROUPS = ["Machine", "Tools", "Pictures & video", "Voice", "Sound", "Settings"];
const MARKS: Record<string, [string, string]> = {
  ok: ["✓", "ok"],
  missing: ["✗", "bad"],
  warn: ["!", "warn"],
  skipped: ["–", "muted"],
};

type Scope = { kind: ProjectKind; name: string } | undefined;

const HF_TEXT: Record<HFStatus, string> = {
  ok: "Signed in and the licence is accepted — Stable Audio is ready.",
  no_token: "Not signed in yet.",
  bad_token: "Hugging Face didn't accept that token — make a new read token and paste it again.",
  licence: "Accept the licence first, then press Check again.",
};

/** The Stable Audio sign-in: accept the licence on huggingface.co, paste a token, see what Hugging Face says. The
 * token is read from the box only when sending, goes only in the request body, and the box is cleared after. The
 * links come from the doctor's row, else from the sign-in status (the server keeps the one copy of each). */
function HuggingFaceSignIn({ licenceUrl, tokensUrl, onChanged }: {
  licenceUrl?: string; tokensUrl?: string; onChanged: () => void;
}) {
  const box = useRef<HTMLInputElement>(null);
  const [status, setStatus] = useState<HFStatus | null>(null);
  const [links, setLinks] = useState<{ licence_url?: string; tokens_url?: string }>({});
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const licence = licenceUrl ?? links.licence_url;
  const tokens = tokensUrl ?? links.tokens_url;

  useEffect(() => {
    let live = true;
    getHuggingFace().then((r) => {
      if (!live) return;
      setStatus(r.status);
      setLinks({ licence_url: r.licence_url, tokens_url: r.tokens_url });
    }, () => {});
    return () => {
      live = false;
    };
  }, []);

  const answer = (s: HFStatus) => {
    setStatus(s);
    setProblem("");
    if (s === "ok" || s === "licence") onChanged();     // the server dropped its doctor cache for these two
  };
  const fail = (e: unknown) => setProblem(e instanceof Error ? e.message : String(e));

  const save = async (e: FormEvent) => {
    e.preventDefault();
    const input = box.current;
    if (!input) return;
    if (!input.value.trim()) {
      setProblem("Paste the token first.");
      return;
    }
    setBusy(true);
    try {
      answer((await signInHuggingFace(input.value)).status);
    } catch (err) {
      fail(err);
    } finally {
      input.value = "";
      setBusy(false);
    }
  };

  const recheck = async () => {
    setBusy(true);
    try {
      answer((await getHuggingFace(true)).status);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <fieldset className="hf-sign-in" aria-label="Hugging Face sign-in">
      <ol>
        <li>
          {licence ? <a href={licence} target="_blank" rel="noreferrer">Accept the licence</a> : "Accept the licence"} on the Stable Audio model page
          (a free Hugging Face account; once).
        </li>
        <li>
          <form onSubmit={save} className="hf-token">
            <label>
              Hugging Face token
              <input ref={box} type="password" autoComplete="new-password" spellCheck={false} placeholder="hf_…" />
            </label>
            <button type="submit" className="btn btn-primary" disabled={busy}>Save and check</button>
          </form>
          <div className="muted">
            A read token from {tokens ? <a href={tokens} target="_blank" rel="noreferrer">your Hugging Face tokens</a>
              : "your Hugging Face tokens"}. It is
            kept by Hugging Face's own sign-in on this Mac, not by the studio.
          </div>
        </li>
        <li>
          {problem ? (
            <span className="field-error" role="alert">{problem}</span>
          ) : (
            <span role="status" className={status === "ok" ? "hf-ok" : status ? "hf-need" : "muted"}>
              {status ? HF_TEXT[status] : "Checking…"}
            </span>
          )}
          {status === "licence" && (
            <button type="button" className="btn btn-secondary" onClick={recheck} disabled={busy}>Check again</button>
          )}
        </li>
      </ol>
    </fieldset>
  );
}

export default function Setup() {
  const [params] = useSearchParams();
  const film = params.get("film");
  const story = params.get("story");
  const scope: Scope = film ? { kind: "film", name: film } : story ? { kind: "story", name: story } : undefined;
  const scopeKind = scope?.kind;
  const scopeName = scope?.name;

  const [view, setView] = useState<DoctorView | null>(null);
  const [modelsDir, setModelsDir] = useState<string | null | undefined>(undefined);
  const [projectsDir, setProjectsDir] = useState<string | undefined>(undefined);
  const [signingIn, setSigningIn] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // Rows with a fix under way, keyed by check id; jobRows remembers which row each setup job belongs to.
  const [working, setWorking] = useState<Set<string>>(new Set());
  const jobRows = useRef(new Map<string, string>());
  const [folder, setFolder] = useState<FolderSettings>({});
  const [folderError, setFolderError] = useState<FolderSettings>({});

  const load = useCallback(
    async (fresh: boolean) => {
      const s: Scope = scopeKind && scopeName ? { kind: scopeKind, name: scopeName } : undefined;
      try {
        const v = await getDoctor(s, fresh);
        setView(v);
        if (s) {
          const machine = await getDoctor(undefined, fresh);
          setModelsDir(machine.models_dir ?? null);
          setProjectsDir(machine.projects_dir);
        } else {
          setModelsDir(v.models_dir ?? null);
          setProjectsDir(v.projects_dir);
        }
        setError(null);
      } catch (e) {
        setError(e);
      }
    },
    [scopeKind, scopeName],
  );

  useEffect(() => {
    load(false);
  }, [load]);

  useEvents({
    job_updated: (j: Job) => {
      if (j.project === null && ["done", "failed", "cancelled"].includes(j.state)) {
        const rowId = jobRows.current.get(j.id) ?? j.kind.replace(/^setup\./, "");
        jobRows.current.delete(j.id);
        setWorking((w) => {
          const n = new Set(w);
          n.delete(rowId);
          return n;
        });
        load(true);
      }
    },
  });

  const save = async (key: keyof FolderSettings) => {
    setFolderError({});
    try {
      await putSettings({ [key]: folder[key] ?? "" });
      setFolder((f) => ({ ...f, [key]: "" }));
      await load(true);
    } catch (e) {
      const fields = e instanceof ApiError ? (e.data as { fields?: FolderSettings } | null)?.fields : undefined;
      if (fields?.[key]) setFolderError({ [key]: fields[key] });
      else setError(e);
    }
  };

  const useFolder = async (dir: string) => {
    try {
      await putSettings({ models_dir: dir });
      await load(true);
    } catch (e) {
      setError(e);
    }
  };

  const act = async (c: CheckResult) => {
    const a = c.action;
    if (!a || a === "huggingface" || a === "models-folder") return;
    const args = c.action_args as { templates?: string[]; bytes?: number; files?: number; dir?: string };
    const project = scope ? { project: scope } : {};
    let body: Record<string, unknown> = {};
    let ask = "";
    if (a === "models") {
      ask = `Download ≈ ${((args.bytes ?? 0) / 1e9).toFixed(1)} GB into ${modelsDir}?`;
      body = { templates: args.templates, ...project };
    } else if (a === "stable-audio") {
      ask = `Install Stable Audio into ${args.dir}? (git clone + uv sync)`;
      body = project;
    } else if (a === "voice") {
      ask = `Install the voice runtime into ${args.dir}? (uv venv + mlx-audio, then ≈ 10 GB of models)`;
      body = project;
    } else if (a === "gguf-nodes") {
      ask = `Install the ComfyUI-GGUF nodes into ${args.dir}? (then restart Comfy Desktop)`;
      body = { dir: args.dir };
    } else {
      ask = "Run brew install ffmpeg?";
    }
    if (!window.confirm(ask)) return;
    try {
      const job = await runSetup(a, body);
      const rowId = a === "models" ? c.id : a;
      if (job?.id) jobRows.current.set(job.id, rowId);
      setWorking((w) => new Set(w).add(rowId));
      setError(null);
    } catch (e) {
      setError(e);
    }
  };

  const button = (c: CheckResult) => {
    if (!c.action) return null;
    if (working.has(c.action === "models" ? c.id : c.action)) return <span className="muted">under way — see Working on</span>;
    if (c.action === "huggingface") {
      return (
        <button className="btn btn-secondary" aria-expanded={signingIn} onClick={() => setSigningIn((o) => !o)}>
          Sign in to Hugging Face
        </button>
      );
    }
    if (c.action === "models-folder") {
      const dir = String((c.action_args as { dir?: string }).dir ?? "");
      return dir ? <button className="btn btn-secondary" onClick={() => void useFolder(dir)}>Use {dir}</button> : null;
    }
    const args = c.action_args as { bytes?: number; files?: number };
    if (c.action === "models") {
      const n = args.files ?? 0;
      const label = `Download ${n} file${n === 1 ? "" : "s"} (≈ ${((args.bytes ?? 0) / 1e9).toFixed(1)} GB)`;
      const noFolder = !modelsDir;
      return (
        <span>
          <button className="btn btn-secondary" onClick={() => act(c)} disabled={noFolder}>{label}</button>
          {noFolder && <div className="muted">set the models folder first</div>}
        </span>
      );
    }
    const label = c.action === "stable-audio" ? "Install Stable Audio"
      : c.action === "voice" ? "Install the voice runtime" : c.action === "ffmpeg" ? "Install with Homebrew"
      : c.action === "gguf-nodes" ? "Install the GGUF nodes" : null;
    if (!label) return null;
    return <button className="btn btn-secondary" onClick={() => act(c)}>{label}</button>;
  };

  const folderField = (key: keyof FolderSettings, label: string, current: string | null | undefined, hint: string) => (
    <fieldset className="folder-field" aria-label={label}>
      <label>
        {label}
        <input value={folder[key] ?? ""} onChange={(e) => setFolder((f) => ({ ...f, [key]: e.target.value }))}
               placeholder="Type a folder path to change it" />
      </label>
      <button className="btn btn-secondary" onClick={() => save(key)} disabled={!folder[key]?.trim()}>Save</button>
      <div className="folder-now">
        {current ? <span className="muted">{current}</span> : <span className="field-error">not set</span>}
        <span className="muted"> · {hint}</span>
      </div>
      {folderError[key] && <div className="field-error" role="alert">{folderError[key]}</div>}
    </fieldset>
  );

  const checks = view?.checks ?? [];
  return (
    <div className="page">
      <StudioBar crumb={scope ? `Setup / ${scope.name}` : "Setup"} setup={false} />
      <div className="page-grid">
        <main className="page-body setup-page">
          <div className="row-head">
            <h1>{scope ? `Setup · ${scope.name}` : "Setup"}</h1>
            <button className="btn btn-secondary" onClick={() => load(true)}>Re-check all</button>
          </div>
          <ErrorBanner error={error} onDismiss={() => setError(null)} />
          {!scope && (
            <section className="get-everything sheet" aria-label="Get everything for stories">
              <p>The story models, the voice runtime and Stable Audio, in one go: set the models folder below first.</p>
              <GetEverything signIn={needsSignIn(view?.checks)} onSetup />
            </section>
          )}
          {!scope && (
            <section className="folders sheet" aria-label="Folders">
              {folderField("projects_dir", "Projects folder", projectsDir, "your stories and films; used from the next start")}
              {folderField("models_dir", "Models folder", modelsDir, "ComfyUI's models folder")}
            </section>
          )}
          {scope && folderField("models_dir", "Models folder", modelsDir, "ComfyUI's models folder")}
          {GROUPS.map((g) => {
            const rows = checks.filter((c) => c.group === g);
            if (!rows.length) return null;
            return (
              <section key={g} aria-label={g} className="check-group">
                <h2>{g}</h2>
                <div className="sheet check-sheet">
                  {rows.map((c) => {
                    const [mark, cls] = MARKS[c.status] ?? MARKS.skipped;
                    const args = c.action_args as { licence_url?: string; tokens_url?: string };
                    return (
                      <div key={c.id} className={"check-row" + (c.status === "missing" ? " missing" : "")}>
                        <span className={`mark ${cls}`}>{mark}</span>
                        <span className="label">{c.label}</span>
                        <div className="detail">
                          {c.message && <div>{c.message}</div>}
                          {c.status !== "ok" && c.fix && <div className="fix">{c.fix}</div>}
                          {c.note && <div className="muted">{c.note}</div>}
                          {!scope && c.used_for && <div className="muted">{c.used_for}</div>}
                        </div>
                        <div className="act">{button(c)}</div>
                        {c.action === "huggingface" && signingIn && (
                          <div className="expand">
                            <HuggingFaceSignIn licenceUrl={args.licence_url} tokensUrl={args.tokens_url}
                              onChanged={() => load(true)} />
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </section>
            );
          })}
        </main>
        <JobsColumn />
      </div>
    </div>
  );
}
