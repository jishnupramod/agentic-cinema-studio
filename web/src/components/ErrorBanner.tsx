export function ErrorBanner({ error, onDismiss }: { error: unknown; onDismiss?: () => void }) {
  if (!error) return null;
  const text = error instanceof Error ? error.message : String(error);
  return (
    <div className="error-banner" role="alert">
      <span>{text}</span>
      {onDismiss && <button onClick={onDismiss}>Dismiss</button>}
    </div>
  );
}
