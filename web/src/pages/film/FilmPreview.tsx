import { useEffect, useState } from "react";
import { api, mediaUrl, submitJob } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { ErrorBanner } from "../../components/ErrorBanner";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { relativeTime } from "../../format";
import { usePendingJobs } from "../../hooks/usePendingJobs";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { PreviewView } from "../../types";

export default function FilmPreview({ name, reloadKey }: TabContext) {
  const [tick] = useProjectRefresh("film", name);
  const pending = usePendingJobs("film", name);
  const [preview, setPreview] = useState<PreviewView | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    api.get<PreviewView>(`/films/${encodeURIComponent(name)}/preview`).then(
      (p) => live && setPreview(p),
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [name, reloadKey, tick]);

  const src = preview ? mediaUrl(preview.file, preview.rendered) : null;
  const inspector = (
    <div className="render-tab">
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <section className="sheet render-card single">
        <header className="section-head">
          <h3>Preview</h3>
          <ActionButton className="btn btn-primary btn-sm" onClick={() => submitJob({ kind: "film", name }, "film.preview", {})} disabled={pending("film.preview")}>Render preview</ActionButton>
        </header>
        {preview && (src ? (
          <>
            <div className="player-frame"><video className="preview-player" src={src} controls /></div>
            <p className="muted">rendered {relativeTime(preview.rendered ?? 0)}</p>
          </>
        ) : (
          <p className="muted render-empty">No preview yet. Render one to watch the approved shots in order.</p>
        ))}
      </section>
    </div>
  );
  return <TabSlots list={null} inspector={inspector} />;
}
