import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { StoryInputsView } from "../types";
import { useProjectRefresh } from "./useProjectRefresh";

/** A story's inputs and whether they can still be edited; refetches when the project changes or on reload(). */
export function useStoryInputs(name: string, enabled: boolean, reloadKey = 0) {
  const [tick] = useProjectRefresh("story", name);
  const [manual, setManual] = useState(0);
  const [view, setView] = useState<StoryInputsView | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    api.get<StoryInputsView>(`/stories/${encodeURIComponent(name)}/inputs`).then(
      (v) => { if (live) { setView(v); setError(null); } },
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [name, enabled, reloadKey, tick, manual]);

  useEffect(() => { setView(null); }, [name]);

  const reload = useCallback(() => setManual((n) => n + 1), []);
  return { view, reload, error };
}
