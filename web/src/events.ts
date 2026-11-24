import { useEffect, useRef, useState } from "react";
import type { Chain, Job } from "./types";

export interface EventHandlers {
  job_updated?(j: Job): void;
  project_changed?(p: { kind: string; name: string }): void;
  chain_updated?(c: Chain): void;
  /** The stream came back after a drop; events may have been missed, so refetch. */
  reconnected?(): void;
}
export type ConnectionState = "connecting" | "open" | "closed";

// One EventSource shared by every subscriber; the browser reconnects on its own.
const subscribers = new Set<{ current: EventHandlers }>();
const stateListeners = new Set<(s: ConnectionState) => void>();
let source: EventSource | null = null;
let state: ConnectionState = "closed";
let dropped = false;

function setState(s: ConnectionState) {
  state = s;
  stateListeners.forEach((l) => l(s));
}

function parse<T>(e: Event): T | null {
  try {
    return JSON.parse((e as MessageEvent).data) as T;
  } catch {
    return null;
  }
}

function open() {
  if (source || typeof EventSource === "undefined") return;
  setState("connecting");
  const es = new EventSource("/api/events");
  source = es;
  es.onopen = () => {
    setState("open");
    if (dropped) {
      dropped = false;
      subscribers.forEach((s) => s.current.reconnected?.());
    }
  };
  es.onerror = () => {
    dropped = true;
    setState(es.readyState === 2 ? "closed" : "connecting");
  };
  es.addEventListener("job_updated", (e) => {
    const job = parse<Job>(e);
    if (job) subscribers.forEach((s) => s.current.job_updated?.(job));
  });
  es.addEventListener("chain_updated", (e) => {
    const chain = parse<Chain>(e);
    if (chain) subscribers.forEach((s) => s.current.chain_updated?.(chain));
  });
  es.addEventListener("project_changed", (e) => {
    const p = parse<{ kind: string; name: string }>(e);
    if (p) subscribers.forEach((s) => s.current.project_changed?.(p));
  });
}

function closeIfIdle() {
  if (subscribers.size === 0 && source) {
    source.close();
    source = null;
    dropped = false;
    setState("closed");
  }
}

export function useEvents(handlers: EventHandlers): ConnectionState {
  const ref = useRef(handlers);
  ref.current = handlers;
  const [conn, setConn] = useState<ConnectionState>(state);
  useEffect(() => {
    subscribers.add(ref);
    stateListeners.add(setConn);
    open();
    setConn(state);
    return () => {
      subscribers.delete(ref);
      stateListeners.delete(setConn);
      closeIfIdle();
    };
  }, []);
  return conn;
}
