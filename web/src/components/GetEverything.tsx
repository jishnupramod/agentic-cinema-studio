import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, setupStories } from "../api";
import { ErrorBanner } from "./ErrorBanner";

type Ask = { line: string } | { refused: string };

/**
 * "Get everything for stories": one confirmation with the size and time from the server, then the story models, the
 * voice runtime and Stable Audio queued as their own jobs. `signIn`: the doctor's Stable Audio row is missing or warns,
 * so the Hugging Face sign-in is still to do after the download. `onSetup`: shown on the Setup page itself, so it
 * points at Working on rather than sending you to Setup.
 */
export function GetEverything({ signIn, onSetup = false }: { signIn: boolean; onSetup?: boolean }) {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [queued, setQueued] = useState<number | null>(null);
  const [allHere, setAllHere] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const firstAction = useRef<HTMLElement | null>(null);

  // Focus goes into the dialog (on its first action) so Escape and Tab work straight away.
  useEffect(() => {
    if (ask) firstAction.current?.focus();
  }, [ask]);

  const open = async () => {
    setError(null);
    setBusy(true);
    try {
      // Without confirm the server always answers 409 with the size and time; a 201 here would be unexpected.
      await setupStories(false);
    } catch (e) {
      const d = e instanceof ApiError && e.status === 409 ? (e.data as { bytes?: unknown; minutes?: unknown }) : null;
      if (d && d.bytes === 0) {
        setAllHere(true);
      } else if (d && typeof d.bytes === "number" && typeof d.minutes === "number") {
        const m = d.minutes;
        setAsk({ line: `This downloads about ${(d.bytes / 1e9).toFixed(1)} GB — about ${m} minute${m === 1 ? "" : "s"} on a fast connection.` });
      } else if (e instanceof ApiError && e.status === 409) {
        setAsk({ refused: e.message });
      } else {
        setError(e);
      }
    } finally {
      setBusy(false);
    }
  };

  const go = async () => {
    setBusy(true);
    try {
      const r = await setupStories(true);
      setQueued(Array.isArray(r?.jobs) ? r.jobs.length : 0);
      setAsk(null);
    } catch (e) {
      setAsk(null);
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  const follow = (n: number) => {
    const what = `${n} download${n === 1 ? "" : "s"} queued — follow ${n === 1 ? "it" : "them"}`;
    return onSetup ? <>{what} in Working on.</> : <>{what} on <Link to="/setup">Setup</Link>.</>;
  };

  return (
    <>
      <ErrorBanner error={error} onDismiss={() => setError(null)} />
      {queued !== null ? (
        <p className="queued-line">{follow(queued)}</p>
      ) : allHere ? (
        <p className="queued-line">Everything for stories is already downloaded.</p>
      ) : (
        <button className="btn btn-primary" onClick={open} disabled={busy}>Get everything for stories</button>
      )}
      {ask && (
        <div className="modal-back" onKeyDown={(e) => e.key === "Escape" && setAsk(null)}>
          <div className="confirm sheet" role="dialog" aria-modal="true" aria-labelledby="get-everything-title">
            <h2 id="get-everything-title">Get everything for stories</h2>
            {"line" in ask ? (
              <>
                <p>The picture and music models, the voice runtime and Stable Audio.</p>
                <p className="confirm-size">{ask.line}</p>
                {signIn && <p className="muted">Stable Audio also needs a free Hugging Face sign-in, on the Setup page.</p>}
                <div className="confirm-actions">
                  <button ref={(el) => { firstAction.current = el; }} className="btn btn-primary" onClick={go}
                          disabled={busy}>Download</button>
                  <button className="btn btn-secondary" onClick={() => setAsk(null)}>Not now</button>
                </div>
              </>
            ) : (
              <>
                <p className="field-error">{ask.refused}</p>
                <div className="confirm-actions">
                  {!onSetup && (
                    <Link ref={(el) => { firstAction.current = el; }} className="btn btn-primary" to="/setup">Open Setup</Link>
                  )}
                  <button ref={onSetup ? (el) => { firstAction.current = el; } : undefined} className="btn btn-secondary"
                          onClick={() => setAsk(null)}>Not now</button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}

/** The doctor's Stable Audio row still wants the Hugging Face sign-in (missing or warns; skipped means sound is off). */
export const needsSignIn = (checks: { id: string; status: string }[] | null | undefined) =>
  checks?.some((c) => c.id === "stable-audio" && (c.status === "missing" || c.status === "warn")) ?? false;
