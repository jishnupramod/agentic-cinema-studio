import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useEvents } from "../events";
import type { Job, ProjectKind } from "../types";

const RANK: Record<Job["state"], number> = { queued: 0, running: 1, done: 2, failed: 2, cancelled: 2 };

/** Adds a job snapshot to the map; an older snapshot (a slow list fetch) never moves a job backwards. */
export function mergeJob(m: Map<string, Job>, j: Job): Map<string, Job> {
  const old = m.get(j.id);
  if (old && RANK[j.state] < RANK[old.state]) return m;
  return new Map(m).set(j.id, j);
}

/**
 * Returns `isPending(kinds, target?)`: whether this project has a queued or running job of one of those kinds
 * (for that target, when given). Buttons use it to stay disabled while the same job is already on its way.
 */
export function usePendingJobs(kind: ProjectKind, name: string) {
  const [jobs, setJobs] = useState<Map<string, Job>>(new Map());
  const [syncs, setSyncs] = useState(0);

  useEffect(() => {
    let live = true;
    api.get<Job[]>("/jobs").then(
      (list) => live && Array.isArray(list) && setJobs((m) => list.reduce(mergeJob, m)),
      () => {},
    );
    return () => { live = false; };
  }, [kind, name, syncs]);

  useEvents({
    job_updated: (j: Job) => setJobs((m) => mergeJob(m, j)),
    reconnected: () => setSyncs((n) => n + 1),
  });

  return useCallback(
    (kinds: string | string[], target: Record<string, string | number> = {}) => {
      const wanted = Array.isArray(kinds) ? kinds : [kinds];
      return [...jobs.values()].some(
        (j) =>
          (j.state === "queued" || j.state === "running") &&
          j.project?.kind === kind && j.project?.name === name &&
          wanted.includes(j.kind) &&
          Object.entries(target).every(([k, v]) => j.target[k] === v),
      );
    },
    [jobs, kind, name],
  );
}
