import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, createProject } from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import { ScriptFormatHelp, ScriptProblemList, scriptProblemsOf, type ScriptProblems } from "../components/ScriptHelp";
import { StudioBar } from "../components/StudioBar";
import { slugify } from "../format";
import { useEditGuard } from "../hooks/useEditGuard";

/** A radio group drawn as joined buttons; the radios stay real inputs (labels, keyboard, screen readers). */
function Segmented<T extends string>({ label, name, value, options, onChange }: {
  label: string; name: string; value: T; options: [T, string][]; onChange: (v: T) => void;
}) {
  return (
    <div className="field">
      <span className="field-label" id={`${name}-label`}>{label}</span>
      <div className="segmented" role="radiogroup" aria-labelledby={`${name}-label`}>
        {options.map(([v, text]) => (
          <label key={v} className={value === v ? "on" : ""}>
            <input type="radio" name={name} checked={value === v} onChange={() => onChange(v)} />
            {text}
          </label>
        ))}
      </div>
    </div>
  );
}

const readText = (file: File) =>
  new Promise<string>((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result ?? ""));
    r.onerror = () => reject(r.error ?? new Error("could not read the file"));
    r.readAsText(file);
  });

export default function NewProject() {
  const { kind } = useParams();
  if (kind !== "film" && kind !== "story") {
    return (
      <div className="page">
        <StudioBar />
        <main className="page-body">
          <h1>Not found</h1>
          <Link to="/">Back to projects</Link>
        </main>
      </div>
    );
  }
  return <Form kind={kind} />;
}

