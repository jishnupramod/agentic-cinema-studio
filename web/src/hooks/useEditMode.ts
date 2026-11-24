import { useEffect, useState } from "react";
import type { EditResponse } from "../types";
import { useEditGuard } from "./useEditGuard";
import { useKeyboard } from "./useKeyboard";

/** What a save changed and what to look at next, for the inspector's notes area. */
export const editNotes = (r: EditResponse<unknown>): string[] => [...r.effects, ...r.notes];

/**
 * Edit state of one inspector: whether the form is open, the unsaved-changes guard, and the `e` key.
 * `resetKey` identifies the selected item; the form closes when it changes.
 */
export function useEditMode(canEdit: boolean, resetKey: string, openByDefault = false) {
  const { dirty, setDirty, guard } = useEditGuard();
  const [editing, setEditing] = useState(openByDefault);
  useEffect(() => setEditing(openByDefault), [resetKey, openByDefault]);
  useKeyboard({ e: { run: () => setEditing(true), label: "edit" } }, canEdit && !editing);
  return { dirty, setDirty, guard, editing, open: () => setEditing(true), close: () => setEditing(false) };
}
