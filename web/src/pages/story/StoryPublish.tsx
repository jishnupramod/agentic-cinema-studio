import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, submitJob } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { ErrorBanner } from "../../components/ErrorBanner";
import { ItemList } from "../../components/ItemList";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { RevealButton } from "../../components/RevealButton";
import { useEditGuard } from "../../hooks/useEditGuard";
import { usePendingJobs } from "../../hooks/usePendingJobs";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { PublishPlanView, PublishThumb, PublishView } from "../../types";

const enc = encodeURIComponent;
type Shape = "thumbnail" | "cover";
type Values = Record<string, unknown>;
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

const splitTags = (s: string) => s.split(",").map((t) => t.trim()).filter(Boolean);
const splitHashtags = (s: string) => s.split(/[\s,]+/).map((t) => t.replace(/^#+/, "")).filter(Boolean);
/** As YouTube (and the server) measure tags: joined with ", ", plus the quotes around a tag with a space. */
const tagsLength = (tags: string[]) => tags.join(", ").length + 2 * tags.filter((t) => t.includes(" ")).length;

/**
 * The assembled description's length with `draft` in place of the saved description, as the server assembles it:
 * the trimmed description, then the other sections (each after a blank line) and a final newline.
 */
function assembledLength(saved: number, planDescription: string, draft: string) {
  const pd = planDescription.trim().length;
  const dd = draft.trim().length;
  const others = pd > 0 ? saved - pd - 1 > 0 : saved > 1;
  const rest = pd > 0 ? (others ? saved - pd - 2 : 1) : saved;      // the other sections and the final newline
  if (dd === 0) return rest;
  return others ? dd + 2 + rest : dd + 1;
}

function Counter({ n, max }: { n: number; max: number }) {
  return <span className={"counter muted" + (n > max ? " over" : "")}>{n} / {max}</span>;
}

/** PATCHes publish.yaml paths: a 422 fills `errors`, a 409 (stale `expect`) sets `conflict`. */
function useSaver(name: string, reload: () => void) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const reset = () => { setErrors({}); setConflict(false); setError(null); };
  const submit = async (set: Values, expect: Values) => {
    if (Object.keys(set).length === 0) return;
    reset();
    setBusy(true);
    try {
      await api.patch(`/stories/${enc(name)}/publish`, { set, expect });
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) setErrors((e.data as { fields?: Record<string, string> } | null)?.fields ?? { "": e.message });
      else if (e instanceof ApiError && e.status === 409) setConflict(true);
      else setError(e);
    } finally {
      setBusy(false);
    }
  };
  return { errors, conflict, error, busy, submit, reset, dismiss: () => setError(null) };
}
type Saver = ReturnType<typeof useSaver>;

function FieldError({ saver, path }: { saver: Saver; path: string }) {
  const msg = saver.errors[path];
  return msg ? <p className="field-error" role="alert">{msg}</p> : null;
}

/** Save / Discard, plus the conflict notice and any 422 message that belongs to no input of the editor. */
function SaveBar({ saver, paths, dirty, onSave, onDiscard, reload }: {
  saver: Saver; paths: string[]; dirty: boolean; onSave: () => void; onDiscard: () => void; reload: () => void;
}) {
  const loose = Object.entries(saver.errors).filter(([k]) => !paths.includes(k)).map(([, v]) => v);
  return (
    <>
      {loose.map((m, i) => <p key={i} className="field-error" role="alert">{m}</p>)}
      {saver.conflict && (
        <p className="field-error" role="alert">changed on disk — <button type="button" className="linklike" onClick={reload}>Reload</button></p>
      )}
      <ErrorBanner error={saver.error} onDismiss={saver.dismiss} />
      <p className="button-row">
        <button type="button" className="btn btn-primary btn-sm" disabled={!dirty || saver.busy} onClick={onSave}>Save</button>
        <button type="button" className="btn btn-secondary btn-sm" disabled={!dirty || saver.busy} onClick={() => { onDiscard(); saver.reset(); }}>Discard</button>
      </p>
    </>
  );
}

/** A reload that makes the editor adopt the newest file value (after a save, or the Reload of a conflict). */
function syncedReload(sync: { adoptNext: () => void }, reload: () => void) {
  return () => { sync.adoptNext(); reload(); };
}

