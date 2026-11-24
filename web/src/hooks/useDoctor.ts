import { useCallback, useEffect, useState } from "react";
import { getDoctor } from "../api";
import { useEvents } from "../events";
import type { CheckResult, DoctorView, Job, ProjectKind } from "../types";

type Answer = { kind: ProjectKind; name: string; view: DoctorView | null };
// Every useDoctor hears every answer for its project, so a re-check on the Run tab also updates the step sidebar.
const answerListeners = new Set<(a: Answer) => void>();

/** The project's doctor checks, fetched on open, on recheck() and after a setup job ends. null = not known (loading
 *  or the check failed): callers show nothing then. filmModels: a film's missing film models, else null. */
export function useDoctor(kind: ProjectKind, name: string) {
  const [checks, setChecks] = useState<CheckResult[] | null>(null);
  const [filmModels, setFilmModels] = useState<{ bytes: number; minutes: number } | null>(null);
  const [req, setReq] = useState({ n: 0, fresh: false });
  // Another project: drop the last project's checks now, so they never show under the new name.
  useEffect(() => { setChecks(null); setFilmModels(null); }, [kind, name]);
  useEffect(() => {
    const listener = (a: Answer) => {
      if (a.kind !== kind || a.name !== name) return;
      setChecks(Array.isArray(a.view?.checks) ? a.view.checks : null);
      setFilmModels(a.view?.film_models && typeof a.view.film_models.bytes === "number" ? a.view.film_models : null);
    };
    answerListeners.add(listener);
    return () => { answerListeners.delete(listener); };
  }, [kind, name]);
  useEffect(() => {
    let live = true;
    const answer = (view: DoctorView | null) => { if (live) answerListeners.forEach((l) => l({ kind, name, view })); };
    getDoctor({ kind, name }, req.fresh).then(answer, () => answer(null));
    return () => { live = false; };
  }, [kind, name, req]);
  const recheck = useCallback(() => setReq((r) => ({ n: r.n + 1, fresh: true })), []);
  useEvents({
    job_updated: (j: Job) => {
      if (j.project === null && ["done", "failed", "cancelled"].includes(j.state)) setReq((r) => ({ n: r.n + 1, fresh: false }));
    },
  });
  return { checks, filmModels, recheck };
}
