import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { useEvents } from "../events";
import type { Chain, ProjectKind, StagesView } from "../types";
import { useProjectRefresh } from "./useProjectRefresh";

/**
 * The project's stages, its next step and its chain. Refetches when the project's data changes because of this page
 * (jobs changing state), when `reloadKey` changes, and when the project's chain is updated.
 */
export function useStages(kind: ProjectKind, name: string, reloadKey = 0): { view: StagesView | null; reload: () => void; error: unknown } {
  const [tick] = useProjectRefresh(kind, name);
  const [chainTick, setChainTick] = useState(0);
  const [manual, setManual] = useState(0);
  const [view, setView] = useState<StagesView | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEvents({
    chain_updated: (c: Chain) => {
      if (c.project.kind === kind && c.project.name === name) setChainTick((t) => t + 1);
    },
  });

  useEffect(() => {
    let live = true;
    const base = kind === "film" ? "films" : "stories";
    api.get<StagesView>(`/${base}/${encodeURIComponent(name)}/stages`).then(
      (v) => { if (live) { setView(v); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [kind, name, reloadKey, tick, chainTick, manual]);

  useEffect(() => { setView(null); }, [kind, name]);

  const reload = useCallback(() => setManual((n) => n + 1), []);
  return { view, reload, error };
}
