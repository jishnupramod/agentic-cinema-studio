import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useEvents } from "../events";
import { elapsed } from "../format";
import type { Job, ProjectKind } from "../types";
import { mergeJob } from "../hooks/usePendingJobs";
import { ErrorBanner } from "./ErrorBanner";

// An older snapshot (a DELETE response, a slow list fetch) never moves a job backwards, e.g. cancelled -> running.
const merge = mergeJob;

const lastLine = (j: Job) => [...j.log_tail].reverse().find((l) => l.trim()) ?? "";

/**
 * The progress a job reports, from the forms the tools actually print: a model download's "fetching 2/5 <file> …"
 * and `acs setup stories`' "Step 2 of 3: …". Only the count is shown (`text`), never the line itself: log lines name
 * files. null when the last log line is neither.
 */
export function progress(j: Job): { value: number; text: string } | null {
  const line = lastLine(j);
  const m = line.match(/^\s*fetching (\d+)\/(\d+) /) ?? line.match(/^\s*Step (\d+) of (\d+):/);
  if (!m) return null;
  const [done, total] = [Number(m[1]), Number(m[2])];
  if (!(total > 0 && done <= total)) return null;
  return { value: done / total, text: `${line.trimStart().startsWith("fetching") ? "download" : "step"} ${done} of ${total}` };
}

/** The job's progress meter; indeterminate (a moving stripe) when the job reports no progress. */
function Meter({ value }: { value: number | null }) {
  if (value == null) {
    return <div className="meter indeterminate" role="progressbar" aria-label="progress"><i /></div>;
  }
  const pct = Math.round(value * 100);
  return (
    <div className="meter" role="progressbar" aria-label="progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
      <i style={{ width: `${pct}%` }} />
    </div>
  );
}

type Scope = { kind: ProjectKind; name: string };

export function LogModal({ job, onClose }: { job: Job; onClose: () => void }) {
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    api.log(job.id).then((t) => live && setText(t), (e) => live && setText(`could not load log: ${e.message}`));
    return () => {
      live = false;
    };
  }, [job.id]);
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal" role="dialog" aria-label="Job log" onClick={(e) => e.stopPropagation()}>
        <header>
          <strong>{job.label}</strong>
          <button onClick={onClose}>Close</button>
        </header>
        <pre>{text ?? "loading…"}</pre>
      </div>
    </div>
  );
}

export function JobsColumn({ project }: { project?: Scope }) {
  const [jobs, setJobs] = useState<Map<string, Job>>(new Map());
  const [all, setAll] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [logFor, setLogFor] = useState<Job | null>(null);
  const [now, setNow] = useState(Date.now());

  const upsert = useCallback((j: Job) => setJobs((m) => merge(m, j)), []);
  const [syncs, setSyncs] = useState(0);

  useEffect(() => {
    let live = true;
    api.get<Job[]>("/jobs").then(
      (list) => live && setJobs((m) => list.reduce(merge, m)),
      (e) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [syncs]);

  useEvents({ job_updated: upsert, reconnected: () => setSyncs((n) => n + 1) });

  const isSetup = (j: Job) => j.project === null;
  const here = (j: Job) => !project || (!!j.project && j.project.kind === project.kind && j.project.name === project.name);
  const visible = [...jobs.values()].filter((j) => all || !project || isSetup(j) || here(j));
  const projectTag = (j: Job) => (j.project ? `${j.project.kind === "film" ? "film" : "story"} ${j.project.name}` : "setup");
  // Project jobs run one at a time, whichever project they belong to; setup jobs have their own lane.
  // Running jobs are always shown, marked when they belong to another project.
  const running = [...jobs.values()].filter((j) => j.state === "running").sort((a, b) => a.created - b.created);
  const queued = visible.filter((j) => j.state === "queued").sort((a, b) => a.created - b.created);
  const recent = visible
    .filter((j) => !["running", "queued"].includes(j.state))
    .sort((a, b) => (b.finished ?? b.created) - (a.finished ?? a.created));

  useEffect(() => {
    if (!running.length) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [running.length]);

  // The DELETE response is not final for a running job (it stays "running" until job_updated says "cancelled").
  const cancel = (j: Job) => api.del<Job>(`/jobs/${encodeURIComponent(j.id)}`).then(upsert, setError);

  return (
    <aside className="jobs" aria-label="Working on">
      <div className="jobs-head">
        <h2>Working on</h2>
        {project && (
          <label className="muted">
            <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> all projects
          </label>
        )}
      </div>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <section aria-label="Running">
        {running.map((j) => (
          <div key={j.id} className="job running">
            <div className="row">
              <span className="label">{j.label}</span>
              <span className="elapsed">{elapsed(j.started, now)}</span>
            </div>
            {!all && !here(j) && <div className="muted">({projectTag(j)})</div>}
            {progress(j) && <div className="logline">{progress(j)!.text}</div>}
            <Meter value={progress(j)?.value ?? null} />
            <button className="linklike" onClick={() => cancel(j)}>Cancel</button>
          </div>
        ))}
        {!running.length && <div className="muted">Nothing running</div>}
      </section>
      <section aria-label="Queued">
        {queued.map((j, i) => (
          <div key={j.id} className="queued">
            <div className="row">
              <span className="q">{i === 0 ? "Next up: " : "Then: "}<span className="label">{j.label}</span></span>
              <button className="linklike" onClick={() => cancel(j)}>Remove</button>
            </div>
            {(() => {
              const ahead = running.find((r) => isSetup(r) === isSetup(j));
              return i === 0 && ahead && <div className="muted">waiting behind {ahead.label} ({projectTag(ahead)})</div>;
            })()}
          </div>
        ))}
      </section>
      <section aria-label="Recent">
        <h3>Finished</h3>
        {recent.map((j) => (
          <div key={j.id} className={`job ${j.state}`}>
            <div className="row">
              {j.state === "done" && <span className="mark ok">✓</span>}
              {j.state === "failed" && <span className="mark bad">✗</span>}
              {j.state === "cancelled" && <span className="mark muted">cancelled</span>}
              <span className="label">{j.label}</span>
              <button className="linklike" onClick={() => setLogFor(j)}>log</button>
            </div>
            {j.state === "failed" && j.error && <div className="err">{j.error}</div>}
          </div>
        ))}
        {!recent.length && <div className="muted">nothing yet</div>}
      </section>
      {logFor && <LogModal job={logFor} onClose={() => setLogFor(null)} />}
    </aside>
  );
}
