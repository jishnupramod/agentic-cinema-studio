import { useEffect, useRef } from "react";

export interface KeyBinding {
  run: (e: KeyboardEvent) => void;
  /** Short description for the help overlay. */
  label: string;
}
export type KeyBindings = Record<string, KeyBinding>;

// Every enabled useKeyboard registers its bindings here so the help overlay can list what is live right now.
const registry = new Map<symbol, { current: KeyBindings }>();

/** The currently active bindings as key -> label (later registrations win a clash). */
export function activeBindings(): Record<string, string> {
  const out: Record<string, string> = {};
  registry.forEach((b) => {
    for (const [key, binding] of Object.entries(b.current)) out[key] = binding.label;
  });
  return out;
}

function inMediaElement(t: EventTarget | null): boolean {
  return t instanceof HTMLElement && ["VIDEO", "AUDIO"].includes(t.tagName);
}

function typing(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  return t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName);
}

/**
 * Keys are `KeyboardEvent.key` values ("ArrowUp", "Escape", " "); single letters match either case.
 * Ignored while typing in a field, in a focused video/audio player (its own keys), for events something already
 * handled (defaultPrevented), or with Ctrl/Meta/Alt held.
 */
export function useKeyboard(bindings: KeyBindings, enabled = true) {
  const ref = useRef(bindings);
  ref.current = bindings;
  useEffect(() => {
    if (!enabled) return;
    const id = Symbol("keyboard");
    registry.set(id, ref);
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target) || inMediaElement(e.target) || e.defaultPrevented) return;
      const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      ref.current[key]?.run(e);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      registry.delete(id);
    };
  }, [enabled]);
}
