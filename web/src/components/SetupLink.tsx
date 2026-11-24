import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { getDoctor } from "../api";
import { useEvents } from "../events";

/** "Setup" with a red dot when the machine check finds something missing, "Setup ✓" when it finds nothing missing.
 * Never shows an error: it is only a hint. */
export function SetupLink() {
  const [missing, setMissing] = useState<boolean | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    getDoctor().then(
      (v) => live && setMissing(Array.isArray(v?.checks) ? v.checks.some((c) => c.status === "missing") : null),
      () => {},
    );
    return () => { live = false; };
  }, [tick]);
  const onJob = useCallback((j: { project: unknown; state: string }) => {
    if (j.project === null && ["done", "failed", "cancelled"].includes(j.state)) setTick((t) => t + 1);
  }, []);
  useEvents({ job_updated: onJob });
  return (
    <Link to="/setup" className="setup-link">
      Setup{missing === false && " ✓"}{missing && <span className="dot" aria-label="something is missing" />}
    </Link>
  );
}
