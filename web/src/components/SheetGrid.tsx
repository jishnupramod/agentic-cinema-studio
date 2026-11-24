import { useState } from "react";
import { mediaUrl } from "../api";
import type { CastDetail, SheetView } from "../types";
import { Lightbox } from "./Lightbox";
import { TakeGrid, type TakeItem } from "./TakeGrid";

const statusText = (s: string) => s.replace(/_/g, " ");

/**
 * A cast member's reference-sheet candidates: the brain's pick and reason, the approved one marked, a large view on
 * click, and "Compare" to choose two and see them side by side.
 */
export function SheetGrid({
  sheets, pick, onApprove, onDrawMore, busy,
}: {
  sheets: SheetView[];
  pick: CastDetail["pick"];
  onApprove: (take: string, force?: boolean) => Promise<unknown>;
  onDrawMore: () => Promise<unknown>;
  /** A sheet job for this member is already queued or running. */
  busy?: boolean;
}) {
  const [comparing, setComparing] = useState(false);
  const [chosen, setChosen] = useState<string[]>([]);
  const [viewing, setViewing] = useState<string[] | null>(null);

  const status = typeof pick?.status === "string" ? pick.status : null;
  const pickTake = typeof pick?.take_id === "string" ? pick.take_id : null;
  const reason = typeof pick?.reason === "string" ? pick.reason : "";
  const rewrite = typeof pick?.description_rewrite === "string" ? pick.description_rewrite : "";

  const items: TakeItem[] = sheets.map((s) => ({
    id: s.id, media: "image", file: s.file, missing: s.missing, approved: s.approved, outcome: s.outcome,
    error: s.error, version: s.created, marked: chosen.includes(s.id),
    chips: pickTake === s.id ? (
      <span className={"chip " + (status === "recommended" ? "ok" : "warn")}>{status === "recommended" ? "recommended" : "brain's pick"}</span>
    ) : null,
  }));

  const open = (id: string) => {
    if (!comparing) return setViewing([id]);
    const next = chosen.includes(id) ? chosen.filter((c) => c !== id) : [...chosen, id].slice(-2);
    setChosen(next);
    if (next.length === 2) setViewing(next);
  };
  const toggleCompare = () => {
    setComparing(!comparing);
    setChosen([]);
  };
  const closeView = () => {
    setViewing(null);
    if (comparing) setChosen([]);
  };
  const shown = (viewing ?? [])
    .map((id) => sheets.find((s) => s.id === id))
    .filter((s): s is SheetView => !!s && !!mediaUrl(s.file, s.created))
    .map((s) => ({ url: mediaUrl(s.file, s.created)!, label: s.id }));

  return (
    <>
      {status && (
        <div className={"recommendation " + status} data-testid="recommendation">
          <strong>{statusText(status)}</strong> — {reason || "no reason given"}
          {rewrite && <p>Suggested description: {rewrite}</p>}
        </div>
      )}
      <TakeGrid
        title="Reference sheets"
        takes={items}
        approvedId={null}
        onApprove={onApprove}
        onReroll={onDrawMore}
        busy={busy}
        rerollLabel="Draw more"
        onOpen={open}
        headerExtra={
          <button className="btn btn-secondary btn-sm" aria-pressed={comparing} onClick={toggleCompare}>
            {comparing ? (chosen.length === 1 ? "Compare: pick one more" : "Compare: pick two") : "Compare"}
          </button>
        }
      />
      {shown.length > 0 && <Lightbox images={shown} onClose={closeView} />}
    </>
  );
}
