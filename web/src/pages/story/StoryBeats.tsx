import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, submitJob } from "../../api";
import { audioVersion } from "../../components/audioTake";
import { EditPanel } from "../../components/EditPanel";
import { ActionButton } from "../../components/ActionButton";
import { ErrorBanner } from "../../components/ErrorBanner";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { flagTags, Storyboard, type Panel } from "../../components/Storyboard";
import { TakeGrid, type TakeItem } from "../../components/TakeGrid";
import { editNotes, useEditMode } from "../../hooks/useEditMode";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { BeatDetail, BeatRow, EditResponse, ImageTakeView, LineTakeView, StoryPickResult, StoryView } from "../../types";

const enc = encodeURIComponent;

/** "b011" → "Beat 11". */
export const beatHeading = (id: string) => {
  const n = id.match(/\d+/);
  return n ? `Beat ${parseInt(n[0], 10)}` : id;
};

const toPanel = (b: BeatRow): Panel => ({
  id: b.id, heading: beatHeading(b.id), thumb: b.thumb, line: b.line, note: b.note, needsYou: b.needs_you,
  placeholder: b.kind === "card" ? b.summary : undefined, tags: flagTags(b.flags),
});

function fromImage(t: ImageTakeView): TakeItem {
  return {
    id: t.id, media: "image", file: t.file, missing: t.missing, approved: t.picked, outcome: t.outcome,
    error: t.error, version: t.created,
    review: t.verdict ? { verdict: t.verdict, summary: "", problems: t.problems } : null,
  };
}

function fromLine(t: LineTakeView): TakeItem {
  return {
    id: t.id, media: "audio", file: t.file, missing: t.missing, approved: t.picked, outcome: t.outcome,
    review: t.verdict
      ? { verdict: t.verdict, summary: t.transcript ? `Heard: "${t.transcript}"` : "", problems: t.reasons }
      : null,
    chips: t.wer != null ? <span className="chip">WER {Math.round(t.wer * 100)}%</span> : null,
    version: audioVersion(t.file, t.duration),
  };
}

