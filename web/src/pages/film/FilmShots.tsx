import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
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
import type { ActionResult, DialogueTakeView, EditResponse, FilmView, ShotDetail, ShotRow, TakeView } from "../../types";

const enc = encodeURIComponent;

/** What an unfinished shot makes next, as a plain tag (a finished one reads "approved ✓" instead). */
const NEXT: Record<string, string> = {
  planned: "keyframe next", keyframe_ready: "keyframe next", keyframe_approved: "video next", video_ready: "video next",
};
const toPanel = (s: ShotRow): Panel => ({
  id: s.id, heading: s.id, thumb: s.thumb, line: s.line, note: s.note, needsYou: s.needs_you,
  tags: (
    <>
      {NEXT[s.status] && <span className="chip">{NEXT[s.status]}</span>}
      {flagTags(s.flags)}
    </>
  ),
});

const fromTake = (media: "image" | "video") => (t: TakeView): TakeItem => ({
  id: t.id, media, file: t.file, missing: t.missing, approved: t.approved, outcome: t.outcome,
  error: t.error, review: t.review, version: t.created,
});

function fromDialogue(t: DialogueTakeView): TakeItem {
  return {
    id: t.id, media: "audio", file: t.file, missing: t.missing, approved: t.approved, outcome: t.outcome,
    review: t.verdict
      ? { verdict: t.verdict, summary: t.transcript ? `Heard: "${t.transcript}"` : "", problems: t.reasons }
      : null,
    version: audioVersion(t.file, t.duration),
    chips: t.wer != null ? <span className="chip">WER {Math.round(t.wer * 100)}%</span> : null,
  };
}

