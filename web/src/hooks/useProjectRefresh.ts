import { useCallback, useEffect, useRef, useState } from "react";
import { useEvents } from "../events";
import type { Job, ProjectKind } from "../types";

// Every refresh counter for a project hears about the page's own actions, so the top bar and the tabs stay in step.
const actionListeners = new Set<(kind: ProjectKind, name: string) => void>();

/**
 * A counter that bumps when this project's data changed because of something this page did: one of its jobs changing
 * state (once per change; starting included, so busy flags follow), the event stream coming back, or the returned
 * `refresh()` being called after an action. Outside changes (`project_changed`) do not bump it: the frame offers a
 * Refresh button for those. Put it in an effect's dependencies to refetch.
 */
export function useProjectRefresh(kind: ProjectKind, name: string): [number, () => void] {
  const [tick, setTick] = useState(0);
  const bump = useCallback(() => setTick((t) => t + 1), []);
  const seen = useRef(new Map<string, string>());
  useEffect(() => {
    const listener = (k: ProjectKind, n: string) => {
      if (k === kind && n === name) bump();
    };
    actionListeners.add(listener);
    return () => { actionListeners.delete(listener); };
  }, [kind, name, bump]);
  useEvents({
    job_updated: (j: Job) => {
      if (j.project?.kind !== kind || j.project?.name !== name) return;
      // The server re-sends a running job about once a second (log tail); only a state change matters here.
      if (seen.current.get(j.id) === j.state) return;
      seen.current.set(j.id, j.state);
      bump();
    },
    reconnected: bump,
  });
  const refresh = useCallback(() => actionListeners.forEach((l) => l(kind, name)), [kind, name]);
  return [tick, refresh];
}
