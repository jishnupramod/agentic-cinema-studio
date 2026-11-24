import { useEffect, useState, type ReactNode } from "react";
import { api, mediaUrl, submitJob } from "../../api";
import { ActionButton } from "../../components/ActionButton";
import { ErrorBanner } from "../../components/ErrorBanner";
import { RevealButton } from "../../components/RevealButton";
import { TabSlots, type TabContext } from "../../components/ProjectFrame";
import { relativeTime } from "../../format";
import { usePendingJobs } from "../../hooks/usePendingJobs";
import { useProjectRefresh } from "../../hooks/useProjectRefresh";
import type { RenderFile, RenderView } from "../../types";

function Player({ title, file, project, children }: {
  title: string; file: RenderFile | null; project: { kind: "story"; name: string }; children: ReactNode;
}) {
  const src = file ? mediaUrl(file.file, file.rendered) : null;
  return (
    <section className="sheet render-card">
      <header className="section-head">
        <h3>{title}</h3>
        {children}
      </header>
      {src && file ? (
        <>
          <div className="player-frame"><video className="preview-player" src={src} controls /></div>
          <p className="muted render-file">
            <span>rendered {relativeTime(file.rendered)}<br /><code>{file.path}</code></span>
            <RevealButton project={project} path={file.path} label={`Show ${title.toLowerCase()} in Finder`} />
          </p>
        </>
      ) : (
        <p className="muted render-empty">No {title.toLowerCase()} yet.</p>
      )}
    </section>
  );
}

export default function StoryRender({ name, reloadKey }: TabContext) {
  const [tick] = useProjectRefresh("story", name);
  const pending = usePendingJobs("story", name);
  const [render, setRender] = useState<RenderView | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    let live = true;
    api.get<RenderView>(`/stories/${encodeURIComponent(name)}/render`).then(
      (r) => live && setRender(r),
      (e) => live && setError(e),
    );
    return () => { live = false; };
  }, [name, reloadKey, tick]);

  const project = { kind: "story" as const, name };
  const inspector = (
    <div className="render-tab">
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      <p className="muted render-lede">The preview is quick and rough, for checking timing; the final is the full-quality video.</p>
      <div className="render-grid">
        <Player title="Preview" file={render?.preview ?? null} project={project}>
          <ActionButton onClick={() => submitJob(project, "story.render_preview", {})} disabled={pending("story.render_preview")}>Render preview</ActionButton>
        </Player>
        <Player title="Final" file={render?.final ?? null} project={project}>
          <ActionButton className="btn btn-primary btn-sm" onClick={() => submitJob(project, "story.render", {})} disabled={pending("story.render")}>Render final</ActionButton>
        </Player>
      </div>
    </div>
  );
  return <TabSlots list={null} inspector={inspector} />;
}
