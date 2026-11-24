import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, submitJob } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { EditPanel } from "../../components/EditPanel";
import { ErrorBanner } from "../../components/ErrorBanner";
import { ItemList } from "../../components/ItemList";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { SheetGrid } from "../../components/SheetGrid";
import { TakeGrid, type TakeItem } from "../../components/TakeGrid";
import { editNotes, useEditMode } from "../../hooks/useEditMode";
import { usePendingJobs } from "../../hooks/usePendingJobs";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { ActionResult, AuditionView, CastDetail, CastRow, EditField, EditResponse, VoiceView } from "../../types";

const enc = encodeURIComponent;
const label = (s: string) => s.replace(/_/g, " ");

const REVOICE_CONFIRM = "Set aside every designed voice's auditions and reference, switch this story to qwen3, and re-speak every line on the next run? Your own recorded voices are kept.";

type ListRow = CastRow & { cid: string };

/** The first list row: the film's style or the story's style and words. Not a cast member. */
const META_STYLE = "@style";
const META_SETTINGS = "@settings";
const isMeta = (id: string | undefined) => id === META_STYLE || id === META_SETTINGS;

const sheetChip = (s: CastRow["sheet_state"]) =>
  s === "approved" ? "ok" : s === "recommended" ? "ok" : s === "needs_you" ? "bad" : "";
const voiceChip = (s: CastRow["voice_state"]) => (s === "approved" ? "ok" : s === "auditioned" ? "warn" : "");

function fromAudition(a: AuditionView): TakeItem {
  return {
    id: a.id, media: "audio", file: a.file, missing: a.missing, approved: a.approved, outcome: "ok",
    review: a.verdict ? { verdict: a.verdict, summary: "", problems: a.reasons } : null,
    chips: a.wer != null ? <span className="chip">WER {a.wer.toFixed(2)}</span> : null,
    version: a.duration != null ? `${a.file}:${a.duration}` : null,
    detail: <p className="audition-text">{a.text}{a.instruct ? ` (${a.instruct})` : ""}</p>,
  };
}

