import { useState } from "react";
import { Link } from "react-router-dom";
import { startChain, stopChain, submitJob } from "../api";
import { useStages } from "../hooks/useStages";
import { usePendingJobs } from "../hooks/usePendingJobs";
import type { Job, ProjectKind, StagesView } from "../types";
import { ActionButton } from "./ActionButton";
import { LogModal } from "./JobsColumn";

/** Where a stage is reviewed one by one. Anything unlisted falls back to the Run tab. */
const REVIEW_TAB: Record<ProjectKind, Record<string, string>> = {
  film: { keyframes: "shots", videos: "shots", dialogue: "shots", sheets: "cast", voices: "cast", sound: "sound" },
  story: { cast: "cast", voice: "beats", images: "beats", music: "music", sound: "sound" },
};

/**
 * The project's next step, at the bottom of the step sidebar on every tab. Precedence: chain running, needs you,
 * blocked, next, all done. Underneath: why the chain failed or got stuck (with its log), or, muted, why it stopped when
 * you did not stop it. Last comes the primary "Run until it needs me" (Stop while the chain runs), disabled unless the
 * next step can run. Buttons are disabled while the chain runs or this project has a queued/running job of any stage
 * job kind, approve job kind (taken from the stage rows) or story.auto.
 */
export function NextBanner({ kind, name, reloadKey = 0 }: { kind: ProjectKind; name: string; reloadKey?: number }) {
  const { view, error } = useStages(kind, name, reloadKey);
  return <NextStep kind={kind} name={name} view={view} error={error} />;
}

/** The next step for a stages view fetched elsewhere (the step sidebar shares its fetch). */
export function NextStep({ kind, name, view, error }: { kind: ProjectKind; name: string; view: StagesView | null; error: unknown }) {
  const isPending = usePendingJobs(kind, name);
  const [logFor, setLogFor] = useState<Job | null>(null);
  if (!view?.next) return error ? <div className="next-step muted" role="region" aria-label="Next step">next step unavailable</div> : null;

  const { next, chain } = view;
  const base = `/${kind === "film" ? "films" : "stories"}/${encodeURIComponent(name)}`;
  const tabLink = (tab: string) => `${base}/${tab}`;
  const project = { kind, name };
  const chainRunning = chain?.state === "running";
  const jobKinds = new Set<string>(kind === "story" ? ["story.auto"] : []);
  for (const s of Array.isArray(view.stages) ? view.stages : []) {
    if (s.job) jobKinds.add(s.job);
    if (s.approve_job) jobKinds.add(s.approve_job);
  }
  const busy = chainRunning || isPending([...jobKinds]);
  const runnable = !!next.stage && !next.needs_you && !!next.job;
  const logJobId = chain?.job_id ?? chain?.history?.[chain.history.length - 1]?.job_id ?? null;
  const showReason = (chain?.state === "failed" || chain?.state === "stuck") && !!chain.reason;
  const stoppedReason = chain?.state === "stopped" && chain.reason !== "stopped by you" ? chain.reason : null;

  let line;
  let actions = null;
  if (chainRunning) {
    line = chain!.stop_requested ? "Chain running — stopping after this step…" : `Chain running — ${chain!.step ?? "starting"}`;
  } else if (next.stage && next.needs_you) {
    line = `Needs you: ${next.why}`;
    actions = (
      <>
        {next.approve_job && (
          <ActionButton className="btn btn-secondary" disabled={busy} onClick={() => submitJob(project, next.approve_job!, {}, {})}>
            Approve all recommended
          </ActionButton>
        )}
        <Link to={tabLink(REVIEW_TAB[kind][next.stage] ?? "run")}>Review in {REVIEW_TAB[kind][next.stage] ?? "run"}</Link>
        {chain?.state === "waiting" && <span className="muted">the chain is waiting for you — start it again when done</span>}
      </>
    );
  } else if (next.stage && !next.job) {
    line = `Blocked: ${next.label} — ${next.why}`;
    actions = <Link to={tabLink("run")}>Open the Run tab</Link>;
  } else if (next.stage) {
    line = `Next: ${next.label} — ${next.why}`;
    actions = (
      <ActionButton className="btn btn-secondary" disabled={busy} onClick={() => submitJob(project, next.job!, {}, next.job_options)}>
        Run
      </ActionButton>
    );
  } else {
    line = "All done";
    actions = (
      <>
        <Link to={tabLink(kind === "film" ? "preview" : "render")}>{kind === "film" ? "Preview" : "Render"}</Link>
        <span className="muted">files are in the project's export/ folder</span>
      </>
    );
  }

  return (
    <div className="next-step" role="region" aria-label="Next step">
      <span className="next-line">{line}</span>
      <div className="next-actions">
        {actions}
        {kind === "story" && (
          <ActionButton
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => submitJob(project, "story.auto", {}, {})}
            title="decides picks itself; lists what still needs you"
          >
            Auto
          </ActionButton>
        )}
      </div>
      {showReason && (
        <span className="next-reason" role="status">
          {chain!.reason}
          {logJobId && (
            <>
              {" "}
              <button className="linklike" onClick={() => setLogFor({ id: logJobId, label: "Chain job log" } as Job)}>see log</button>
            </>
          )}
        </span>
      )}
      {stoppedReason && <span className="next-reason muted" role="status">{stoppedReason}</span>}
      <div className="run-chain">
        {chainRunning ? (
          <ActionButton className="btn btn-secondary" onClick={() => stopChain(kind, name)} disabled={chain!.stop_requested}>Stop</ActionButton>
        ) : (
          <ActionButton className="btn btn-primary" disabled={busy || !runnable} onClick={() => startChain(kind, name)}>
            Run until it needs me
          </ActionButton>
        )}
      </div>
      {logFor && <LogModal job={logFor} onClose={() => setLogFor(null)} />}
    </div>
  );
}
