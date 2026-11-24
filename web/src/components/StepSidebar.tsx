import { Fragment } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useDoctor } from "../hooks/useDoctor";
import { useKeyboard } from "../hooks/useKeyboard";
import { useStages } from "../hooks/useStages";
import { useStoryInputs } from "../hooks/useStoryInputs";
import type { ProjectKind } from "../types";
import { NextStep } from "./NextBanner";
import { StageRowItem, stageMark, stageNeeds } from "./StageRowItem";

const enc = encodeURIComponent;

/**
 * The project's steps, on every tab: one row per stage linking to it on the Run tab, with what each still needs from
 * Setup, then the next step and "Run until it needs me" at the bottom. On the Run tab the open stage is marked and
 * ↑/↓ move between stages.
 */
export function StepSidebar({ kind, name, tab, item, reloadKey }: {
  kind: ProjectKind; name: string; tab: string; item: string | undefined; reloadKey: number;
}) {
  const navigate = useNavigate();
  const { view, error } = useStages(kind, name, reloadKey);
  const { checks } = useDoctor(kind, name);
  const inputs = useStoryInputs(name, kind === "story", reloadKey);
  const stages = Array.isArray(view?.stages) ? view.stages : [];
  const base = `/${kind === "film" ? "films" : "stories"}/${enc(name)}`;
  const onRun = tab === "run";
  const selectedId = onRun ? (item ?? view?.next?.stage ?? stages[0]?.id) : undefined;

  const step = (by: number) => {
    if (!stages.length) return;
    const at = stages.findIndex((s) => s.id === selectedId);
    const next = at < 0 ? (by > 0 ? 0 : stages.length - 1) : Math.max(0, Math.min(stages.length - 1, at + by));
    navigate(`${base}/run/${enc(stages[next].id)}`);
  };
  useKeyboard({
    ArrowUp: { run: (e) => { e.preventDefault(); step(-1); }, label: "previous stage" },
    ArrowDown: { run: (e) => { e.preventDefault(); step(1); }, label: "next stage" },
  }, onRun);

  return (
    <nav className="steps" aria-label="Steps">
      <h2>Steps</h2>
      {kind === "story" && (
        <Link className={"step inputs" + (selectedId === "inputs" ? " selected" : "")} to={`${base}/run/inputs`}
          aria-current={selectedId === "inputs" ? "step" : undefined}>
          <span className="step-label">Inputs</span>
          <span className="step-mark">{inputs.view ? (inputs.view.editable ? "editable" : "locked") : ""}</span>
        </Link>
      )}
      {stages.map((r) => {
        const selected = r.id === selectedId;
        return (
          <Fragment key={r.id}>
            <Link className={`step ${stageMark(r).cls}` + (selected ? " selected" : "")} to={`${base}/run/${enc(r.id)}`}
              aria-current={selected ? "step" : undefined}>
              <StageRowItem row={r} needs={stageNeeds(r.id, r.state, checks, r.skipped)} />
            </Link>
            {/* a link of its own, beside the row: rows are links, and links don't nest */}
            {r.skipped && <Link className="step-setup" to={`/setup?${kind}=${enc(name)}`}>Set up {r.label.toLowerCase()}</Link>}
          </Fragment>
        );
      })}
      <NextStep kind={kind} name={name} view={view} error={error} />
    </nav>
  );
}