export default function StoryBeats({ name, item, reloadKey }: TabContext) {
  const navigate = useNavigate();
  const [tick, refresh] = useProjectRefresh("story", name);
  const [story, setStory] = useState<StoryView | null>(null);
  const [detail, setDetail] = useState<BeatDetail | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const { setDirty, guard, editing, open: openEdit, close: closeEdit } = useEditMode(!!detail?.edit?.length, `${name}/${item}`);
  // "Pick a take" on a beat waiting only on a line opens the beat at that line's takes.
  const toLines = useRef(false);

  useEffect(() => {
    let live = true;
    api.get<StoryView>(`/stories/${enc(name)}`).then((s) => live && setStory(s), (e) => live && setError(e));
    return () => { live = false; };
  }, [name, reloadKey, tick]);

  useEffect(() => {
    setNotes([]);
    setDetail(null);
  }, [name, item]);

  useEffect(() => {
    if (!item) return;
    let live = true;
    api.get<BeatDetail>(`/stories/${enc(name)}/beats/${enc(item)}`).then(
      (d) => { if (live) { setDetail(d); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [name, item, reloadKey, tick]);

  useEffect(() => {
    if (!toLines.current || !detail || detail.id !== item) return;
    toLines.current = false;
    const waiting = detail.lines.find((l) => !l.picked && l.takes.some((t) => t.outcome === "ok"));
    if (!waiting) return;
    const t = setTimeout(() => {
      const card = document.querySelector<HTMLElement>(`[data-line="${waiting.n}"] [data-testid=take]`);
      card?.focus({ preventScroll: true });
      card?.scrollIntoView?.({ block: "center" });
    }, 0);
    return () => clearTimeout(t);
  }, [detail, item]);

  const project = { kind: "story" as const, name };
  const row = story?.beats.find((b) => b.id === item);
  const busy = !!row?.flags.includes("running");

  const pick = (what: "image" | "line", line?: number) => async (take: string, force?: boolean) => {
    const r = await api.post<StoryPickResult>(`/stories/${enc(name)}/pick`, {
      what, beat: item, take, ...(line != null ? { line } : {}), ...(force ? { force: true } : {}),
    });
    setDetail(r.detail);
    refresh();
  };

  const saved = (r: EditResponse<BeatDetail>) => {
    setDetail(r.detail);
    setNotes(editNotes(r));
    closeEdit();
    refresh();
  };

  const open = (id: string, lines = false) => guard(() => {
    toLines.current = lines;
    navigate(`/stories/${enc(name)}/beats/${enc(id)}`);
  });
  const rows = story?.beats ?? [];
  const board = (strip: boolean) => (
    <Storyboard
      panels={rows.map(toPanel)}
      selectedId={item}
      onSelect={(id) => open(id)}
      strip={strip}
      aspect={story?.aspect.replace(":", " / ")}
      actions={(p) => {
        const b = rows.find((r) => r.id === p.id)!;
        return (
          <>
            <button type="button" className="btn btn-primary btn-sm"
              onClick={() => open(p.id, b.waiting === "line")}>Pick a take</button>
            {b.waiting === "image" && (
              <ActionButton className="btn btn-secondary btn-sm" disabled={b.flags.includes("running")}
                onClick={() => submitJob(project, "story.image", { beat: b.id })}>Redraw</ActionButton>
            )}
          </>
        );
      }}
    />
  );

  if (!item) {
    return (
      <TabSlots
        list={null}
        inspector={
          <>
            <ErrorBanner error={error} onDismiss={() => setError(null)} />
            {story && rows.length === 0 ? <p className="muted">No storyboard yet.</p> : board(false)}
          </>
        }
      />
    );
  }

  let inspector;
  if (!detail || detail.id !== item) inspector = <ErrorBanner error={error} />;
  else {
    const beat = detail.id;
    inspector = (
      <div className="inspector">
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <div className="inspector-head">
          <h2>{beatHeading(beat)}</h2>
          <button type="button" className="linklike" onClick={() => guard(() => navigate(`/stories/${enc(name)}/beats`))}>
            All beats
          </button>
        </div>
        {editing && detail.edit?.length ? (
          <EditPanel<BeatDetail>
            key={`/stories/${name}/beats/${beat}`}
            fields={detail.edit}
            path={`/stories/${enc(name)}/beats/${enc(beat)}`}
            onSaved={saved}
            onCancel={closeEdit}
            onDirtyChange={setDirty}
          />
        ) : (
          <>
            {detail.card ? (
              <dl className="facts">
                {Object.entries(detail.card).map(([k, v]) => (
                  <span key={k} style={{ display: "contents" }}>
                    <dt>{k}</dt><dd>{typeof v === "string" ? v : JSON.stringify(v)}</dd>
                  </span>
                ))}
              </dl>
            ) : (
              <p>{detail.picture}</p>
            )}
            {detail.overlay && <p className="muted">Overlay: {detail.overlay}</p>}
            {detail.cast.length > 0 && (
              <p className="cast-chips">
                {detail.cast.map((c) => <span key={c} className="chip">{c}</span>)}
              </p>
            )}
            {detail.edit?.length > 0 && <button type="button" className="btn btn-secondary btn-sm" onClick={openEdit}>Edit</button>}
          </>
        )}
        {notes.length > 0 && (
          <div className="notes" role="status">
            {notes.map((n, i) => <div key={i}>{n}</div>)}
          </div>
        )}
        {detail.kind !== "card" && (
          <TakeGrid
            title="Image"
            takes={detail.image_takes.map(fromImage)}
            approvedId={detail.image_takes.find((t) => t.picked)?.id ?? null}
            staleNote={detail.image_stale ? "picture, cast, style or a sheet changed" : null}
            approveLabel="Pick"
            onApprove={pick("image")}
            onReroll={() => submitJob(project, "story.image", { beat })}
            busy={busy}
          />
        )}
        {detail.lines.map((l) => (
          <div key={l.n} className="line-block" data-line={l.n}>
            <blockquote className="line"><strong>{l.speaker}</strong> {l.text}</blockquote>
            <TakeGrid
              title={`Line ${l.n}`}
              takes={l.takes.map(fromLine)}
              approvedId={l.picked}
              staleNote={l.stale ? "text, speaker or pronunciation changed" : null}
              approveLabel="Pick"
              onApprove={pick("line", l.n)}
              onReroll={() => submitJob(project, "story.line", { beat, line: l.n })}
              busy={busy}
            />
          </div>
        ))}
      </div>
    );
  }
  return <TabSlots list={board(true)} inspector={inspector} />;
}