function Form({ kind }: { kind: "film" | "story" }) {
  const navigate = useNavigate();
  const { dirty, setDirty, guard } = useEditGuard();
  const [title, setTitle] = useState("");
  const [name, setName] = useState("");
  const [nameEdited, setNameEdited] = useState(false);
  const [script, setScript] = useState("");
  const [topic, setTopic] = useState("");
  const [source, setSource] = useState<"topic" | "script">("topic");
  const [aspect, setAspect] = useState<"16:9" | "9:16">("16:9");
  const [minutes, setMinutes] = useState("5");
  const [style, setStyle] = useState("");
  const [music, setMusic] = useState(true);
  const [sound, setSound] = useState(true);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<string | null>(null);
  const [problems, setProblems] = useState<ScriptProblems | null>(null);

  const textKey = kind === "story" && source === "topic" ? "topic" : "script";
  // Fields with an input on screen show their message under it; the rest go in the banner.
  const inline = new Set(["title", "name", textKey, ...(kind === "story" ? ["aspect", "minutes", "style"] : [])]);
  const shownName = nameEdited ? name : slugify(title);
  const text = kind === "film" || source === "script" ? script : topic;
  const setText = kind === "film" || source === "script" ? setScript : setTopic;
  const anyText = !!(title || script || topic || style);

  useEffect(() => {
    setDirty(anyText && created === null);
  }, [anyText, created, setDirty]);
  // Navigate once the guard is clear, so leaving after a successful create never prompts.
  useEffect(() => {
    if (created !== null && !dirty) navigate(created);
  }, [created, dirty, navigate]);

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    try {
      setText(await readText(file));
      setProblems(null);
    } catch (err) {
      setError(err);
    }
  };

  const send = async (force: boolean) => {
    setBusy(true);
    setError(null);
    setFields({});
    setProblems(null);
    const body: Record<string, unknown> =
      kind === "film"
        ? { kind, title, name: shownName, script }
        : { kind, title, name: shownName, [source]: source === "script" ? script : topic,
            aspect, minutes: Number(minutes), style, music, sound, ...(force ? { force: true } : {}) };
    try {
      const made = await createProject(body);
      setCreated(`/${made.kind === "film" ? "films" : "stories"}/${encodeURIComponent(made.name)}/run`);
    } catch (err) {
      const f = err instanceof ApiError && err.status === 422 ? (err.data as { fields?: Record<string, string> })?.fields : null;
      if (f && typeof f === "object") {
        setFields(f);
        setProblems(scriptProblemsOf(err));
        const lines = Object.entries(f).filter(([k]) => !inline.has(k)).map(([k, v]) => `${k}: ${v}`);
        setError(lines.length ? new Error(lines.join("; ")) : null);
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

  const fe = (k: string) => (fields[k] && inline.has(k) ? <div className="field-error">{fields[k]}</div> : null);
  const textLabel = kind === "film" ? "Screenplay" : source === "topic" ? "Topic" : "Script text";

  const back = (e: { preventDefault: () => void }) => {
    e.preventDefault();
    guard(() => navigate("/"));
  };

  return (
    <div className="page">
      <StudioBar crumb={kind === "film" ? "Films / New film" : "Stories / New story"} setup={false} />
      <main className="page-body new-project">
        <Link to="/" onClick={back} className="back-link"><span aria-hidden="true">← </span>Back to projects</Link>
        <h1>{kind === "film" ? "New film" : "New story"}</h1>
        <ErrorBanner error={error} onDismiss={() => setError(null)} />
        <form onSubmit={submit} className="sheet form-sheet">
          <div className="two">
            <label className="field">
              <span className="field-label">Title</span>
              <input value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Title" />
              {fe("title")}
            </label>
            <label className="field">
              <span className="field-label">Folder name</span>
              <input
                aria-label="Folder name"
                value={shownName}
                onChange={(e) => {
                  setNameEdited(true);
                  setName(e.target.value);
                }}
              />
              {fe("name")}
            </label>
          </div>
          {kind === "story" && (
            <Segmented label="Start from" name="source" value={source} onChange={setSource}
                       options={[["topic", "From a topic"], ["script", "From a script"]]} />
          )}
          {kind === "story" && source === "script" && <ScriptFormatHelp minutes={minutes} />}
          <label className="field">
            <span className="field-label">{textLabel}</span>
            <textarea
              aria-label={textLabel}
              className={kind === "story" && source === "topic" ? "short" : ""}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setProblems(null);
              }}
            />
            {fe(textKey)}
          </label>
          {problems && textKey === "script" && (
            <ScriptProblemList problems={problems} busy={busy} forceLabel="Create anyway" onForce={() => void send(true)} />
          )}
          <label className="file-pick btn btn-secondary btn-sm">
            Load file…
            <input type="file" className="visually-hidden" accept=".md,.txt,.fountain"
                   onChange={(e) => onFile(e.target.files?.[0])} />
          </label>
          {kind === "story" && (
            <>
              <div className="two">
                <div>
                  <Segmented label="Shape" name="aspect" value={aspect} onChange={setAspect}
                             options={[["16:9", "16:9"], ["9:16", "9:16"]]} />
                  {fe("aspect")}
                </div>
                <label className="field">
                  <span className="field-label">Minutes</span>
                  <input aria-label="Minutes" type="number" step={0.5} min={0.5} max={60} value={minutes}
                         onChange={(e) => setMinutes(e.target.value)} />
                  {fe("minutes")}
                </label>
              </div>
              <label className="field">
                <span className="field-label">Style sentence (optional)</span>
                <input aria-label="Style sentence (optional)" value={style} onChange={(e) => setStyle(e.target.value)} />
                {fe("style")}
              </label>
              <div className="checks">
                <label>
                  <input type="checkbox" checked={music} onChange={(e) => setMusic(e.target.checked)} />
                  Music
                </label>
                <label>
                  <input type="checkbox" checked={sound} onChange={(e) => setSound(e.target.checked)} />
                  Sound
                </label>
              </div>
            </>
          )}
          <div className="form-actions">
            <button type="submit" className="btn btn-primary" disabled={busy}>Create</button>
          </div>
        </form>
      </main>
    </div>
  );
}
