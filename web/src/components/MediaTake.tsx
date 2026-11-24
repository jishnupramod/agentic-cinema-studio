import { useRef, useState, type ReactNode } from "react";
import { mediaUrl } from "../api";
import { Lightbox } from "./Lightbox";

export type MediaKind = "image" | "video" | "audio";

/**
 * One take: a thumbnail (click opens a lightbox) or a native player, with chips and any actions as children.
 * The card takes focus (tab or click; focus anywhere inside counts); Space then plays or pauses a video/audio take.
 */
export function MediaTake({
  kind, url, version, label, chips, selected, onFocus, onOpen, children,
}: {
  kind: MediaKind;
  url: string | null;
  version?: string | number | null;
  label: string;
  chips?: ReactNode;
  selected?: boolean;
  onFocus?: () => void;
  /** Replaces the built-in large view when an image thumbnail is clicked (e.g. to pick two for comparing). */
  onOpen?: () => void;
  children?: ReactNode;
}) {
  const [zoom, setZoom] = useState(false);
  const player = useRef<HTMLMediaElement>(null);
  const src = mediaUrl(url, version);

  return (
    <div
      className={"take" + (selected ? " selected" : "")}
      data-testid="take"
      data-take={label}
      tabIndex={0}
      onFocus={() => onFocus?.()}
      onKeyDown={(e) => {
        if (e.key === " " && e.target === e.currentTarget && player.current) {
          e.preventDefault();
          if (player.current.paused) void player.current.play()?.catch?.(() => {});
          else player.current.pause();
        }
      }}
    >
      <div className="take-media">
        {!src ? (
          <div className="take-empty">no file</div>
        ) : kind === "image" ? (
          <button className="thumb-btn" aria-label={`Open ${label}`} onClick={() => (onOpen ? onOpen() : setZoom(true))}>
            <img src={src} alt={label} loading="lazy" />
          </button>
        ) : kind === "video" ? (
          <video ref={player as React.RefObject<HTMLVideoElement>} src={src} controls preload="metadata" />
        ) : (
          <audio ref={player as React.RefObject<HTMLAudioElement>} src={src} controls preload="metadata" />
        )}
      </div>
      <div className="take-head">
        <strong>{label}</strong>
        {chips}
      </div>
      {children}
      {zoom && src && <Lightbox images={[{ url: src, label }]} onClose={() => setZoom(false)} />}
    </div>
  );
}
