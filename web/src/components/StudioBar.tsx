import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { SetupLink } from "./SetupLink";

/** The top bar of the pages outside a project (Home, New, Setup): the same look as the project frame's bar. */
export function StudioBar({ crumb, setup = true }: { crumb?: ReactNode; setup?: boolean }) {
  return (
    <header className="topbar">
      <Link className="brand" to="/"><span className="mark" aria-hidden="true">AC</span>Agentic Cinema Studio</Link>
      {crumb && <span className="crumb">{crumb}</span>}
      {setup && <nav className="tabs" aria-label="Studio"><SetupLink /></nav>}
    </header>
  );
}
