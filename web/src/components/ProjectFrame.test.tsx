import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act, useEffect, useState } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { useProjectRefresh } from "../hooks/useProjectRefresh";
import { TabSlots } from "./ProjectFrame";

class FakeES {
  static last: FakeES;
  listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor() { FakeES.last = this; }
  addEventListener(n: string, f: (e: MessageEvent) => void) { (this.listeners[n] ??= []).push(f); }
  close() {}
  emit(n: string, data: unknown) { this.listeners[n]?.forEach((f) => f({ data: JSON.stringify(data) } as MessageEvent)); }
}

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;
const projects = [{ kind: "film", name: "demo", title: "Demo Film", thumb: null, status_line: "0/2 shots approved", modified: 1 }];
const storyProjects = [{ kind: "story", name: "tale", title: "The Tale", thumb: null, status_line: "", modified: 1 }];

function open(path: string) {
  vi.stubGlobal("fetch", vi.fn(async (p: string) => new Response(JSON.stringify(p === "/api/jobs" ? [] : projects))));
  render(<MemoryRouter initialEntries={[path]} future={future}><App filmTab={() => <TabSlots list={null} inspector={null} />} /></MemoryRouter>);
}

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

describe("ProjectFrame", () => {
  it("shows the title, tabs and status line, with the Working on column", async () => {
    open("/films/demo/shots");
    expect(await screen.findByText("Demo Film")).toBeInTheDocument();
    expect(screen.getByText("0/2 shots approved")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "preview" })).toHaveAttribute("href", "/films/demo/preview");
    expect(screen.getByRole("complementary", { name: "Working on" })).toBeInTheDocument();
  });

  it("has a top bar with the AC mark, the product name and a breadcrumb", async () => {
    open("/films/demo/shots");
    await screen.findByText("Demo Film");
    const bar = screen.getByRole("banner");
    expect(within(bar).getByRole("link", { name: /Agentic Cinema Studio/ })).toHaveAttribute("href", "/");
    expect(within(bar).getByText("AC")).toBeInTheDocument();
    expect(within(bar).getByText("Films / Demo Film")).toBeInTheDocument();
    expect(within(bar).getByRole("link", { name: /Setup/ })).toHaveAttribute("href", "/setup");
  });

  it("says Stories in a story's breadcrumb", async () => {
    vi.stubGlobal("fetch", vi.fn(async (p: string) => new Response(JSON.stringify(p === "/api/jobs" ? [] : storyProjects))));
    render(<MemoryRouter initialEntries={["/stories/tale/beats"]} future={future}><App storyTab={() => <TabSlots list={null} inspector={null} />} /></MemoryRouter>);
    expect(await screen.findByText("Stories / The Tale")).toBeInTheDocument();
  });

  it("offers a refresh for outside changes only", async () => {
    open("/films/demo/shots");
    await screen.findByText("Demo Film");
    act(() => FakeES.last.emit("project_changed", { kind: "film", name: "other" }));
    expect(screen.queryByRole("status")).toBeNull();
    act(() => FakeES.last.emit("project_changed", { kind: "film", name: "demo" }));
    expect(screen.getByRole("status")).toHaveTextContent("Changed on disk");
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("does not offer a refresh right after a job of its own", async () => {
    open("/films/demo/shots");
    await screen.findByText("Demo Film");
    const j = { id: "j", kind: "film.keyframe", project: { kind: "film", name: "demo" }, target: {}, label: "x", argv: [], state: "done", created: 1, started: 1, finished: 2, exit_code: 0, log_tail: [], error: null };
    await act(async () => FakeES.last.emit("job_updated", j));
    act(() => FakeES.last.emit("project_changed", { kind: "film", name: "demo" }));
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("outside changes show the bar without refetching; Refresh refetches the tab and the status line", async () => {
    const fetched: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (p: string) => {
      fetched.push(p);
      return new Response(JSON.stringify(p === "/api/jobs" ? [] : projects));
    }));
    const Tab = ({ reloadKey }: { reloadKey: number }) => {
      const [t] = useProjectRefresh("film", "demo");
      useEffect(() => { void fetch("/api/probe"); }, [reloadKey, t]);
      return <TabSlots list={null} inspector={null} />;
    };
    render(<MemoryRouter initialEntries={["/films/demo/shots"]} future={future}><App filmTab={Tab as any} /></MemoryRouter>);
    await screen.findByText("Demo Film");
    const count = (path: string) => fetched.filter((p) => p === path).length;
    expect([count("/api/probe"), count("/api/projects")]).toEqual([1, 1]);
    act(() => FakeES.last.emit("project_changed", { kind: "film", name: "demo" }));
    expect(screen.getByRole("status")).toHaveTextContent("Changed on disk");
    expect([count("/api/probe"), count("/api/projects")]).toEqual([1, 1]);
    await userEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByText("Demo Film");
    expect([count("/api/probe"), count("/api/projects")]).toEqual([2, 2]);
  });

  it("refreshes the status line when one of this project's jobs changes state", async () => {
    open("/films/demo/shots");
    await screen.findByText("Demo Film");
    const fetchMock = fetch as unknown as ReturnType<typeof vi.fn>;
    const before = fetchMock.mock.calls.filter((c) => c[0] === "/api/projects").length;
    const j = { id: "j", kind: "film.keyframe", project: { kind: "film", name: "demo" }, target: {}, label: "x", argv: [], state: "done", created: 1, started: 1, finished: 2, exit_code: 0, log_tail: [], error: null };
    act(() => FakeES.last.emit("job_updated", j));
    await screen.findByText("Demo Film");
    expect(fetchMock.mock.calls.filter((c) => c[0] === "/api/projects").length).toBe(before + 1);
  });

  it("says not found for unknown routes, projects and tabs", async () => {
    open("/nowhere");
    expect(await screen.findByText("Not found")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to projects/i })).toHaveAttribute("href", "/");
  });

  it("says not found for a tab the project kind lacks", async () => {
    open("/films/demo/beats");
    expect(await screen.findByText("Not found")).toBeInTheDocument();
  });
});

