import { useCallback, useEffect, useState } from "react";

/** Tracks unsaved edits: guard() asks before discarding them, and the browser warns on unload. */
export function useEditGuard() {
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);
  const guard = useCallback(
    (go: () => void) => {
      if (dirty && !window.confirm("Discard your changes?")) return;
      go();
    },
    [dirty],
  );
  return { dirty, setDirty, guard };
}
