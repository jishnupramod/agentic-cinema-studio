import { useRef, useState, type ReactNode } from "react";
import { useKeyboard } from "../hooks/useKeyboard";
import type { ReviewView } from "../types";
import { ActionButton } from "./ActionButton";
import { MediaTake, type MediaKind } from "./MediaTake";

/** One take as the grid shows it; pages adapt their own view models to this. */
export interface TakeItem {
  id: string;
  media: MediaKind;
  file: string | null;
  missing: boolean;
  approved: boolean;
  outcome: string;
  error?: string | null;
  /** Verdict chip with an expandable summary and problems. */
  review?: ReviewView | null;
  /** Extra chips (e.g. WER). */
  chips?: ReactNode;
  /** Cache-buster for the media URL. */
  version?: string | number | null;
  /** Shown under the chips (e.g. the text an audition spoke). */
  detail?: ReactNode;
  /** Highlighted as chosen for something else (e.g. comparing). */
  marked?: boolean;
}

const verdictClass = (v: string) => (v === "pass" ? "ok" : v === "fail" ? "bad" : "warn");

export function TakeGrid({
  title, takes, approvedId, onApprove, onReroll, onReview, busy, approveLabel = "Approve", rerollLabel = "Reroll",
  onOpen, headerExtra, rerollHint, staleNote,
}: {
  title: string;
  takes: TakeItem[];
  approvedId: string | null;
  onApprove: (takeId: string, force?: boolean) => Promise<unknown>;
  onReroll?: () => Promise<unknown>;
  onReview?: () => Promise<unknown>;
  /** A job for this item is running: Reroll and Review wait (approving stays possible). */
  busy?: boolean;
  /** "Pick" for stories. */
  approveLabel?: string;
  /** "Draw more" for sheets, "Audition again" for voices. */
  rerollLabel?: string;
  /** Replaces the large view an image thumbnail opens. */
  onOpen?: (takeId: string) => void;
  /** More buttons in the section header, before Reroll. */
  headerExtra?: ReactNode;
  /** Why Reroll is unavailable (shown beside it). */
  rerollHint?: string;
  /** Why the approved or picked take is out of date; shown on that take as "stale — <reason>". */
  staleNote?: string | null;
}) {
  const root = useRef<HTMLElement>(null);
  const [focused, setFocused] = useState(0);
  const [active, setActive] = useState(false);

  const cards = () => Array.from(root.current?.querySelectorAll<HTMLElement>("[data-testid=take]") ?? []);
  const move = (by: number) => {
    const list = cards();
    const at = Math.max(0, Math.min(list.length - 1, focused + by));
    list[at]?.focus();
  };
  const press = (selector: string) => root.current?.querySelector<HTMLButtonElement>(selector)?.click();
  const takeId = takes[focused]?.id;

  useKeyboard(
    {
      ArrowLeft: { run: (e) => { e.preventDefault(); move(-1); }, label: "previous take" },
      ArrowRight: { run: (e) => { e.preventDefault(); move(1); }, label: "next take" },
      a: { run: () => takeId && press(`[data-take="${CSS.escape(takeId)}"] [data-action=approve]`), label: approveLabel.toLowerCase() + " focused take" },
      r: { run: () => press("[data-action=reroll]"), label: "reroll section" },
    },
    active,
  );

  return (
    <section
      ref={root}
      className="take-grid"
      onFocus={() => setActive(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setActive(false);
      }}
    >
      <header className="section-head">
        <h3>{title}</h3>
        {headerExtra}
        {onReroll && rerollHint && <span className="muted">{rerollHint}</span>}
        {onReroll && (
          <ActionButton className="btn btn-secondary btn-sm" onClick={onReroll} disabled={busy} data-action="reroll">{rerollLabel}</ActionButton>
        )}
        {onReview && <ActionButton className="btn btn-secondary btn-sm" onClick={onReview} disabled={busy}>Review</ActionButton>}
      </header>
      {takes.length === 0 ? (
        <p className="muted">No takes yet.</p>
      ) : (
        <div className="takes">
          {takes.map((t, i) => {
            const isApproved = t.approved || t.id === approvedId;
            return (
              <MediaTake
                key={t.id}
                kind={t.media}
                url={t.file}
                version={t.version}
                label={t.id}
                selected={(i === focused && active) || !!t.marked}
                onOpen={onOpen ? () => onOpen(t.id) : undefined}
                onFocus={() => setFocused(i)}
                chips={
                  <>
                    {isApproved && <span className="chip ok">✓ approved</span>}
                    {t.review && <span className={"chip " + verdictClass(t.review.verdict)}>{t.review.verdict}</span>}
                    {t.chips}
                    {t.missing && <span className="chip warn">missing</span>}
                    {t.outcome === "failed" && <span className="chip bad">failed</span>}
                  </>
                }
              >
                {t.detail}
                {isApproved && staleNote && <p className="stale-note">stale — {staleNote}</p>}
                {t.outcome === "failed" && t.error && <p className="take-error">{t.error}</p>}
                {t.review && (t.review.summary || t.review.problems.length > 0) && (
                  <details className="review">
                    <summary>review</summary>
                    {t.review.summary && <p>{t.review.summary}</p>}
                    {t.review.problems.length > 0 && (
                      <ul>
                        {t.review.problems.map((p, k) => <li key={k}>{p}</li>)}
                      </ul>
                    )}
                  </details>
                )}
                {!isApproved && t.outcome === "ok" && !t.missing && (
                  <ActionButton
                    className="btn btn-primary btn-sm"
                    onClick={() => onApprove(t.id, undefined)}
                    onForce={() => onApprove(t.id, true)}
                    forceLabel={`${approveLabel} anyway`}
                    data-action="approve"
                  >
                    {approveLabel}
                  </ActionButton>
                )}
              </MediaTake>
            );
          })}
        </div>
      )}
    </section>
  );
}