describe("ProjectFrame tab component", () => {
  it("shares state between list and inspector and survives switching tabs", async () => {
    const Tab = ({ tab }: { tab: string }) => {
      const [n, setN] = useState(0);
      return (
        <TabSlots
          list={<button onClick={() => setN(n + 1)}>bump {tab}</button>}
          inspector={<span>count {n}</span>}
        />
      );
    };
    vi.stubGlobal("fetch", vi.fn(async (p: string) => new Response(JSON.stringify(p === "/api/jobs" ? [] : projects))));
    render(<MemoryRouter initialEntries={["/films/demo/shots"]} future={future}><App filmTab={Tab as any} /></MemoryRouter>);
    await userEvent.click(await screen.findByRole("button", { name: "bump shots" }));
    expect(screen.getByText("count 1")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "cast" }));
    expect(await screen.findByRole("button", { name: "bump cast" })).toBeInTheDocument();
    expect(screen.getByText("count 0")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "preview" }));
    expect(await screen.findByRole("button", { name: "bump preview" })).toBeInTheDocument();
  });
});

describe("ProjectFrame step sidebar", () => {
  const stages = {
    stages: [
      { id: "board", label: "Storyboard", state: "done", skipped: false, detail: "", job: null, job_options: {}, options: [], approve_job: null, running: false, last_job: null },
      { id: "images", label: "Pictures", state: "needs_you", skipped: false, detail: "approve a take for: b011", job: null, job_options: {}, options: [], approve_job: null, running: false, last_job: null },
      { id: "music", label: "Music", state: "ready", skipped: false, detail: "", job: "story.music", job_options: {}, options: [], approve_job: null, running: true, last_job: null },
      { id: "sound", label: "Sound", state: "off", skipped: true, detail: "Skipped: install Stable Audio on Setup to add sound.", job: null, job_options: {}, options: [], approve_job: null, running: false, last_job: null },
      { id: "render", label: "Render", state: "blocked", skipped: false, detail: "", job: null, job_options: {}, options: [], approve_job: null, running: false, last_job: null },
    ],
    next: { stage: "images", label: "Pictures", why: "pick", needs_you: true, job: null, job_options: {}, approve_job: null },
    chain: null,
  };

  it("shows the steps on the Beats tab, linking each to the Run tab, with Run until it needs me", async () => {
    vi.stubGlobal("fetch", vi.fn(async (p: string) => new Response(JSON.stringify(
      p === "/api/jobs" ? [] : p === "/api/stories/tale/stages" ? stages : p.startsWith("/api/stories/tale/doctor") ? { checks: [] } : storyProjects))));
    render(<MemoryRouter initialEntries={["/stories/tale/beats"]} future={future}><App storyTab={() => <TabSlots list={<span>beat list</span>} inspector={null} />} /></MemoryRouter>);
    const side = await screen.findByRole("navigation", { name: "Steps" });
    expect(await within(side).findByRole("link", { name: /Pictures/ })).toHaveAttribute("href", "/stories/tale/run/images");
    expect(within(side).getByRole("link", { name: /Pictures/ })).toHaveClass("need");
    expect(within(side).getByRole("link", { name: /Pictures/ })).toHaveTextContent("1 for you");
    expect(within(side).getByRole("link", { name: /Music/ })).toHaveTextContent("making…");
    expect(within(side).getByRole("link", { name: /Storyboard/ })).toHaveTextContent("✓");
    expect(within(side).getByRole("button", { name: "Run until it needs me" })).toHaveClass("btn-primary");
    expect(screen.getByText("beat list")).toBeInTheDocument();
  });

  it("marks skipped sound as skipped, with a link to set it up", async () => {
    vi.stubGlobal("fetch", vi.fn(async (p: string) => new Response(JSON.stringify(
      p === "/api/jobs" ? [] : p === "/api/stories/tale/stages" ? stages : p.startsWith("/api/stories/tale/doctor") ? { checks: [] } : storyProjects))));
    render(<MemoryRouter initialEntries={["/stories/tale/beats"]} future={future}><App storyTab={() => <TabSlots list={null} inspector={null} />} /></MemoryRouter>);
    const side = await screen.findByRole("navigation", { name: "Steps" });
    const sound = await within(side).findByRole("link", { name: /^Sound/ });
    expect(sound).toHaveTextContent("skipped");
    expect(sound).not.toHaveTextContent("off");
    expect(within(side).getByRole("link", { name: "Set up sound" })).toHaveAttribute("href", "/setup?story=tale");
  });
});
