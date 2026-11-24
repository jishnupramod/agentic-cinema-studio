import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { submitJob } from "../api";
import { relativeTime } from "../format";
import type { ProjectKind, StageRow } from "../types";
import { ActionButton } from "./ActionButton";
import { LogModal } from "./JobsColumn";
import { stageChip } from "./StageRowItem";

/** What each stage does and which services it uses. None of them approves anything by itself. */
export const STAGE_INFO: Record<ProjectKind, Record<string, { about: string; services: string[] }>> = {
  film: {
    breakdown: { about: "Read the script and split it into scenes and shots. Nothing is approved.", services: ["Claude"] },
    sheets: { about: "Draw reference sheets for each character and location for you to pick from.", services: ["ComfyUI", "Claude"] },
    voices: { about: "Draft a voice for each speaking character and record audition lines. Picking a voice is yours.", services: ["Voice runtime"] },
    dialogue: { about: "Record each line of dialogue in the approved voices and check it against the script.", services: ["Voice runtime", "Claude"] },
    keyframes: { about: "Draw each planned shot's keyframe, have the brain review it and retake within budget. Never approves.", services: ["ComfyUI", "Claude"] },
    videos: { about: "Animate each approved keyframe into a clip, review it and retake within budget. Never approves.", services: ["ComfyUI", "Claude"] },
    sound: { about: "Plan the ambience and effects, then make them. Picking a take is yours.", services: ["Stable Audio"] },
    preview: { about: "Stitch the approved clips, dialogue and sound into a preview on this computer.", services: [] },
    export: { about: "Write the finished film and an editing project to the export folder on this computer.", services: [] },
  },
  story: {
    write: { about: "Write the story from your idea.", services: ["Claude"] },
    board: { about: "Break the story into beats with a picture plan for each.", services: ["Claude"] },
    cast: { about: "Draw reference sheets and audition voices for the characters. Picking is yours.", services: ["ComfyUI", "Voice runtime"] },
    voice: { about: "Record each spoken line in the cast's voices and check it against the text.", services: ["Voice runtime"] },
    music: { about: "Make music for the planned cues. Picking a take is yours.", services: ["Stable Audio"] },
    sound: { about: "Make ambience and spot effects for the planned cues. Picking a take is yours.", services: ["Stable Audio"] },
    images: { about: "Draw a picture for each beat, have the brain review it and retake within budget. Never approves.", services: ["ComfyUI", "Claude"] },
    render: { about: "Put pictures, voices, music and sound together into the story video on this computer.", services: [] },
    export: { about: "Write the finished story and an editing project to the export folder on this computer.", services: [] },
  },
};

/** Where one-by-one review of a stage happens, as [tab, link label]. */
const REVIEW: Record<ProjectKind, Record<string, [string, string]>> = {
  film: {
    keyframes: ["shots", "Shots"], videos: ["shots", "Shots"], dialogue: ["shots", "Shots"],
    sheets: ["cast", "Cast"], voices: ["cast", "Cast"], sound: ["sound", "Sound"],
  },
  story: {
    cast: ["cast", "Cast"], voice: ["beats", "Beats"], images: ["beats", "Beats"], music: ["music", "Music"], sound: ["sound", "Sound"],
  },
};

export function StageInspector({
  kind, name, row, chainRunning, chosen, onChoose, canRun, runError, onRun, onChanged,
}: {
  kind: ProjectKind;
  name: string;
  row: StageRow;
  chainRunning: boolean;
  chosen: Record<string, string>;
  onChoose: (option: string, value: string) => void;
  canRun: boolean;
  runError: unknown;
  onRun: () => void;
  onChanged: () => void;
}) {
  const [logOpen, setLogOpen] = useState(false);
  useEffect(() => { setLogOpen(false); }, [row.id]);

  const info = STAGE_INFO[kind][row.id];
  const review = REVIEW[kind][row.id];
  const project = { kind, name };
  const base = `/${kind === "film" ? "films" : "stories"}/${encodeURIComponent(name)}`;
  const chip = stageChip(row);
  const last = row.last_job;

  const approve = async () => {
    await submitJob(project, row.approve_job!, {}, {});
    onChanged();
  };

  return (
    <div className="inspector">
      <h2>
        {row.label} <span className={("chip " + chip.cls).trim()}>{chip.text}</span>
      </h2>
      {row.detail && <p className="muted">{row.detail}</p>}
      {info && (
        <>
          <p>{info.about}</p>
          <p className="muted">Uses: {info.services.length ? info.services.join(", ") : "this computer only"}</p>
        </>
      )}
      {row.options.length > 0 && (
        <div className="stage-options">
          {row.options.map((o) => (
            <label key={o.name}>
              {o.name}{" "}
              <select value={chosen[o.name] ?? o.default} onChange={(e) => onChoose(o.name, e.target.value)}>
                {o.values.map((v) => <option key={v} value={v}>{v}</option>)}
              </select>
            </label>
          ))}
        </div>
      )}
      <p className="actions button-row">
        <span className="action">
          <button className="btn btn-primary btn-sm" onClick={onRun} disabled={!canRun}>Run</button>
          {runError != null && (
            <span className="action-error" role="alert">{runError instanceof Error ? runError.message : String(runError)}</span>
          )}
        </span>
        {row.approve_job && (
          <ActionButton onClick={approve} disabled={chainRunning || row.running}>Approve all recommended</ActionButton>
        )}
        {review && <Link to={`${base}/${review[0]}`}>Review in {review[1]}</Link>}
      </p>
      {last && (
        <section>
          <h3>Last run</h3>
          <p>
            <span className={"chip " + (last.state === "done" ? "ok" : last.state === "failed" ? "bad" : last.state === "cancelled" ? "warn" : "run")}>
              {last.state}
            </span>{" "}
            <span className="muted">{relativeTime(last.finished ?? last.created)}</span>
          </p>
          {last.log_tail.length > 0 && <pre className="stage-log" data-testid="last-log">{last.log_tail.slice(-5).join("\n")}</pre>}
          <button className="linklike" onClick={() => setLogOpen(true)}>full log</button>
          {logOpen && <LogModal job={last} onClose={() => setLogOpen(false)} />}
        </section>
      )}
    </div>
  );
}
