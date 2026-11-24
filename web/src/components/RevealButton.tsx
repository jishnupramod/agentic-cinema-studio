import type { ReactNode } from "react";
import { ApiError, revealInFinder } from "../api";
import type { ProjectKind } from "../types";
import { ActionButton } from "./ActionButton";

const reveal = async (project: { kind: ProjectKind; name: string }, path: string) => {
  try {
    await revealInFinder(project.kind, project.name, path);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) throw new Error("That file isn't there any more. Make it again, then try once more.");
    throw e;
  }
};

/** Shows `path` (relative to the project folder) in Finder; a refusal is shown under the button. */
export function RevealButton({ project, path, label, children, className }: {
  project: { kind: ProjectKind; name: string };
  path: string;
  label?: string;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <ActionButton className={className} onClick={() => reveal(project, path)}
      aria-label={label} title={`Show ${path} in Finder`}>
      {children ?? "Show in Finder"}
    </ActionButton>
  );
}
