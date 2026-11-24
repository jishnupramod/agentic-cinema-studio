import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, getDoctor } from "../api";
import { ErrorBanner } from "../components/ErrorBanner";
import { GetEverything, needsSignIn } from "../components/GetEverything";
import { StudioBar } from "../components/StudioBar";
import type { CheckResult, ProjectSummary } from "../types";

const FILMS_LINE = "Screenplay to animated shots. Slower and heavier; experimental.";

const fmtMinutes = (m: number) => String(Number(m.toFixed(1)));

function storyLine(p: ProjectSummary): string {
  const beats = p.beats == null ? "not storyboarded yet" : `${p.beats} beat${p.beats === 1 ? "" : "s"}`;
  return p.minutes == null ? beats : `${beats} · ${fmtMinutes(p.minutes)} min`;
}

/** The pencilled status: what needs you (red), else the next step. */
function Pencil({ p }: { p: ProjectSummary }) {
  if (p.needs_you) return <div className="note-need">{`${p.next.replace(/^Needs you:\s*/, "") || "This"} needs you`}</div>;
  return p.next ? <div className="note">{p.next}</div> : null;
}

function Poster({ p }: { p: ProjectSummary }) {
  const to = `/${p.kind === "film" ? "films" : "stories"}/${encodeURIComponent(p.name)}/run`;
  return (
    <Link className={"poster" + (p.needs_you ? " need" : "")} to={to}>
      <div className="pic">{p.thumb ? <img src={p.thumb} alt="" /> : <span>no picture yet</span>}</div>
      <div className="t">{p.title}</div>
      <div className="s">{p.kind === "story" ? storyLine(p) : p.status_line}</div>
      <Pencil p={p} />
    </Link>
  );
}

function FirstRun() {
  const [checks, setChecks] = useState<CheckResult[] | null>(null);
  useEffect(() => {
    let live = true;
    getDoctor().then(
      (v) => live && setChecks(Array.isArray(v?.checks) ? v.checks : []),
      () => live && setChecks([]),
    );
    return () => {
      live = false;
    };
  }, []);
  const ready = checks?.filter((c) => c.status === "ok") ?? [];
  const missing = checks?.filter((c) => c.status === "missing") ?? [];
  const warn = checks?.filter((c) => c.status === "warn") ?? [];
  return (
    <section className="first-run sheet" aria-label="First run">
      <h2>Make your first story</h2>
      <p className="lede">
        A story is narration over still pictures, with music and sound. Everything runs on this Mac; first it needs
        a few tools and models.
      </p>
      {checks === null ? (
        <p className="muted">Checking this Mac…</p>
      ) : (
        <div className="doctor-summary">
          {ready.length > 0 && (
            <ul className="ready" aria-label="Ready">
              {ready.map((c) => (
                <li key={c.id}><span className="mark ok">✓</span> <span>{c.label}</span></li>
              ))}
            </ul>
          )}
          {missing.length > 0 && (
            <ul className="missing" aria-label="Missing">
              {missing.map((c) => (
                <li key={c.id}>
                  <span className="mark bad">✗</span> <strong>{c.label}</strong>
                  <span className="fix">{c.fix || c.message}</span>
                </li>
              ))}
            </ul>
          )}
          {warn.length > 0 && (
            <ul className="missing" aria-label="Worth knowing">
              {warn.map((c) => (
                <li key={c.id}>
                  <span className="mark warn">!</span> <strong>{c.label}</strong>
                  <span className="fix">{c.message || c.fix}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      <div className="first-run-actions">
        <GetEverything signIn={needsSignIn(checks)} />
        <Link className="btn btn-secondary" to="/new/story">New story</Link>
        <Link className="muted" to="/setup">All of Setup</Link>
      </div>
    </section>
  );
}

export default function Home() {
  const [projects, setProjects] = useState<ProjectSummary[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let live = true;
    api.get<ProjectSummary[]>("/projects").then((l) => live && setProjects(l), (e) => live && setError(e));
    return () => {
      live = false;
    };
  }, []);
  const films = projects?.filter((p) => p.kind === "film") ?? [];
  const stories = projects?.filter((p) => p.kind === "story") ?? [];
  const empty = projects !== null && projects.length === 0;
  return (
    <div className="page">
      <StudioBar />
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <main className="page-body home-body">
        {empty && <FirstRun />}
        {empty && (
          <section className="films-section" aria-label="Films">
            <h2>Films</h2>
            <p className="films-line">
              {FILMS_LINE} <Link to="/new/film">New film</Link>
            </p>
          </section>
        )}
        {projects !== null && !empty && (
          <>
            <section aria-label="Stories">
              <div className="row-head">
                <h2>Stories</h2>
                <div className="head-actions">
                  <Link className="btn btn-primary" to="/new/story">New story</Link>
                  <Link className="btn btn-secondary" to="/new/film">New film</Link>
                </div>
              </div>
              {stories.length ? (
                <div className="posters">{stories.map((p) => <Poster key={`s-${p.name}`} p={p} />)}</div>
              ) : (
                <p className="muted">No stories yet — start one with New story.</p>
              )}
            </section>
            <section className="films-section" aria-label="Films">
              <h2>Films</h2>
              <p className="films-line">{FILMS_LINE}</p>
              {films.length > 0 && (
                <div className="posters">{films.map((p) => <Poster key={`f-${p.name}`} p={p} />)}</div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
