import { ApiError } from "../api";

// The storyboard's rules for a story made from a script (storykit PACE_WORDS["normal"] and the writer's 150 words a
// minute); new stories use the normal pace.
const PACE_LIMIT = 30;
const WORDS_PER_MINUTE = 150;

export type ScriptProblem = { line: number; message: string };
export type ScriptProblems = { list: ScriptProblem[]; more: number };

/** The script check's problem list from a 422 answer, or null when the answer has none. */
export function scriptProblemsOf(err: unknown): ScriptProblems | null {
  if (!(err instanceof ApiError) || err.status !== 422) return null;
  const data = err.data as { script_problems?: ScriptProblem[]; more?: number } | null;
  return Array.isArray(data?.script_problems) ? { list: data!.script_problems!, more: data!.more ?? 0 } : null;
}

export function ScriptFormatHelp({ minutes }: { minutes: string }) {
  const m = Number(minutes);
  const target = m > 0 ? Math.round(m * WORDS_PER_MINUTE) : null;
  return (
    <details className="format-help">
      <summary>Script format</summary>
      <ul>
        <li><code># Title</code> on the first line (one # heading only); optional <code>_Subtitle_</code> on the next line.</li>
        <li><code>## Chapter name</code> for chapter cards, only for stories over about 3 minutes. No <code>###</code>.</li>
        <li><code>[1945 — Berlin]</code> alone on a line is a date/place caption; narration must follow it.</li>
        <li><code>&gt; **Term**</code> then <code>&gt; explanation</code> is a key-term card (shown, not spoken).</li>
        <li><code>NAME: words</code> (name in capitals) is a character line. Never write <code>NARRATOR:</code>.</li>
        <li>Every other paragraph is read aloud: no notes, bylines, timecodes, bullet lists or “Frames”/“Narrator”
          labels. Notes can go inside <code>&lt;!-- HTML comments --&gt;</code>.</li>
        <li>Short sentences, at most 20 words; a picture holding several sentences carries at most {PACE_LIMIT} spoken
          words. End each sentence with . ! or ? and start the next with a capital.</li>
        <li>No parentheses, symbols or emphasis in narration; write numbers as they are said.</li>
        <li>Length: about {WORDS_PER_MINUTE} spoken words a minute{target !== null ? ` — about ${target} words for ${m} minutes` : ""}.</li>
        <li>Pronunciations go on the Cast tab (Style &amp; words), not in the script.</li>
      </ul>
    </details>
  );
}

/** The script check's problems by line, with a button that sends the script anyway. */
export function ScriptProblemList({ problems, busy, forceLabel, onForce }: {
  problems: ScriptProblems; busy: boolean; forceLabel: string; onForce: () => void;
}) {
  return (
    <section className="script-problems" aria-label="Script problems">
      <ul>
        {problems.list.map((p, i) => (
          <li key={i}>line {p.line}: {p.message}</li>
        ))}
      </ul>
      {problems.more > 0 && <div className="muted">…and {problems.more} more</div>}
      <button type="button" disabled={busy} onClick={onForce}>
        {forceLabel}
      </button>
    </section>
  );
}
