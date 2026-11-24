import { useKeyboard } from "../hooks/useKeyboard";

/**
 * Large view of one image, or two side by side (compare), on a dark ink surround so pictures are judged on neutral
 * dark rather than the paper. Esc, the backdrop or Close dismiss it.
 */
export function Lightbox({ images, onClose }: { images: { url: string; label: string }[]; onClose: () => void }) {
  useKeyboard({ Escape: { run: onClose, label: "close" } });
  const label = images.map((i) => i.label).join(" vs ");
  return (
    <div className="modal-back dark" onClick={onClose}>
      <div role="dialog" aria-label={label} className="lightbox ink-surround" onClick={(e) => e.stopPropagation()}>
        <div className="lightbox-images">
          {images.map((i) => (
            <figure key={i.label}>
              <img src={i.url} alt={i.label} />
              {images.length > 1 && <figcaption>{i.label}</figcaption>}
            </figure>
          ))}
        </div>
        <button className="btn btn-secondary btn-sm" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}
