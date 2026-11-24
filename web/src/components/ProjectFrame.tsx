import { useCallback, useEffect, useRef, useState, type ComponentType, type ReactNode } from "react";
import { Link, NavLink, useParams } from "react-router-dom";
import { api, lastActionTime } from "../api";
import { useEvents } from "../events";
import { useProjectRefresh } from "../hooks/useProjectRefresh";
import type { Job, ProjectKind, ProjectSummary } from "../types";
import { ErrorBanner } from "./ErrorBanner";
import { HelpOverlay } from "./HelpOverlay";
import { JobsColumn } from "./JobsColumn";
import { SetupLink } from "./SetupLink";
import { StepSidebar } from "./StepSidebar";

export const TABS: Record<ProjectKind, string[]> = {
  film: ["run", "shots", "cast", "sound", "preview"],
  story: ["run", "beats", "cast", "music", "sound", "render", "publish"],
};

/** What a tab component receives. `reloadKey` changes whenever the user hits Refresh; refetch when it does. */
export interface TabContext {
  kind: ProjectKind;
  name: string;
  tab: string;
  item: string | undefined;
  reloadKey: number;
}
/**
 * A tab is a real component rendered by the frame (its hooks run in its own render, keyed per tab). It renders
 * `<TabSlots list={...} inspector={...} />`, so the list and inspector share whatever state the tab holds.
 */
export type TabComponent = ComponentType<TabContext>;

/**
 * The list and inspector cells of the centre column; a tab component returns exactly one of these. A null list (the
 * Run tab: its steps are the frame's sidebar) leaves the inspector the whole centre.
 */
export function TabSlots({ list, inspector }: { list: ReactNode; inspector: ReactNode }) {
  return (
    <div className={"slots" + (list === null ? " single" : "")}>
      {list !== null && <div className="slot-list" aria-label="List">{list}</div>}
      <div className="slot-inspector" aria-label="Inspector">{inspector}</div>
    </div>
  );
}

const OWN_WINDOW_MS = 3000;

export function ProjectFrame({ kind, Tab }: { kind: ProjectKind; Tab?: TabComponent }) {
  const { name = "", tab = "", item } = useParams();
  const [summary, setSummary] = useState<ProjectSummary | null | undefined>(undefined);
  const [error, setError] = useState<unknown>(null);
  const [changed, setChanged] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [summaryTick] = useProjectRefresh(kind, name);
  const gridRef = useRef<HTMLDivElement>(null);
  const lastOwnJob = useRef(0);
  const active = useRef(new Set<string>());

  useEffect(() => {
    setSummary(undefined);
    setChanged(false);
  }, [kind, name]);

  useEffect(() => {
    let live = true;
    api.get<ProjectSummary[]>("/projects").then(
      (list) => live && setSummary(list.find((p) => p.kind === kind && p.name === name) ?? null),
      (e) => live && setError(e),
    );
    return () => {
      live = false;
    };
  }, [kind, name, reloadKey, summaryTick]);

  // Choosing an item puts focus on its first take, so A / ← / → work straight away (never taking it from a field).
  useEffect(() => {
    const grid = gridRef.current;
    if (!item || !grid) return;
    const tryFocus = () => {
      const a = document.activeElement;
      if (a instanceof HTMLElement && (a.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(a.tagName))) return true;
      const card = grid.querySelector<HTMLElement>('[aria-label="Inspector"] [data-testid=take]');
      card?.focus({ preventScroll: true });
      return !!card;
    };
    if (tryFocus()) return;
    const observer = new MutationObserver(() => tryFocus() && observer.disconnect());
    observer.observe(grid, { childList: true, subtree: true });
    const stop = setTimeout(() => observer.disconnect(), 5000);
    return () => {
      observer.disconnect();
      clearTimeout(stop);
    };
  }, [kind, name, tab, item]);

  const onJob = useCallback(
    (j: Job) => {
      if (j.project?.kind !== kind || j.project?.name !== name) return;
      lastOwnJob.current = Date.now();
      if (j.state === "running" || j.state === "queued") active.current.add(j.id);
      else active.current.delete(j.id);
    },
    [kind, name],
  );
  const onChanged = useCallback(
    (p: { kind: string; name: string }) => {
      if (p.kind !== kind || p.name !== name) return;
      const now = Date.now();
      const own = active.current.size > 0 || now - lastOwnJob.current < OWN_WINDOW_MS || now - lastActionTime() < OWN_WINDOW_MS;
      if (!own) setChanged(true);
    },
    [kind, name],
  );
  useEvents({ job_updated: onJob, project_changed: onChanged });

  if (summary === null || !TABS[kind].includes(tab)) {
    return (
      <div className="home">
        <h1>Not found</h1>
        <Link to="/">Back to projects</Link>
      </div>
    );
  }

  const base = kind === "film" ? "films" : "stories";
  const title = summary?.title ?? name;
  return (
    <div className="frame">
      <header className="topbar">
        <Link className="brand" to="/"><span className="mark" aria-hidden="true">AC</span>Agentic Cinema Studio</Link>
        <span className="crumb">{kind === "film" ? "Films" : "Stories"} / {title}</span>
        <nav className="tabs" aria-label="Tabs">
          {TABS[kind].map((t) => (
            <NavLink key={t} to={`/${base}/${encodeURIComponent(name)}/${t}`} className={t === tab ? "active" : ""}>
              {t}
            </NavLink>
          ))}
        </nav>
        <SetupLink />
      </header>
      <HelpOverlay />
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {changed && (
        <div className="changed-bar" role="status">
          <span>Changed on disk — refresh</span>
          <button
            onClick={() => {
              setChanged(false);
              setReloadKey((k) => k + 1);
            }}
          >
            Refresh
          </button>
        </div>
      )}
      <div className="grid" ref={gridRef}>
        <StepSidebar kind={kind} name={name} tab={tab} item={item} reloadKey={reloadKey} />
        <main className="center">
          <div className="center-head">
            <h1>{title}</h1>
            {summary?.status_line && <div className="sub">{summary.status_line}</div>}
          </div>
          {Tab ? (
            <Tab key={tab} kind={kind} name={name} tab={tab} item={item} reloadKey={reloadKey} />
          ) : (
            <TabSlots
              list={<span className="slot-empty">{tab}</span>}
              inspector={<span className="slot-empty">nothing selected</span>}
            />
          )}
        </main>
        <JobsColumn project={{ kind, name }} />
      </div>
    </div>
  );
}