export default function FilmShots({ name, item, reloadKey }: TabContext) {
  const navigate = useNavigate();
  const [tick, refresh] = useProjectRefresh("film", name);
  const [film, setFilm] = useState<FilmView | null>(null);
  const [detail, setDetail] = useState<ShotDetail | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const { setDirty, guard, editing, open: openEdit, close: closeEdit } = useEditMode(!!detail?.edit?.length, `${name}/${item}`);

  useEffect(() => {
    let live = true;
    api.get<FilmView>(`/films/${enc(name)}`).then((f) => live && setFilm(f), (e) => live && setError(e));
    return () => { live = false; };
  }, [name, reloadKey, tick]);

  useEffect(() => {
    setNotes([]);
    setDetail(null);
  }, [name, item]);

  useEffect(() => {
    if (!item) return;
    let live = true;
    api.get<ShotDetail>(`/films/${enc(name)}/shots/${enc(item)}`).then(
      (d) => { if (live) { setDetail(d); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [name, item, reloadKey, tick]);

  const project = { kind: "film" as const, name };
  const row = film?.shots.find((s) => s.id === item);
  const busy = !!row?.flags.includes("running");
  const select = (id: string) => guard(() => navigate(`/films/${enc(name)}/shots/${enc(id)}`));
  const saved = (r: EditResponse<ShotDetail>) => {
    setDetail(r.detail);
    setNotes(editNotes(r));
    closeEdit();
    refresh();
  };
  const stale = detail?.stale ?? {};

  const approve = (kind: "keyframe" | "video" | "dialogue") => async (take: string, force?: boolean) => {
    const r = await api.post<ActionResult<ShotDetail>>(`/films/${enc(name)}/approve`, {
      kind, shot: item, take, ...(force ? { force: true } : {}),
    });
    setDetail(r.detail);
    setNotes(r.notes);
    refresh();
  };

  const rows = film?.shots ?? [];
  const board = (strip: boolean) => (
    <Storyboard
      panels={rows.map(toPanel)}
      selectedId={item}
      onSelect={select}
      strip={strip}
      aspect={film ? `${film.width} / ${film.height}` : undefined}
      actions={(p) => {
        const s = rows.find((r) => r.id === p.id)!;
        return (
          <>
            <button type="button" className="btn btn-primary btn-sm" onClick={() => select(p.id)}>Pick a take</button>
            {s.waiting && (
              <ActionButton className="btn btn-secondary btn-sm" disabled={s.flags.includes("running")}
                onClick={() => submitJob(project, `film.${s.waiting}`, { shot: s.id })}>Redraw</ActionButton>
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
            {film && rows.length === 0 ? <p className="muted">No shots yet.</p> : board(false)}
          </>
        }
      />
    );
  }

  let inspector;
  if (!detail || detail.id !== item) inspector = <ErrorBanner error={error} />;
  else {
    const shot = detail.id;
    inspector = (
      <div className="inspector">
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <div className="inspector-head">
          <h2>{shot}</h2>
          <button type="button" className="linklike" onClick={() => guard(() => navigate(`/films/${enc(name)}/shots`))}>
            All shots
          </button>
        </div>
        {editing && detail.edit?.length ? (
          <EditPanel<ShotDetail>
            key={`/films/${name}/shots/${shot}`}
            fields={detail.edit}
            path={`/films/${enc(name)}/shots/${enc(shot)}`}
            onSaved={saved}
            onCancel={closeEdit}
            onDirtyChange={setDirty}
          />
        ) : (
          <>
            <dl className="facts">
              <dt>Scene</dt><dd>{detail.scene}</dd>
              <dt>Duration</dt><dd>{detail.duration} s</dd>
              <dt>Camera</dt><dd>{detail.camera}</dd>
              {detail.characters.length > 0 && (<><dt>Characters</dt><dd>{detail.characters.join(", ")}</dd></>)}
              {detail.location && (<><dt>Location</dt><dd>{detail.location}</dd></>)}
              {Object.entries(stale).map(([kind, why]) => (
                <span key={kind} style={{ display: "contents" }}><dt>Stale {kind}</dt><dd>{why}</dd></span>
              ))}
            </dl>
            <p>{detail.action}</p>
            {detail.edit?.length > 0 && <button type="button" className="btn btn-secondary btn-sm" onClick={openEdit}>Edit</button>}
          </>
        )}
        {notes.length > 0 && (
          <div className="notes" role="status">
            {notes.map((n, i) => <div key={i}>{n}</div>)}
          </div>
        )}
        <TakeGrid
          title="Keyframes"
          takes={detail.keyframes.map(fromTake("image"))}
          approvedId={detail.approved.keyframe ?? null}
          staleNote={stale.keyframe}
          onApprove={approve("keyframe")}
          onReroll={() => submitJob(project, "film.keyframe", { shot })}
          onReview={() => submitJob(project, "film.review_keyframe", { shot })}
          busy={busy}
        />
        <TakeGrid
          title="Videos"
          takes={detail.videos.map(fromTake("video"))}
          approvedId={detail.approved.video ?? null}
          staleNote={stale.video}
          onApprove={approve("video")}
          onReroll={() => submitJob(project, "film.video", { shot })}
          onReview={() => submitJob(project, "film.review_video", { shot })}
          busy={busy || !detail.approved.keyframe}
          rerollHint={detail.approved.keyframe ? undefined : "approve a keyframe first"}
        />
        {detail.dialogue != null && (
          <>
            <blockquote className="line">{detail.dialogue}</blockquote>
            <TakeGrid
              title="Dialogue"
              takes={detail.dialogue_takes.map(fromDialogue)}
              approvedId={detail.approved.dialogue ?? null}
              staleNote={stale.dialogue}
              onApprove={approve("dialogue")}
              onReroll={() => submitJob(project, "film.dialogue", { shot })}
              busy={busy}
            />
          </>
        )}
        {detail.sound_here.length > 0 && (
          <section>
            <h3>Sound here</h3>
            <ul className="sound-here">
              {detail.sound_here.map((c) => {
                const id = String(c.id);
                return (
                  <li key={id}>
                    <Link to={`/films/${enc(name)}/sound/${enc(id)}`}>{id}</Link>{" "}
                    <span className="muted">{String(c.kind ?? "")} {String(c.state ?? "")}</span>
                  </li>
                );
              })}
            </ul>
          </section>
        )}
      </div>
    );
  }

  return <TabSlots list={board(true)} inspector={inspector} />;
}