/** Characters and locations (films) or the cast (stories): reference sheets to compare and approve, and voices. */
export function CastTab({ tool, name, item, reloadKey }: { tool: "film" | "story" } & TabContext) {
  const navigate = useNavigate();
  const kind = tool;
  const base = tool === "film" ? `/films/${enc(name)}` : `/stories/${enc(name)}`;
  const [tick, refresh] = useProjectRefresh(kind, name);
  const pending = usePendingJobs(kind, name);
  const [rows, setRows] = useState<ListRow[]>([]);
  const [detail, setDetail] = useState<CastDetail | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [meta, setMeta] = useState<{ edit: EditField[] } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const metaItem = isMeta(item);
  const metaId = tool === "film" ? META_STYLE : META_SETTINGS;
  const metaPath = `${base}/${tool === "film" ? "style" : "settings"}`;
  const { setDirty, guard, editing, open: openEdit, close: closeEdit } = useEditMode(
    metaItem ? !!meta?.edit?.length : !!detail?.edit?.length,
    `${base}/${item}`,
    metaItem,
  );

  useEffect(() => {
    let live = true;
    api.get<CastRow[]>(`${base}/cast`).then(
      (l) => live && setRows(l.map((r) => ({ ...r, cid: r.id, id: r.token }))),
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [base, reloadKey, tick]);

  useEffect(() => {
    setNotes([]);
    setDetail(null);
    setMeta(null);
  }, [base, item]);

  useEffect(() => {
    if (!item) return;
    let live = true;
    if (isMeta(item)) {
      if (item === metaId) {
        api.get<{ edit: EditField[] }>(metaPath).then(
          (d) => { if (live) { setMeta(d); setError(null); } },
          (e) => live && setError(e),
        );
      }
      return () => { live = false; };
    }
    api.get<CastDetail>(`${base}/cast/${enc(item)}`).then(
      (d) => { if (live) { setDetail(d); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [base, item, reloadKey, tick, metaId, metaPath]);

  const project = { kind, name };
  const saved = <D,>(set: (d: D) => void) => (r: EditResponse<D>) => {
    set(r.detail);
    setNotes(editNotes(r));
    closeEdit();
    refresh();
  };
  const metaRow: ListRow = {
    id: metaId, cid: metaId, token: metaId, kind: "character", name: tool === "film" ? "Style" : "Style & words",
    needs_sheet: false, needs_voice: false, sheet_state: "none", voice_state: "n/a",
  };
  const approve = (what: "sheet" | "voice") => async (take: string, force?: boolean) => {
    const r = await api.post<ActionResult<CastDetail>>(`${base}/cast/${enc(item!)}/approve`, {
      what, take, ...(force ? { force: true } : {}),
    });
    setDetail(r.detail);
    setNotes(r.notes);
    refresh();
  };

  const drawMore = (d: CastDetail) =>
    tool === "film" ? submitJob(project, "film.sheets", { token: d.token }) : submitJob(project, "story.sheets", { cid: d.id });
  const auditionAgain = (d: CastDetail) =>
    tool === "film" ? submitJob(project, "film.audition", { cid: d.id }) : submitJob(project, "story.audition", { cid: d.id });
  const sheetsBusy = (d: CastDetail) =>
    tool === "film" ? pending("film.sheets", { token: d.token }) : pending("story.sheets", { cid: d.id });
  const auditionBusy = (d: CastDetail) => pending(tool === "film" ? "film.audition" : "story.audition", { cid: d.id });

  // Story only: some voice is on a noncommercial or unreadable engine, so offer to move the whole story to qwen3.
  // The worst flag wins: one noncommercial voice makes the banner say noncommercial.
  const flagged = tool === "story" ? rows.filter((r) => r.voice_licence) : [];
  const licensed = flagged.find((r) => r.voice_licence === "noncommercial") ?? flagged[0];
  const revoice = async () => {
    if (window.confirm(REVOICE_CONFIRM)) await submitJob(project, "story.revoice", {});
  };
  const banner = licensed && (
    <div className="warn voice-licence" role="status">
      <p>{licensed.voice_licence === "noncommercial"
        ? "Some voices use an engine whose licence is noncommercial — not for monetised videos."
        : "Some voices use an engine whose licence is unknown — check it before monetising."}</p>
      <ActionButton onClick={revoice} disabled={pending("story.revoice", {})}>Re-voice with Qwen3</ActionButton>
    </div>
  );

  const listNode = (
    <>
    {banner}
    <ItemList<ListRow>
      items={[metaRow, ...rows]}
      selectedId={item}
      onSelect={(id) => guard(() => navigate(`${base}/cast/${enc(id)}`))}
      render={(r) => isMeta(r.id) ? (
        <span className="item-title">{r.name}</span>
      ) : (
        <>
          <span className="item-title">{r.name}</span>
          <span className="muted">{r.kind}</span>
          <span className={"chip " + sheetChip(r.sheet_state)}>sheet: {label(r.sheet_state)}</span>
          {r.voice_state !== "n/a" ? (
            <span className={"chip " + voiceChip(r.voice_state)}>voice: {label(r.voice_state)}</span>
          ) : (
            <span className="chip">voice: n/a</span>
          )}
        </>
      )}
    />
    </>
  );

  const voiceSection = (d: CastDetail, v: VoiceView | null) => {
    if (v == null) {
      return (
        <section>
          <header className="section-head">
            <h3>Voice</h3>
            {tool === "film" ? (
              <ActionButton
                onClick={() => submitJob(project, "film.draft_voice", { cid: d.id })}
                disabled={pending("film.draft_voice", { cid: d.id })}
              >
                Draft voice
              </ActionButton>
            ) : (
              <ActionButton onClick={() => auditionAgain(d)} disabled={auditionBusy(d)}>Audition</ActionButton>
            )}
          </header>
          <p className="muted">No voice yet.</p>
        </section>
      );
    }
    return (
      <>
        <dl className="facts voice-facts">
          <dt>Voice</dt><dd>{v.description || "—"}</dd>
          <dt>Instruct</dt><dd>{v.instruct || "—"}</dd>
          <dt>Source</dt><dd>{v.source}</dd>
        </dl>
        {v.licence && <p className="warn voice-licence">{v.licence.text}</p>}
        <TakeGrid
          title="Auditions"
          takes={v.auditions.map(fromAudition)}
          approvedId={v.approved}
          onApprove={approve("voice")}
          onReroll={() => auditionAgain(d)}
          rerollLabel="Audition again"
          busy={auditionBusy(d)}
        />
      </>
    );
  };

  let inspector;
  if (!item) inspector = <span className="slot-empty">Select a character</span>;
  else if (metaItem) {
    inspector = !meta || item !== metaId ? (
      <ErrorBanner error={error} />
    ) : (
      <div className="inspector">
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <h2>{metaRow.name}</h2>
        {notes.length > 0 && (
          <div className="notes" role="status">{notes.map((n, i) => <div key={i}>{n}</div>)}</div>
        )}
        {editing ? (
          <EditPanel<{ edit: EditField[] }>
            key={metaPath}
            fields={meta.edit}
            path={metaPath}
            onSaved={saved<{ edit: EditField[] }>(setMeta)}
            onCancel={closeEdit}
            onDirtyChange={setDirty}
          />
        ) : (
          <button type="button" className="btn btn-secondary btn-sm" onClick={openEdit}>Edit</button>
        )}
      </div>
    );
  } else if (!detail || detail.token !== item) inspector = <ErrorBanner error={error} />;
  else {
    const hasVoiceSection = (rows.find((r) => r.id === item)?.voice_state ?? "n/a") !== "n/a";
    inspector = (
      <div className="inspector">
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <h2>{detail.name}</h2>
        {editing && detail.edit?.length ? (
          <EditPanel<CastDetail>
            key={`${base}/cast/${item}`}
            fields={detail.edit}
            path={`${base}/cast/${enc(item)}`}
            onSaved={saved<CastDetail>(setDetail)}
            onCancel={closeEdit}
            onDirtyChange={setDirty}
          />
        ) : (
          <>
            <p className="muted">{detail.kind}</p>
            <p>{detail.description}</p>
            {detail.edit?.length > 0 && <button type="button" className="btn btn-secondary btn-sm" onClick={openEdit}>Edit</button>}
          </>
        )}
        {notes.length > 0 && (
          <div className="notes" role="status">{notes.map((n, i) => <div key={i}>{n}</div>)}</div>
        )}
        {detail.kind !== "voice" && (
          <SheetGrid
            sheets={detail.sheets}
            pick={detail.pick}
            onApprove={approve("sheet")}
            onDrawMore={() => drawMore(detail)}
            busy={sheetsBusy(detail)}
          />
        )}
        {hasVoiceSection && voiceSection(detail, detail.voice)}
      </div>
    );
  }
  return <TabSlots list={listNode} inspector={inspector} />;
}
