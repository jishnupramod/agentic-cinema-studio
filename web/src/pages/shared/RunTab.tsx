import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ErrorBanner } from "../../components/ErrorBanner";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { StageInspector } from "../../components/StageInspector";
import { stageNeeds } from "../../components/StageRowItem";
import { StoryInputsPanel } from "../../components/StoryInputsPanel";
import { useDoctor } from "../../hooks/useDoctor";
import { useKeyboard } from "../../hooks/useKeyboard";
import { useStages } from "../../hooks/useStages";
import { useStoryInputs } from "../../hooks/useStoryInputs";
import { runSetup, submitJob } from "../../api";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { StageRow } from "../../types";

const enc = encodeURIComponent;

/** The open stage (chosen in the step sidebar): what it does, its options and a Run button; or a story's inputs. */
export function RunTab({ kind, name, item, reloadKey }: TabContext) {
  const { view, reload, error } = useStages(kind, name, reloadKey);
  const { checks, filmModels, recheck } = useDoctor(kind, name);
  const [, refresh] = useProjectRefresh(kind, name);
  const inputs = useStoryInputs(name, kind === "story", reloadKey);
  const showInputs = kind === "story" && item === "inputs";
  const chainRunning = view?.chain?.state === "running";
  const stages = view?.stages ?? [];
  const setupHref = `/setup?${kind}=${enc(name)}`;
  const needsBy = (r: StageRow) => stageNeeds(r.id, r.state, checks, r.skipped);
  const missingIds = new Set(stages.flatMap((r) => needsBy(r).map((c) => c.id)));
  const selectedId = item ?? view?.next.stage ?? stages[0]?.id;
  const row: StageRow | undefined = stages.find((s) => s.id === selectedId);

  // The film models download: "working" from the click until the doctor answers again (the job ended).
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState<unknown>(null);
  useEffect(() => { setFetching(false); }, [filmModels]);
  const downloadFilmModels = async () => {
    setFetchError(null);
    try {
      await runSetup("models", { films: true });
      setFetching(true);
    } catch (e) {
      setFetchError(e);
    }
  };

  const [dismissed, setDismissed] = useState(false);
  useEffect(() => { if (error) setDismissed(false); }, [error]);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [runError, setRunError] = useState<unknown>(null);
  const submitting = useRef(false);
  useEffect(() => { setChosen({}); setRunError(null); }, [kind, name, selectedId]);

  const canRun = !!row && !!row.job && !row.running && !chainRunning;
  // The one Run action, used by the button and by Enter: the chosen options, one error display, no double submit.
  const run = async () => {
    if (!row || !canRun || submitting.current) return;
    submitting.current = true;
    setRunError(null);
    try {
      const options = Object.fromEntries(row.options.map((o) => [o.name, chosen[o.name] ?? o.default]));
      await submitJob({ kind, name }, row.job!, {}, { ...row.job_options, ...options });
      refresh();
      reload();
    } catch (e) {
      setRunError(e);
    } finally {
      submitting.current = false;
    }
  };
  useKeyboard({
    Enter: {
      run: (e) => {
        // On a button or link Enter already activates it; running here too would submit twice.
        if (e.target instanceof HTMLElement && e.target.closest("button, a")) return;
        if (!canRun) return;
        e.preventDefault();
        void run();
      },
      label: "run stage",
    },
  });

  const panel = showInputs ? (
    inputs.view ? (
      <StoryInputsPanel key={name} name={name} view={inputs.view}
        onSaved={() => { inputs.reload(); refresh(); reload(); }} />
    ) : inputs.error ? (
      <ErrorBanner error={inputs.error} onDismiss={inputs.reload} />
    ) : (
      <span className="slot-empty">loading…</span>
    )
  ) : row ? (
    <StageInspector kind={kind} name={name} row={row} chainRunning={chainRunning} chosen={chosen}
      onChoose={(o, v) => setChosen((c) => ({ ...c, [o]: v }))} canRun={canRun} runError={runError} onRun={() => void run()} onChanged={() => { refresh(); reload(); }} />
  ) : (
    <span className="slot-empty">{view ? "no stage selected" : "loading…"}</span>
  );

  // The steps themselves are in the frame's sidebar; this tab is the open stage and what the project still lacks.
  return (
    <TabSlots
      list={null}
      inspector={
        <>
          <ErrorBanner error={dismissed ? null : error} onDismiss={() => setDismissed(true)} />
          {kind === "film" && filmModels && (
            <div className="setup-banner" role="status">
              This film needs the film models ({(filmModels.bytes / 1e9).toFixed(1)} GB, about {filmModels.minutes}
              {filmModels.minutes === 1 ? " minute" : " minutes"} on a fast connection).{" "}
              {fetching ? <span className="muted">downloading — see Working on</span>
                : <button className="linklike" onClick={() => void downloadFilmModels()}>Download</button>}
            </div>
          )}
          <ErrorBanner error={fetchError} onDismiss={() => setFetchError(null)} />
          {missingIds.size > 0 && (
            <div className="setup-banner" role="status">
              {missingIds.size === 1 ? "1 thing this project needs is missing" : `${missingIds.size} things this project needs are missing`}
              {" — "}<Link to={setupHref}>Open Setup</Link>{" · "}
              <button className="linklike" onClick={recheck}>Re-check setup</button>
            </div>
          )}
          {panel}
        </>
      }
    />
  );
}
