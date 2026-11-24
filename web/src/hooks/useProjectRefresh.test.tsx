import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useProjectRefresh } from "./useProjectRefresh";

class FakeES {
  static last: FakeES;
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
  constructor() { FakeES.last = this; }
  addEventListener(type: string, fn: (e: MessageEvent) => void) { (this.listeners[type] ??= []).push(fn); }
  close() {}
  emit(type: string, data: unknown) {
    this.listeners[type]?.forEach((fn) => fn(new MessageEvent(type, { data: JSON.stringify(data) })));
  }
}

function Probe() {
  const [tick, refresh] = useProjectRefresh("story", "tale");
  return <button data-testid="tick" onClick={refresh}>{tick}</button>;
}
const job = (state: string, kind = "story", name = "tale", id = "j") => ({ id, project: { kind, name }, state });
const tick = () => screen.getByTestId("tick").textContent;

beforeEach(() => vi.stubGlobal("EventSource", FakeES));
afterEach(() => vi.unstubAllGlobals());

describe("useProjectRefresh", () => {
  it("bumps for this project's jobs in any state, including queued and running", () => {
    render(<Probe />);
    for (const [i, state] of ["queued", "running", "done"].entries()) {
      act(() => FakeES.last.emit("job_updated", job(state)));
      expect(tick()).toBe(String(i + 1));
    }
  });

  it("bumps once for repeated updates in the same state, again per job and change", () => {
    render(<Probe />);
    for (let i = 0; i < 3; i++) act(() => FakeES.last.emit("job_updated", job("running")));
    expect(tick()).toBe("1");
    act(() => FakeES.last.emit("job_updated", job("running", "story", "tale", "k")));
    expect(tick()).toBe("2");
    act(() => FakeES.last.emit("job_updated", job("done")));
    expect(tick()).toBe("3");
  });

  it("ignores other projects and kinds", () => {
    render(<Probe />);
    act(() => FakeES.last.emit("job_updated", job("running", "story", "other")));
    act(() => FakeES.last.emit("job_updated", job("done", "film", "tale")));
    act(() => FakeES.last.emit("project_changed", { kind: "story", name: "other" }));
    expect(tick()).toBe("0");
  });

  it("does not bump for outside changes (the frame offers a Refresh button for those)", () => {
    render(<Probe />);
    act(() => FakeES.last.emit("project_changed", { kind: "story", name: "tale" }));
    expect(tick()).toBe("0");
  });

  it("bumps on reconnect and when the page's own action calls refresh, in every hook for the project", () => {
    render(<><Probe /><Probe /></>);
    act(() => FakeES.last.onerror?.());
    act(() => FakeES.last.onopen?.());
    expect(screen.getAllByTestId("tick").map((e) => e.textContent)).toEqual(["1", "1"]);
    act(() => screen.getAllByTestId("tick")[0].click());
    expect(screen.getAllByTestId("tick").map((e) => e.textContent)).toEqual(["2", "2"]);
  });
});
