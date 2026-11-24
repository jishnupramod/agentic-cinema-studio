/** A folder name from a title: lowercase, runs of other characters -> "-", at most 64, "untitled" when empty. */
export function slugify(title: string): string {
  const s = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64).replace(/-+$/, "");
  return s || "untitled";
}

export function elapsed(startedSec: number | null, nowMs: number): string {
  if (startedSec == null) return "00:00";
  const s = Math.max(0, Math.floor(nowMs / 1000 - startedSec));
  const mm = String(Math.floor(s / 60)).padStart(2, "0");
  return `${mm}:${String(s % 60).padStart(2, "0")}`;
}

export function relativeTime(modifiedSec: number, nowMs: number = Date.now()): string {
  const s = Math.max(0, Math.floor(nowMs / 1000 - modifiedSec));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}
