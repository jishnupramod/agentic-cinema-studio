import { useEffect, useId, useRef, type CSSProperties, type ReactNode } from "react";
import { mediaUrl } from "../api";
import { useKeyboard } from "../hooks/useKeyboard";

/** One storyboard panel as the board shows it; the Beats and Shots tabs adapt their rows to this. */
export interface Panel {
  id: string;
  /** "Beat 11", or a shot's id. */
  heading: string;
  thumb: string | null;
  /** Shown in place of a picture: a card's title, else "No picture yet". */
  placeholder?: string;
  /** The narration line (beats) or the action (shots), in the body face. */
  line: string | null;
  /** Claude's pencilled note: a review problem or "approved ✓". */
  note: string | null;
  needsYou: boolean;
  /** Small status tags beside the heading (stale, making…, failed). */
  tags?: ReactNode;
}

const FLAG_TAGS: Record<string, [string, string]> = {
  running: ["run", "making…"],
  failed: ["bad", "failed"],
  stale: ["stale", "stale"],
};

/** The status tags for a row's flags; "needs you" is the panel's red treatment, not a tag. */
export function flagTags(flags: string[]): ReactNode {
  const shown = flags.filter((f) => FLAG_TAGS[f]);
  if (shown.length === 0) return null;
  return shown.map((f) => <span key={f} className={"chip " + FLAG_TAGS[f][0]}>{FLAG_TAGS[f][1]}</span>);
}

function PanelCard({
  panel, selected, onOpen, actions,
}: {
  panel: Panel;
  selected: boolean;
  onOpen: () => void;
  actions?: ReactNode;
}) {
  const id = useId();
  const src = mediaUrl(panel.thumb);
  const described = [panel.needsYou && `${id}-need`, panel.line && `${id}-line`, panel.note && `${id}-note`]
    .filter(Boolean).join(" ") || undefined;
  return (
    <article className={"panel" + (panel.needsYou ? " need" : "") + (selected ? " selected" : "")}>
      <button
        type="button"
        className="panel-open"
        aria-label={panel.heading}
        aria-describedby={described}
        aria-current={selected ? "true" : undefined}
        onClick={onOpen}
      >
        <div className="pic">
          {src ? <img src={src} alt="" loading="lazy" /> : <span className="pic-empty">{panel.placeholder ?? "No picture yet"}</span>}
        </div>
        <div className="panel-head">
          <span className="n">{panel.heading}</span>
          {panel.needsYou && <span id={`${id}-need`} className="visually-hidden">needs you</span>}
          {panel.tags}
        </div>
        {panel.line && <div id={`${id}-line`} className="panel-line">{panel.line}</div>}
        {panel.note && (
          <div id={`${id}-note`} className={panel.needsYou ? "note-need" : "note"} title={panel.note}>{panel.note}</div>
        )}
      </button>
      {panel.needsYou && actions && <div className="panel-acts">{actions}</div>}
    </article>
  );
}

/**
 * The storyboard: one sheet per beat or shot, picture first. With nothing open it fills the centre as a grid
 * (`strip` off); with one open it runs down the list column. ↑/↓ move the selection, as in a list.
 */
export function Storyboard({
  panels, selectedId, onSelect, actions, strip = false, aspect,
}: {
  panels: Panel[];
  selectedId: string | undefined;
  onSelect: (id: string) => void;
  /** The buttons on a panel that needs you (Pick a take, Redraw). */
  actions?: (panel: Panel) => ReactNode;
  strip?: boolean;
  /** The pictures' shape as a CSS ratio ("16 / 9"), so a vertical story is not cropped to landscape. */
  aspect?: string;
}) {
  const step = (by: number) => {
    if (panels.length === 0) return;
    const at = panels.findIndex((p) => p.id === selectedId);
    const next = at < 0 ? (by > 0 ? 0 : panels.length - 1) : Math.max(0, Math.min(panels.length - 1, at + by));
    onSelect(panels[next].id);
  };
  useKeyboard({
    ArrowUp: { run: (e) => { e.preventDefault(); step(-1); }, label: "previous item" },
    ArrowDown: { run: (e) => { e.preventDefault(); step(1); }, label: "next item" },
  });
  // The open panel stays in view in the list column (it may be far down a long story).
  const list = useRef<HTMLUListElement>(null);
  useEffect(() => {
    if (!strip || !selectedId) return;
    list.current?.querySelector(".panel.selected")?.scrollIntoView?.({ block: "center" });
  }, [strip, selectedId, panels.length]);
  const [w, h] = (aspect ?? "").split("/").map((n) => parseFloat(n));
  const portrait = w > 0 && h > 0 && w < h;
  return (
    <ul
      ref={list}
      className={"board" + (strip ? " strip" : "") + (portrait ? " portrait" : "")}
      aria-label="Storyboard"
      style={aspect ? ({ "--pic-aspect": aspect } as CSSProperties) : undefined}
    >
      {panels.map((p) => (
        <li key={p.id}>
          <PanelCard panel={p} selected={p.id === selectedId} onOpen={() => onSelect(p.id)} actions={actions?.(p)} />
        </li>
      ))}
    </ul>
  );
}