/** Tells the tab whether this editor holds unsaved changes (cleared when it goes away). */
function useReportDirty(dirty: boolean, setDirty: (d: boolean) => void) {
  useEffect(() => {
    setDirty(dirty);
    return () => setDirty(false);
  }, [dirty, setDirty]);
}

/**
 * A draft that follows the file: `base` is the value the draft was loaded from (the `expect` of a save). A new `current`
 * is adopted while the draft is clean; a dirty draft is kept so the save reports the conflict. `adoptNext` makes the
 * next new value win (after a save or a Reload).
 */
function useSynced<T>(current: T) {
  const [base, setBase] = useState(current);
  const [draft, setDraft] = useState(current);
  const force = useRef(false);
  const key = JSON.stringify(current);
  useEffect(() => {
    if (same(current, base)) return;
    if (force.current || same(draft, base)) {
      force.current = false;
      setBase(current);
      setDraft(current);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return { base, draft, setDraft, dirty: !same(draft, base), adoptNext: () => { force.current = true; } };
}

interface EditorProps {
  name: string;
  view: PublishView;
  plan: PublishPlanView;
  reload: () => void;
  setDirty: (d: boolean) => void;
}

function TitleEditor({ name, view, plan, reload, setDirty }: EditorProps) {
  const sync = useSynced(plan.title);
  const { draft, setDraft, dirty, base } = sync;
  reload = syncedReload(sync, reload);
  const saver = useSaver(name, reload);
  useReportDirty(dirty, setDirty);
  return (
    <section>
      <h3>Title</h3>
      <p>
        <input aria-label="Title" value={draft} onChange={(e) => setDraft(e.target.value)} size={60} />{" "}
        <Counter n={draft.length} max={view.limits.title} />
      </p>
      <FieldError saver={saver} path="title" />
      {plan.alternates.length > 0 && (
        <p className="button-row">
          {plan.alternates.map((a) => (
            <button key={a} type="button" className="btn btn-secondary btn-sm" onClick={() => setDraft(a)}>Use: {a}</button>
          ))}
        </p>
      )}
      <SaveBar saver={saver} paths={["title"]} dirty={dirty} reload={reload} onDiscard={() => setDraft(base)}
        onSave={() => saver.submit({ title: draft }, { title: base })} />
    </section>
  );
}

function DescriptionEditor({ name, view, plan, reload, setDirty }: EditorProps) {
  const sync = useSynced(plan.description);
  const { draft, setDraft, dirty, base } = sync;
  reload = syncedReload(sync, reload);
  const saver = useSaver(name, reload);
  useReportDirty(dirty, setDirty);
  const assembled = assembledLength(view.description_length, plan.description, draft);
  return (
    <section>
      <h3>Description</h3>
      <textarea aria-label="Description" rows={14} cols={70} value={draft} onChange={(e) => setDraft(e.target.value)} />
      <p>
        With chapters, sources and credits: <Counter n={assembled} max={view.limits.description} />
      </p>
      <FieldError saver={saver} path="description" />
      <SaveBar saver={saver} paths={["description"]} dirty={dirty} reload={reload} onDiscard={() => setDraft(base)}
        onSave={() => saver.submit({ description: draft }, { description: base })} />
    </section>
  );
}

function TagsEditor({ name, view, plan, reload, setDirty }: EditorProps) {
  const sync = useSynced({ tags: plan.tags.join(", "), hashtags: plan.hashtags.map((h) => "#" + h).join(" ") });
  const { draft, setDraft, base, dirty } = sync;
  reload = syncedReload(sync, reload);
  const saver = useSaver(name, reload);
  const tagList = splitTags(draft.tags);
  const hashList = splitHashtags(draft.hashtags);
  const baseTags = splitTags(base.tags);
  const baseHash = splitHashtags(base.hashtags);
  useReportDirty(dirty, setDirty);
  const save = () => {
    const set: Values = {};
    const expect: Values = {};
    if (!same(tagList, baseTags)) { set.tags = tagList; expect.tags = baseTags; }
    if (!same(hashList, baseHash)) { set.hashtags = hashList; expect.hashtags = baseHash; }
    return saver.submit(set, expect);
  };
  return (
    <section>
      <h3>Tags &amp; hashtags</h3>
      <p>
        <label>Tags <input aria-label="Tags" value={draft.tags} onChange={(e) => setDraft({ ...draft, tags: e.target.value })} size={60} /></label>{" "}
        <Counter n={tagsLength(tagList)} max={view.limits.tags} />
      </p>
      <FieldError saver={saver} path="tags" />
      <p>
        <label>Hashtags <input aria-label="Hashtags" value={draft.hashtags} onChange={(e) => setDraft({ ...draft, hashtags: e.target.value })} size={40} /></label>{" "}
        <Counter n={hashList.length} max={view.limits.hashtags} />
      </p>
      <FieldError saver={saver} path="hashtags" />
      <SaveBar saver={saver} paths={["tags", "hashtags"]} dirty={dirty} reload={reload} onSave={save} onDiscard={() => setDraft(base)} />
    </section>
  );
}

function CreditsEditor({ name, plan, reload, setDirty }: EditorProps) {
  const sync = useSynced(plan.credits);
  const { draft, setDraft, dirty, base } = sync;
  reload = syncedReload(sync, reload);
  const saver = useSaver(name, reload);
  useReportDirty(dirty, setDirty);
  return (
    <section>
      <h3>Credits</h3>
      <p><input aria-label="Credits" value={draft} onChange={(e) => setDraft(e.target.value)} size={70} /></p>
      <FieldError saver={saver} path="credits" />
      <SaveBar saver={saver} paths={["credits"]} dirty={dirty} reload={reload} onDiscard={() => setDraft(base)}
        onSave={() => saver.submit({ credits: draft }, { credits: base })} />
    </section>
  );
}

const needsYou = (t: PublishThumb) => !!t.problem || t.status === "needs_you" || t.cover_status === "needs_you";

function ShapeStatus({ n, shape, thumb, pending, run }: {
  n: number; shape: Shape; thumb: PublishThumb; pending: (k: string) => boolean;
  run: (job: "story.thumbnail_redo" | "story.thumbnail_accept", shape: Shape) => Promise<unknown>;
}) {
  const status = shape === "thumbnail" ? thumb.status : thumb.cover_status;
  const reason = shape === "thumbnail" ? thumb.reason : thumb.cover_reason;
  const src = shape === "thumbnail" ? thumb.image : thumb.cover;
  const label = shape === "thumbnail" ? "Thumbnail" : "Cover";
  return (
    <div className={shape === "cover" ? "cover" : undefined}>
      {src ? <img src={src} alt={`${label} ${n}`} /> : <p className="muted">No {label.toLowerCase()} yet.</p>}
      <p>
        <span className={"chip " + (status === "ok" ? "ok" : "bad")}>{status === "ok" ? "ok" : "needs you"}</span>
        {status !== "ok" && reason && <span className="muted"> {reason}</span>}
      </p>
      <p className="button-row">
        <ActionButton data-action={`redo-${shape}`} disabled={pending("story.thumbnail_redo") || pending("story.publish")}
          onClick={() => run("story.thumbnail_redo", shape)}>Redo with GPU</ActionButton>
        {status !== "ok" && (
          <ActionButton data-action={`accept-${shape}`} disabled={pending("story.thumbnail_accept")}
            onClick={() => run("story.thumbnail_accept", shape)}>Accept</ActionButton>
        )}
      </p>
    </div>
  );
}

function ThumbEditor({ n, name, view, reload, setDirty, pending }: EditorProps & { n: number; pending: (k: string) => boolean }) {
  const thumb = view.thumbnails[n - 1];
  const sync = useSynced({ beat: thumb.beat, hook: thumb.hook, side: thumb.side });
  const { draft, setDraft, base, dirty } = sync;
  const { beat, hook, side } = draft;
  const setBeat = (v: string) => setDraft({ ...draft, beat: v });
  const setHook = (v: string) => setDraft({ ...draft, hook: v });
  const setSide = (v: "left" | "right") => setDraft({ ...draft, side: v });
  reload = syncedReload(sync, reload);
  const saver = useSaver(name, reload);
  useReportDirty(dirty, setDirty);
  const words = hook.trim().split(/\s+/).filter(Boolean).length;
  const run = (job: "story.thumbnail_redo" | "story.thumbnail_accept", shape: Shape) =>
    submitJob({ kind: "story", name }, job, { n: String(n), shape });
  const save = () => {
    const set: Values = {};
    const expect: Values = {};
    const edits: [string, string, string][] = [["beat", beat, base.beat], ["hook", hook, base.hook], ["side", side, base.side]];
    for (const [k, v, old] of edits) if (v !== old) { set[`thumbnails.${n}.${k}`] = v; expect[`thumbnails.${n}.${k}`] = old; }
    return saver.submit(set, expect);
  };
  const path = `thumbnails.${n}`;
  return (
    <section>
      <h3>Thumbnail {n}</h3>
      {thumb.problem && <p className="field-error" role="alert">{thumb.problem}</p>}
      <div className="publish-thumbs">
        <ShapeStatus n={n} shape="thumbnail" thumb={thumb} pending={pending} run={run} />
        <ShapeStatus n={n} shape="cover" thumb={thumb} pending={pending} run={run} />
      </div>
      <h4>Picture</h4>
      <div className="picture-grid">
        {view.pictures.map((p) => (
          <button key={p.beat} type="button" aria-label={"Picture " + p.beat} aria-pressed={p.beat === beat}
            onClick={() => setBeat(p.beat)}>
            <img src={p.url} alt="" />
          </button>
        ))}
      </div>
      <FieldError saver={saver} path={`${path}.beat`} />
      <p>
        <label>Hook <input aria-label="Hook" value={hook} onChange={(e) => setHook(e.target.value)} size={32} /></label>{" "}
        <Counter n={hook.trim().length} max={view.limits.hook_chars} />{" "}
        <span className="muted">2–5 words{words > 0 ? ` (${words})` : ""}</span>
      </p>
      <FieldError saver={saver} path={`${path}.hook`} />
      <p className="button-row">
        Text on the
        {(["left", "right"] as const).map((s) => (
          <button key={s} type="button" className="btn btn-secondary btn-sm" aria-pressed={side === s} onClick={() => setSide(s)}>{s === "left" ? "Left" : "Right"}</button>
        ))}
      </p>
      <FieldError saver={saver} path={`${path}.side`} />
      <SaveBar saver={saver} paths={[`${path}.beat`, `${path}.hook`, `${path}.side`]} dirty={dirty} reload={reload} onSave={save}
        onDiscard={() => setDraft(base)} />
    </section>
  );
}

function CopyRow({ label, text }: { label: string; text: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), state === "failed" ? 4000 : 1500);
  };
  return (
    <div className="kit-copy">
      <h4>{label}</h4>
      <pre>{text}</pre>
      <button type="button" className="btn btn-secondary btn-sm" aria-label={`Copy ${label}`} onClick={copy}>{state === "copied" ? "Copied" : "Copy"}</button>
      {state === "failed" && <span className="field-error" role="alert"> Copy failed — select the text</span>}
    </div>
  );
}

function KitPanel({ view, name, pending }: { view: PublishView; name: string; pending: (k: string) => boolean }) {
  const project = { kind: "story" as const, name };
  const a = view.assembled!;
  const images = view.thumbnails.flatMap((t) => [
    { label: `Thumbnail ${t.n}`, url: t.image }, { label: `Cover ${t.n}`, url: t.cover },
  ]);
  const redraft = async () => {
    if (!window.confirm("Redraft the title, description and tags with the brain? Your edits will be replaced.")) return;
    await submitJob(project, "story.publish", {}, { redraft: "true" });
  };
  return (
    <section>
      <h3>Kit</h3>
      <CopyRow label="Title" text={a.title} />
      {view.assembled_error ? (
        <p className="field-error" role="alert">{view.assembled_error}</p>
      ) : (
        <CopyRow label="Description" text={a.description} />
      )}
      <CopyRow label="Tags" text={a.tags} />
      <h4>Images</h4>
      <ul>
        {images.map((i) => (
          <li key={i.label}>{i.url ? <a href={i.url} target="_blank" rel="noreferrer">{i.label}</a> : <span className="muted">{i.label} (missing)</span>}</li>
        ))}
      </ul>
      <h4>Files</h4>
      <ul className="kit-files">
        {view.files.map((f) => (
          <li key={f.path}>
            {f.label}:{" "}
            {f.exists
              ? <RevealButton project={project} path={f.path} className="linklike" label={`Show ${f.label.toLowerCase()} in Finder`}>
                  <code>{f.path}</code>
                </RevealButton>
              : <span className="muted"><code>{f.path}</code> (not made yet)</span>}
          </li>
        ))}
      </ul>
      <p><RevealButton project={project} path={view.folder}>Show the kit folder in Finder</RevealButton></p>
      <h4>Checklist</h4>
      <ul>{view.checklist.map((c, i) => <li key={i}>{c}</li>)}</ul>
      <p className="button-row">
        <ActionButton disabled={pending("story.publish")} onClick={() => submitJob(project, "story.publish", {}, { redraft: "false" })}>Rebuild kit</ActionButton>
        <ActionButton disabled={pending("story.publish")} onClick={redraft}>Redraft with the brain</ActionButton>
      </p>
    </section>
  );
}

export default function StoryPublish({ name, item, reloadKey }: TabContext) {
  const navigate = useNavigate();
  const [tick, refresh] = useProjectRefresh("story", name);
  const pending = usePendingJobs("story", name);
  const { setDirty, guard } = useEditGuard();
  const [view, setView] = useState<PublishView | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [manual, setManual] = useState(0);

  useEffect(() => {
    let live = true;
    api.get<PublishView>(`/stories/${enc(name)}/publish`).then((v) => live && setView(v), (e) => live && setError(e));
    return () => { live = false; };
  }, [name, reloadKey, tick, manual]);

  const reload = () => { setManual((n) => n + 1); refresh(); };
  const project = { kind: "story" as const, name };
  const selected = item ?? "kit";

  const rows = [
    { id: "title", label: "Title", chip: "" },
    { id: "description", label: "Description", chip: "" },
    { id: "tags", label: "Tags & hashtags", chip: "" },
    { id: "credits", label: "Credits", chip: "" },
    ...(view?.thumbnails ?? []).map((t) => ({ id: `thumb-${t.n}`, label: `Thumbnail ${t.n}`, chip: needsYou(t) ? "needs you" : "ok" })),
    { id: "kit", label: "Kit", chip: "" },
  ];

  const list = (
    <>
      {view?.exists && !view.fresh && (
        <div className="notes" role="status">
          The kit is out of date —{" "}
          <ActionButton disabled={pending("story.publish")} onClick={() => submitJob(project, "story.publish", {}, { redraft: "false" })}>Rebuild kit</ActionButton>
        </div>
      )}
      {view?.notes.length ? (
        <div className="notes">{view.notes.map((n, i) => <div key={i}>{n}</div>)}</div>
      ) : null}
      <ItemList
        items={rows}
        selectedId={selected}
        onSelect={(id) => guard(() => navigate(`/stories/${enc(name)}/publish/${enc(id)}`))}
        render={(r) => (
          <>
            <span className="item-title">{r.label}</span>
            {r.chip && <span className={"chip " + (r.chip === "ok" ? "ok" : "bad")}>{r.chip}</span>}
          </>
        )}
      />
    </>
  );

  let body = null;
  if (view && !view.plan) {
    body = (
      <section>
        <p>No publish kit yet.</p>
        <ActionButton className="btn btn-primary" disabled={pending("story.publish")} onClick={() => submitJob(project, "story.publish", {})}>Make the kit</ActionButton>
      </section>
    );
  } else if (view?.plan) {
    const props = { name, view, plan: view.plan, reload, setDirty };
    const thumb = /^thumb-([1-3])$/.exec(selected);
    if (selected === "title") body = <TitleEditor key="title" {...props} />;
    else if (selected === "description") body = <DescriptionEditor key="description" {...props} />;
    else if (selected === "tags") body = <TagsEditor key="tags" {...props} />;
    else if (selected === "credits") body = <CreditsEditor key="credits" {...props} />;
    else if (thumb && view.thumbnails[Number(thumb[1]) - 1]) {
      body = <ThumbEditor key={selected} n={Number(thumb[1])} pending={pending} {...props} />;
    } else body = <KitPanel view={view} name={name} pending={pending} />;
  }
  const inspector = (
    <div className="inspector publish-tab">
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {body}
    </div>
  );
  return <TabSlots list={list} inspector={inspector} />;
}
