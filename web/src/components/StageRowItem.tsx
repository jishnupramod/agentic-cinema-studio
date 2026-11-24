import type { CheckResult, StageRow, StageState } from "../types";

/**
 * The chip class and text for a stage row: a running job outranks the stage's own state, and so does a failed last
 * job unless the stage is done (one failed approve job is the last job of several stages).
 */
export function stageChip(r: StageRow): { cls: string; text: string } {
  if (r.running) return { cls: "run", text: "running" };
  if (r.last_job?.state === "failed" && r.state !== "done") return { cls: "bad", text: "failed" };
  if (r.skipped) return { cls: "muted", text: "skipped" };
  switch (r.state) {
    case "done": return { cls: "ok", text: "done" };
    case "needs_you": return { cls: "warn", text: "needs you" };
    case "ready": return { cls: "", text: "ready" };
    case "blocked": return { cls: "muted", text: "blocked" };
    default: return { cls: "muted", text: "off" };
  }
}

/**
 * How many items a needs-you stage is waiting on, read from its detail line: "4 shots to approve", "2 need you", or
 * the names after "approve …:" ("approve a take for: c1, c2"; "approve or redo: a; b"). null when it doesn't say.
 */
export function waitingCount(detail: string): number | null {
  const n = detail.match(/\b(\d+) (?!recommended\b)(?:[a-z]+ )?(?:to approve|need you)\b/);
  if (n) return Number(n[1]);
  const list = detail.match(/\bapprove( or redo| [a-z ]+)?: ([^·\n]+)/);
  if (!list) return null;
  const names = list[2].split(list[1] === " or redo" ? ";" : ",").filter((x) => x.trim());
  return names.length || null;
}

/**
 * The step sidebar's class and right-hand mark for a stage: done ✓, needs you ("N for you"), running ("making…"),
 * failed, ready (ink), blocked or off (greyed). Running and a failed last job outrank the state, as in `stageChip`.
 */
export function stageMark(r: StageRow): { cls: string; mark: string } {
  if (r.running) return { cls: "run", mark: "making…" };
  if (r.last_job?.state === "failed" && r.state !== "done") return { cls: "failed", mark: "failed" };
  if (r.skipped) return { cls: "later skipped", mark: "skipped" };
  switch (r.state) {
    case "done": return { cls: "done", mark: "✓" };
    case "needs_you": {
      const n = waitingCount(r.detail);
      return { cls: "need", mark: n ? `${n} for you` : "for you" };
    }
    case "ready": return { cls: "ready", mark: "" };
    case "blocked": return { cls: "later", mark: "" };
    default: return { cls: "later", mark: "off" };
  }
}

/** The failed checks a stage still needs: none once it is done or switched off (a skipped stage still needs them). */
export function stageNeeds(stageId: string, state: StageState, checks: CheckResult[] | null, skipped = false): CheckResult[] {
  if (!checks || state === "done" || (state === "off" && !skipped)) return [];
  return checks.filter((c) => c.status === "missing" && c.needed_by.includes(stageId));
}

/** "Needs A, B. Fix in Setup"; VoiceStudio alone adds its message (which names the projects using it). */
export function needsLine(needs: CheckResult[]): string {
  if (!needs.length) return "";
  const line = `Needs ${needs.map((c) => c.label).join(", ")}. Fix in Setup`;
  return needs.length === 1 && needs[0].id === "voicestudio" && needs[0].message ? `${line} — ${needs[0].message}` : line;
}

/** The inside of one step row in the sidebar: label, mark, and what it still needs from Setup underneath (a skipped
 * row has its own Setup link next to it instead). */
export function StageRowItem({ row, needs = [] }: { row: StageRow; needs?: CheckResult[] }) {
  const { mark } = stageMark(row);
  return (
    <>
      <span className="step-label">{row.label}</span>
      <span className="step-mark">{mark}</span>
      {needs.length > 0 && !row.skipped && <span className="step-needs">{needsLine(needs)}</span>}
    </>
  );
}
