import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, submitJob } from "../../api";
import { CuePanel } from "../../components/CuePanel";
import { EditPanel } from "../../components/EditPanel";
import { ErrorBanner } from "../../components/ErrorBanner";
import { ItemList } from "../../components/ItemList";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { editNotes, useEditMode } from "../../hooks/useEditMode";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { ActionResult, CueDetail, CueList, CueRow, EditResponse } from "../../types";

const enc = encodeURIComponent;

/** Sound cues of a film or story, or (plan "music") a story's music cues: list, notes and problems, takes to pick. */
export function SoundTab({
  tool, plan = "sound", name, item, reloadKey,
}: { tool: "film" | "story"; plan?: "sound" | "music" } & TabContext) {
  const navigate = useNavigate();
  const base = tool === "film" ? `/films/${enc(name)}` : `/stories/${enc(name)}`;
  const tab = plan === "music" ? "music" : "sound";
  const [tick, refresh] = useProjectRefresh(tool, name);
  const [list, setList] = useState<CueList | null>(null);
  const [detail, setDetail] = useState<CueDetail | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const { setDirty, guard, editing, open: openEdit, close: closeEdit } = useEditMode(!!detail?.edit?.length, `${base}/${tab}/${item}`);

  useEffect(() => {
    let live = true;
    api.get<CueList>(`${base}/${tab}`).then((l) => live && setList(l), (e) => live && setError(e));
    return () => { live = false; };
  }, [base, tab, reloadKey, tick]);

  useEffect(() => {
    setNotes([]);
    setDetail(null);
  }, [base, tab, item]);

  useEffect(() => {
    if (!item) return;
    let live = true;
    api.get<CueDetail>(`${base}/${tab}/${enc(item)}`).then(
      (d) => { if (live) { setDetail(d); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [base, tab, item, reloadKey, tick]);

  const project = { kind: tool, name };

  const pick = async (take: string, force?: boolean) => {
    const r = await api.post<ActionResult<CueDetail>>(`${base}/${tab}/${enc(item!)}/pick`, {
      take, ...(force ? { force: true } : {}),
    });
    setDetail(r.detail);
    setNotes(r.notes);
    refresh();
  };
  const saved = (r: EditResponse<CueDetail>) => {
    setDetail(r.detail);
    setNotes(editNotes(r));
    closeEdit();
    refresh();
  };
  const reroll = (cue: string) =>
    tool === "film" ? submitJob(project, "film.sound", { cue })
      : submitJob(project, plan === "music" ? "story.music" : "story.sound", { cue });

  const listNode = (
    <>
      {list && list.problems.length > 0 && (
        <div className="notes" role="alert">{list.problems.map((p, i) => <div key={i}>{p}</div>)}</div>
      )}
      {list && list.notes.length > 0 && (
        <div className="notes" role="status">{list.notes.map((n, i) => <div key={i}>{n}</div>)}</div>
      )}
      <ItemList<CueRow>
        items={list?.cues ?? []}
        selectedId={item}
        onSelect={(id) => guard(() => navigate(`${base}/${tab}/${enc(id)}`))}
        render={(c) => (
          <>
            <span className="item-title">{c.id}</span>
            <span className="chip">{c.kind}</span>
            <span className={"chip" + (c.state === "stale" ? " warn" : "")}>{c.state.replace(/_/g, " ")}</span>
            {c.picked && <span className="chip ok">✓ {c.picked}</span>}
            {c.running && <span className="chip run">running</span>}
            <span className="muted">{c.where}</span>
          </>
        )}
      />
    </>
  );

  let inspector;
  if (!item) inspector = <span className="slot-empty">Select a cue</span>;
  else if (!detail || detail.row.id !== item) inspector = <ErrorBanner error={error} />;
  else {
    inspector = (
      <div className="inspector">
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <CuePanel
          cue={detail}
          notes={notes}
          onPick={pick}
          onReroll={() => reroll(item)}
          busy={detail.row.running}
          onEdit={detail.edit?.length ? openEdit : undefined}
          editor={
            editing && detail.edit?.length ? (
              <EditPanel<CueDetail>
                key={`${base}/${tab}/${item}`}
                fields={detail.edit}
                path={`${base}/${tab}/${enc(item)}`}
                onSaved={saved}
                onCancel={closeEdit}
                onDirtyChange={setDirty}
              />
            ) : undefined
          }
        />
      </div>
    );
  }
  return <TabSlots list={listNode} inspector={inspector} />;
}
