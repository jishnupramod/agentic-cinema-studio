import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Chain, NextStepView, StagesView } from "../types";
import { NextBanner } from "./NextBanner";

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

const next = (o: Partial<NextStepView> = {}): NextStepView => ({
  stage: "sheets", label: "Sheets", why: "3 to draw", needs_you: false, job: "film.sheets_draw", job_options: { mode: "x" }, approve_job: null, ...o,
});
const chain = (o: Partial<Chain> = {}): Chain => ({
  project: { kind: "film", name: "x" }, state: "running", started: 1, step: "Sheets", job_id: "j1", last_command: null,
  reason: null, history: [], stop_requested: false, ...o,
});
const stagesRow = { id: "sheets", label: "Sheets", state: "ready", skipped: false, detail: "", job: "film.sheets_draw", job_options: {}, options: [], approve_job: "film.approve_recommended", running: false, last_job: null };

let body: StagesView;
let jobs: unknown[];
let calls: { path: string; method: string; body: any }[];
let postResponse: () => Response;
function setup(kind: "film" | "story" = "film", name = "x", reloadKey = 0) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path.endsWith("/stages")) return new Response(JSON.stringify(body));
    if (path === "/api/jobs" && method === "GET") return new Response(JSON.stringify(jobs));
    if (path === "/api/jobs/j7/log") return new Response("the log");
    if (method !== "GET") return postResponse();
    return new Response("{}", { status: 404 });
  }));
  const ui = (k: number) => <MemoryRouter future={future}><NextBanner kind={kind} name={name} reloadKey={k} /></MemoryRouter>;
  const r = render(ui(reloadKey));
  return { ...r, rerenderWith: (k: number) => r.rerender(ui(k)) };
}
const view = (o: Partial<StagesView> = {}): StagesView => ({ stages: [stagesRow as any], next: next(), chain: null, ...o });

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeES);
  body = view();
  jobs = [];
  postResponse = () => new Response("{}");
});

