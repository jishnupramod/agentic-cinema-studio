import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ApiError, api } from "../api";
import { useEditGuard } from "../hooks/useEditGuard";
import type { StoryInputValues, StoryInputsSaved, StoryInputsView } from "../types";
import { ErrorBanner } from "./ErrorBanner";
import { ScriptFormatHelp, ScriptProblemList, scriptProblemsOf, type ScriptProblems } from "./ScriptHelp";

type Form = Omit<StoryInputValues, "topic" | "script" | "minutes"> & { topic: string; script: string; minutes: string };

const formOf = (v: StoryInputValues): Form => ({ ...v, topic: v.topic ?? "", script: v.script ?? "", minutes: String(v.minutes) });

/** Title, topic or script, aspect, minutes, style and music/sound of a story, editable; once it has a storyboard the aspect and topic stay locked. */
export function StoryInputsPanel({ name, view, onSaved }: { name: string; view: StoryInputsView; onSaved: () => void }) {
  const { setDirty } = useEditGuard();
  // The version the form was loaded from: Save sends it (so a change on disk since then is a conflict) and the form
  // counts as edited when it differs from it.
  const [loaded, setLoaded] = useState<{ values: StoryInputValues; version: string }>(() => view);
  const [form, setForm] = useState<Form>(() => formOf(view.values));
  const [adoptNext, setAdoptNext] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [problems, setProblems] = useState<ScriptProblems | null>(null);
  const [conflict, setConflict] = useState(false);
  const [notes, setNotes] = useState<string[] | null>(null);

  const base = formOf(loaded.values);
  const dirty = JSON.stringify(form) !== JSON.stringify(base);
  useEffect(() => { setDirty(dirty); }, [dirty, setDirty]);
  const adopt = (v: StoryInputsView) => {
    setLoaded(v);
    setForm(formOf(v.values));
  };
  // A newer version from disk replaces the form unless the user is mid-edit; saving then reports the conflict.
  useEffect(() => {
    if (view.version === loaded.version) {
      setAdoptNext(false);
      return;
    }
    if (!dirty || adoptNext) {
      adopt(view);
      setAdoptNext(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  const locked = (f: string) => view.locked_fields.includes(f);
  const written = loaded.values.source === "topic" && loaded.values.script !== null;
  const showScript = form.source === "script" || written;
  const set = <K extends keyof Form>(k: K, v: Form[K]) => {
    setForm((f) => ({ ...f, [k]: v }));
    setNotes(null);
    if (k === "script" || k === "source") setProblems(null);
  };

  const send = async (force: boolean) => {
    setBusy(true);
    setError(null);
    setFields({});
    setProblems(null);
    setConflict(false);
    const values = {
      ...form,
      minutes: Number(form.minutes),
      script: form.source === "topic" && !written ? null : form.script,
    };
    try {
      const r = await api.put<StoryInputsSaved>(`/stories/${encodeURIComponent(name)}/inputs`,
        { values, version: loaded.version, ...(force ? { force: true } : {}) });
      adopt(r.detail);
      setNotes(r.changed.length ? (r.notes.length ? r.notes : ["saved"]) : ["nothing changed"]);
      onSaved();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && (err.data as { conflict?: unknown })?.conflict) {
        setConflict(true);
      } else if (err instanceof ApiError && err.status === 422 && (err.data as { fields?: unknown })?.fields) {
        const f = (err.data as { fields: Record<string, string> }).fields;
        setFields(f);
        setProblems(scriptProblemsOf(err));
        const shown = new Set(["title", "topic", "script", "aspect", "minutes", "style"]);
        const rest = Object.entries(f).filter(([k]) => !shown.has(k)).map(([k, v]) => `${k}: ${v}`);
        setError(rest.length ? new Error(rest.join("; ")) : null);
      } else {
        setError(err);
      }
    } finally {
      setBusy(false);
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void send(false);
  };
  const reloadFromDisk = () => {
    setConflict(false);
    setProblems(null);
    setFields({});
    adopt(view);
    setAdoptNext(true);                // and whatever newer version the refetch below brings
    onSaved();
  };
  const fe = (k: string) => (fields[k] ? <div className="field-error">{fields[k]}</div> : null);

  return (
    <div className="inspector story-inputs">
      <h2>Inputs</h2>
      {view.editable ? (
        <p className="muted">What this story is made from.</p>
      ) : (
        <p className="muted" role="status">{view.reason}</p>
      )}
      {view.lock_reason && <p className="muted">Locked: {view.lock_reason} (aspect, topic/script switch, topic)</p>}
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {conflict && (
        <div className="setup-banner" role="alert">
          These inputs changed on disk since you opened them.{" "}
          <button type="button" className="linklike" onClick={reloadFromDisk}>Reload them</button>
        </div>
      )}
      <form onSubmit={submit}>
        <fieldset disabled={!view.editable || busy}>
          <label>
            Title
            <input value={form.title} onChange={(e) => set("title", e.target.value)} />
          </label>
          {fe("title")}
          <div className="choices">
            <label>
              <input type="radio" name="inputs-source" disabled={locked("source")} checked={form.source === "topic"} onChange={() => set("source", "topic")} />
              From a topic
            </label>
            <label>
              <input type="radio" name="inputs-source" disabled={locked("source")} checked={form.source === "script"} onChange={() => set("source", "script")} />
              From a script
            </label>
          </div>
          {fe("source")}
          {form.source === "topic" && (
            <>
              <label>
                Topic
                <textarea className="short" disabled={locked("topic")} value={form.topic} onChange={(e) => set("topic", e.target.value)} />
              </label>
              {fe("topic")}
            </>
          )}
          {showScript && (
            <>
              {form.source === "script" && <ScriptFormatHelp minutes={form.minutes} />}
              <label>
                {form.source === "script" ? "Script text" : "Written script"}
                <textarea value={form.script} onChange={(e) => set("script", e.target.value)} />
              </label>
              {form.source === "topic" && (
                <div className="muted">Changing the topic, or emptying this, sets the written script aside so Write runs again.</div>
              )}
              {loaded.values.source === "topic" && form.source === "script" && (
                <div className="muted">Saving sets the topic aside; the story is then made from this script.</div>
              )}
              {fe("script")}
              {problems && (
                <ScriptProblemList problems={problems} busy={busy} forceLabel="Save anyway" onForce={() => void send(true)} />
              )}
            </>
          )}
          <div className="choices">
            <label>
              <input type="radio" name="inputs-aspect" disabled={locked("aspect")} checked={form.aspect === "16:9"} onChange={() => set("aspect", "16:9")} />
              16:9
            </label>
            <label>
              <input type="radio" name="inputs-aspect" disabled={locked("aspect")} checked={form.aspect === "9:16"} onChange={() => set("aspect", "9:16")} />
              9:16
            </label>
          </div>
          {fe("aspect")}
          <label>
            Minutes
            <input type="number" step={0.5} min={0.5} max={60} value={form.minutes} onChange={(e) => set("minutes", e.target.value)} />
          </label>
          {fe("minutes")}
          <label>
            Style sentence (optional)
            <input value={form.style} onChange={(e) => set("style", e.target.value)} />
          </label>
          {fe("style")}
          <div className="choices">
            <label>
              <input type="checkbox" checked={form.music} onChange={(e) => set("music", e.target.checked)} />
              Music
            </label>
            <label>
              <input type="checkbox" checked={form.sound} onChange={(e) => set("sound", e.target.checked)} />
              Sound
            </label>
          </div>
          <p className="actions">
            <button type="submit" className="btn btn-primary btn-sm" disabled={!dirty}>Save</button>{" "}
            <button type="button" className="btn btn-secondary btn-sm" disabled={!dirty} onClick={() => { setForm(base); setProblems(null); setFields({}); }}>Discard</button>
          </p>
        </fieldset>
      </form>
      {notes && (
        <ul className="muted" role="status">
          {notes.map((n, i) => <li key={i}>{n}</li>)}
        </ul>
      )}
    </div>
  );
}
