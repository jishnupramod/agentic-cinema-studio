import { useState } from "react";
import { activeBindings, useKeyboard } from "../hooks/useKeyboard";

const KEY_NAMES: Record<string, string> = {
  ArrowUp: "↑", ArrowDown: "↓", ArrowLeft: "←", ArrowRight: "→", " ": "Space", Escape: "Esc",
};

/** Lists the keys live on the current page. Owns `?` (toggle) and Esc (close). Mount once per page. */
export function HelpOverlay() {
  const [open, setOpen] = useState(false);
  useKeyboard({ "?": { run: () => setOpen((o) => !o), label: "show or hide this help" } });
  useKeyboard({ Escape: { run: () => setOpen(false), label: "close" } }, open);
  if (!open) return null;
  const rows = Object.entries(activeBindings()).sort(([a], [b]) => a.localeCompare(b));
  return (
    <div className="modal-back" onClick={() => setOpen(false)}>
      <div role="dialog" aria-label="Keyboard shortcuts" className="modal help" onClick={(e) => e.stopPropagation()}>
        <header>
          <strong>Keyboard shortcuts</strong>
          <button className="btn btn-secondary btn-sm" onClick={() => setOpen(false)}>Close</button>
        </header>
        <dl className="facts help-keys">
          {rows.map(([key, label]) => (
            <div key={key} className="help-row">
              <dt><kbd>{KEY_NAMES[key] ?? key}</kbd></dt>
              <dd>{label}</dd>
            </div>
          ))}
          <div className="help-row">
            <dt><kbd>⌘/Ctrl+Enter</kbd></dt>
            <dd>save the open edit form</dd>
          </div>
          <div className="help-row">
            <dt><kbd>Esc</kbd></dt>
            <dd>cancel the open edit form</dd>
          </div>
        </dl>
      </div>
    </div>
  );
}
