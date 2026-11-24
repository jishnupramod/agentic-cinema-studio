import { useState, type ReactNode } from "react";
import { ApiError } from "../api";

/**
 * Runs an async action: disabled while it runs, the error shown inline under the button. When the server refuses
 * with `can_force` and `onForce` is given, an "<forceLabel>" button retries.
 */
export function ActionButton({
  onClick,
  onForce,
  forceLabel = "Approve anyway",
  disabled,
  children,
  className = "btn btn-secondary btn-sm",
  ...rest
}: {
  onClick: () => Promise<unknown>;
  onForce?: () => Promise<unknown>;
  forceLabel?: string;
  disabled?: boolean;
  children: ReactNode;
  "data-action"?: string;
  "aria-label"?: string;
  title?: string;
  className?: string;
}) {
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const run = async (fn: () => Promise<unknown>) => {
    setRunning(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(e);
    } finally {
      setRunning(false);
    }
  };
  const message = error == null ? null : error instanceof Error ? error.message : String(error);
  const forceable = error instanceof ApiError && error.canForce && !!onForce;

  return (
    <span className="action">
      <button className={className} disabled={disabled || running} onClick={() => run(onClick)} {...rest}>
        {children}
      </button>
      {message && (
        <span className="action-error" role="alert">
          {message}
          {forceable && (
            <button className="btn btn-secondary btn-sm" disabled={running} onClick={() => run(onForce!)}>
              {forceLabel}
            </button>
          )}
        </span>
      )}
    </span>
  );
}
