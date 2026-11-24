import type { ReactNode } from "react";
import { audioVersion } from "./audioTake";
import type { CueDetail, CueTakeView } from "../types";
import { TakeGrid, type TakeItem } from "./TakeGrid";

function fromCueTake(t: CueTakeView): TakeItem {
  return {
    id: t.id, media: "audio", file: t.file, missing: t.missing, approved: t.picked, outcome: t.outcome,
    error: t.error,
    review: t.verdict ? { verdict: t.verdict, summary: "", problems: t.reasons } : null,
    chips: t.seconds != null ? <span className="chip">{t.seconds.toFixed(1)} s</span> : null,
    version: audioVersion(t.file, t.seconds),
  };
}

/** One sound or music cue: prompt, notes, and its takes as players. Shared by every Sound and Music tab. */
export function CuePanel({
  cue, notes = [], onPick, onReroll, busy, editor, onEdit,
}: {
  cue: CueDetail;
  /** Extra messages, e.g. from the last pick (mistimed, unwatched shots). */
  notes?: string[];
  onPick: (take: string, force?: boolean) => Promise<unknown>;
  onReroll: () => Promise<unknown>;
  busy?: boolean;
  /** The open edit form; replaces the prompt block. */
  editor?: ReactNode;
  /** Shows an Edit button (when no editor is open). */
  onEdit?: () => void;
}) {
  const { row } = cue;
  const shown = [...(row.note ? [row.note] : []), ...notes];
  return (
    <div className="cue-panel">
      <h2>{row.id}</h2>
      {editor ?? (
        <>
          <p className="muted">
            {row.kind} · {row.where}
            {row.state === "stale" && <> <span className="chip warn">stale</span></>}
          </p>
          <p className="cue-prompt">{row.prompt}</p>
          {onEdit && <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit}>Edit</button>}
        </>
      )}
      {shown.length > 0 && (
        <div className="notes" role="status">
          {shown.map((n, i) => <div key={i}>{n}</div>)}
        </div>
      )}
      <TakeGrid
        title="Takes"
        takes={cue.takes.map(fromCueTake)}
        approvedId={row.picked}
        approveLabel="Pick"
        onApprove={onPick}
        onReroll={onReroll}
        busy={busy}
      />
    </div>
  );
}