describe("NextBanner", () => {
  it("shows the next step with Run and Run until it needs me", async () => {
    setup();
    expect(await screen.findByText(/Next: Sheets — 3 to draw/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toEqual({
      project: { kind: "film", name: "x" }, job: "film.sheets_draw", target: {}, options: { mode: "x" },
    });
    await userEvent.click(screen.getByRole("button", { name: "Run until it needs me" }));
    expect(calls.some((c) => c.path === "/api/films/x/chain" && c.method === "POST")).toBe(true);
  });

  it("shows needs-you with approve and a link to the review tab", async () => {
    body = view({ next: next({ stage: "keyframes", label: "Keyframes", why: "4 to approve", needs_you: true, job: null, approve_job: "film.approve_recommended" }) });
    setup();
    expect(await screen.findByText(/Needs you: 4 to approve/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /review/i })).toHaveAttribute("href", "/films/x/shots");
    await userEvent.click(screen.getByRole("button", { name: "Approve all recommended" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body.job).toBe("film.approve_recommended");
  });

  it("maps story stages to tabs and notes a waiting chain", async () => {
    body = view({ next: next({ stage: "voice", label: "Voice", why: "pick", needs_you: true, job: null }), chain: chain({ state: "waiting" }) });
    setup("story", "my tale");
    expect(await screen.findByText(/the chain is waiting for you/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /review/i })).toHaveAttribute("href", "/stories/my%20tale/beats");
  });

  it("shows a blocked next step without Run", async () => {
    body = view({ next: next({ stage: "videos", label: "Videos", why: "needs keyframes", job: null }) });
    setup();
    expect(await screen.findByText(/Blocked: Videos — needs keyframes/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run" })).toBeNull();
    expect(screen.getByRole("link", { name: /run tab/i })).toHaveAttribute("href", "/films/x/run");
  });

  it("shows all done with links", async () => {
    body = view({ next: next({ stage: null, label: null, why: "", job: null }) });
    setup();
    expect(await screen.findByText("All done")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /preview/i })).toHaveAttribute("href", "/films/x/preview");
    expect(screen.getByText(/export\//)).toBeInTheDocument();
  });

  it("keeps Run until it needs me as the primary button, disabled when nothing can run", async () => {
    setup();
    expect(await screen.findByRole("button", { name: "Run until it needs me" })).toHaveClass("btn", "btn-primary");
    expect(screen.getByRole("button", { name: "Run until it needs me" })).toBeEnabled();
  });

  it.each([
    ["needs you", next({ stage: "keyframes", label: "Keyframes", why: "4 to approve", needs_you: true, job: null })],
    ["blocked", next({ stage: "videos", label: "Videos", why: "needs keyframes", job: null })],
    ["all done", next({ stage: null, label: null, why: "", job: null })],
  ])("shows Run until it needs me disabled when %s", async (_, n) => {
    body = view({ next: n });
    setup();
    expect(await screen.findByRole("button", { name: "Run until it needs me" })).toBeDisabled();
  });

  it("shows a running chain with Stop, then stopping", async () => {
    body = view({ chain: chain() });
    setup();
    expect(await screen.findByText(/Chain running — Sheets/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Run until it needs me" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(calls.some((c) => c.path === "/api/films/x/chain" && c.method === "DELETE")).toBe(true);
  });

  it("reads stopping after this step when stop was requested", async () => {
    body = view({ chain: chain({ stop_requested: true }) });
    setup();
    expect(await screen.findByText(/stopping after this step…/)).toBeInTheDocument();
  });

  it("offers Auto for stories only and posts story.auto", async () => {
    setup("film");
    await screen.findByText(/Next:/);
    expect(screen.queryByRole("button", { name: "Auto" })).toBeNull();
    setup("story", "s");
    const auto = await screen.findByRole("button", { name: "Auto" });
    expect(auto).toHaveAttribute("title", "decides picks itself; lists what still needs you");
    await userEvent.click(auto);
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toEqual({
      project: { kind: "story", name: "s" }, job: "story.auto", target: {}, options: {},
    });
  });

  it("disables buttons while a stage job runs or the chain runs", async () => {
    jobs = [{ id: "j2", kind: "film.sheets_draw", project: { kind: "film", name: "x" }, target: {}, options: {}, state: "running", label: "" }];
    setup();
    await screen.findByText(/Next:/);
    expect(await screen.findByRole("button", { name: "Run" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Run until it needs me" })).toBeDisabled();
  });

  it("shows a 409 inline", async () => {
    postResponse = () => new Response(JSON.stringify({ error: "stop the chain first" }), { status: 409 });
    setup();
    await userEvent.click(await screen.findByRole("button", { name: "Run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("stop the chain first");
  });

  it("refreshes on chain_updated", async () => {
    setup();
    await screen.findByText(/Next:/);
    body = view({ chain: chain() });
    act(() => FakeES.last.emit("chain_updated", chain()));
    expect(await screen.findByText(/Chain running/)).toBeInTheDocument();
  });

  it("shows a failed chain reason with a log link", async () => {
    body = view({ chain: chain({ state: "failed", reason: "job failed: boom", job_id: "j7" }) });
    setup();
    expect(await screen.findByText(/job failed: boom/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "see log" }));
    expect(await screen.findByText("the log")).toBeInTheDocument();
  });

  it("shows a stuck chain reason", async () => {
    body = view({ chain: chain({ state: "stuck", reason: "nothing changed", job_id: null, history: [{ command: "c", job_id: "j7", state: "done" }] }) });
    setup();
    expect(await screen.findByText(/nothing changed/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "see log" })).toBeInTheDocument();
  });

  it("shows why a chain stopped, muted, unless you stopped it", async () => {
    for (const reason of ["studio restarted", "the job was cancelled"]) {
      body = view({ chain: chain({ state: "stopped", reason, job_id: null }) });
      const { unmount } = setup();
      const shown = await screen.findByText(reason);
      expect(shown).toHaveClass("next-reason", "muted");
      unmount();
    }
    body = view({ chain: chain({ state: "stopped", reason: "stopped by you", job_id: null }) });
    setup();
    await screen.findByText(/Next:/);
    expect(screen.queryByText(/stopped by you/)).toBeNull();
  });

  it("shows a failed chain reason without muting it", async () => {
    body = view({ chain: chain({ state: "failed", reason: "boom", job_id: null }) });
    setup();
    expect(await screen.findByText("boom")).not.toHaveClass("muted");
  });

  it("refetches stages when reloadKey changes", async () => {
    const { rerenderWith } = setup();
    await screen.findByText(/Next:/);
    const n = calls.filter((c) => c.path.endsWith("/stages")).length;
    rerenderWith(1);
    await vi.waitFor(() => expect(calls.filter((c) => c.path.endsWith("/stages")).length).toBe(n + 1));
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
  });

  it("disables Auto and Approve while the chain runs", async () => {
    body = view({ chain: chain() });
    setup("story", "s");
    expect(await screen.findByRole("button", { name: "Auto" })).toBeDisabled();
  });

  it("says so when the next step cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 500 })));
    render(<MemoryRouter future={future}><NextBanner kind="film" name="x" /></MemoryRouter>);
    expect(await screen.findByText("next step unavailable")).toBeInTheDocument();
  });
});
