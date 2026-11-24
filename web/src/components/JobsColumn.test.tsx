import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { act } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Job } from "../types";
import { JobsColumn } from "./JobsColumn";

const job = (o: Partial<Job>): Job => ({
  id: "j", kind: "film.keyframe", project: { kind: "film", name: "demo" }, target: {}, options: {}, label: "keyframe s1",
  argv: [], state: "queued", created: 1, started: null, finished: null, exit_code: null, log_tail: [], error: null, ...o,
});

class FakeES {
  static last: FakeES;
  listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public url: string) { FakeES.last = this; }
  addEventListener(n: string, f: (e: MessageEvent) => void) { (this.listeners[n] ??= []).push(f); }
  close() {}
  emit(n: string, data: unknown) { this.listeners[n]?.forEach((f) => f({ data: JSON.stringify(data) } as MessageEvent)); }
}

let calls: { method: string; path: string }[];
function serve(jobs: Job[], onDelete?: (id: string) => Job) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, path });
    if (path.endsWith("/log")) return new Response("full log text");
    if (method === "DELETE") return new Response(JSON.stringify(onDelete!(path.split("/").pop()!)));
    return new Response(JSON.stringify(jobs));
  }));
}

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

const jobs = [
  job({ id: "r", label: "running one", state: "running", started: 1_000_000, log_tail: ["a", "Step 3 of 9: the voice runtime"] }),
  job({ id: "q", label: "queued one", created: 2 }),
  job({ id: "d", label: "done one", state: "done", finished: 5 }),
  job({ id: "f", label: "failed one", state: "failed", finished: 6, error: "exit 1" }),
  job({ id: "c", label: "cancelled one", state: "cancelled", finished: 7 }),
  job({ id: "o", label: "other project", project: { kind: "story", name: "tale" }, state: "done", finished: 8 }),
];

describe("JobsColumn", () => {
  it("renders running, queued and recent sections for the current project", async () => {
    serve(jobs);
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(jobs[0].started! * 1000 + 65_000);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const running = await screen.findByRole("region", { name: "Running" });
    expect(within(running).getByText("running one")).toBeInTheDocument();
    expect(within(running).getByText("step 3 of 9")).toBeInTheDocument();
    expect(within(running).getByText("01:05")).toBeInTheDocument();
    const queued = screen.getByRole("region", { name: "Queued" });
    expect(within(queued).getByText("queued one")).toBeInTheDocument();
    expect(within(queued).getByText(/Next up:/)).toHaveTextContent("Next up: queued one");
    const recent = screen.getByRole("region", { name: "Recent" });
    expect(within(recent).getByText("✓")).toBeInTheDocument();
    expect(within(recent).getByText("✗")).toBeInTheDocument();
    expect(within(recent).getByText("exit 1")).toBeInTheDocument();
    expect(within(recent).getByText("cancelled")).toBeInTheDocument();
    expect(screen.queryByText("other project")).toBeNull();
    await userEvent.click(screen.getByLabelText(/all projects/));
    expect(screen.getByText("other project")).toBeInTheDocument();
  });

  it("always shows the running job, marked when it belongs to another project, and what queued jobs wait behind", async () => {
    serve([
      job({ id: "r", label: "other render", project: { kind: "story", name: "tale" }, state: "running", started: 1 }),
      job({ id: "q", label: "queued here", created: 2 }),
    ]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const running = await screen.findByRole("region", { name: "Running" });
    expect(within(running).getByText("other render")).toBeInTheDocument();
    expect(within(running).getByText("(story tale)")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Queued" })).getByText("waiting behind other render (story tale)")).toBeInTheDocument();
  });

  it("keeps a finished job's log lines behind its log link", async () => {
    serve([job({ id: "d", label: "done one", state: "done", finished: 5, log_tail: ["x", "wrote stories/tale/music.yaml", ""] })]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await screen.findByText("done one");
    expect(screen.queryByText(/music\.yaml/)).toBeNull();
    expect(screen.getByRole("button", { name: "log" })).toBeInTheDocument();
  });

  it("Cancel calls DELETE and keeps a still-running job running", async () => {
    serve(jobs, () => ({ ...jobs[0] }));
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(calls).toContainEqual({ method: "DELETE", path: "/api/jobs/r" });
    expect(within(screen.getByRole("region", { name: "Running" })).getByText("running one")).toBeInTheDocument();
  });

  it("moves a job to Recent when job_updated says cancelled", async () => {
    serve(jobs);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await screen.findByText("running one");
    act(() => FakeES.last.emit("job_updated", { ...jobs[0], state: "cancelled", finished: 9 }));
    expect(within(screen.getByRole("region", { name: "Running" })).queryByText("running one")).toBeNull();
    expect(within(screen.getByRole("region", { name: "Recent" })).getByText("running one")).toBeInTheDocument();
  });

  it("a late DELETE response never reverts a cancelled event", async () => {
    serve(jobs);
    let finish!: (r: Response) => void;
    const base = (fetch as any).getMockImplementation();
    vi.stubGlobal("fetch", vi.fn((path: string, init?: RequestInit) =>
      init?.method === "DELETE" ? new Promise<Response>((r) => (finish = r)) : base(path, init)));
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await userEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    act(() => FakeES.last.emit("job_updated", { ...jobs[0], state: "cancelled", finished: 9 }));
    await act(async () => finish(new Response(JSON.stringify(jobs[0]))));
    expect(within(screen.getByRole("region", { name: "Running" })).queryByText("running one")).toBeNull();
    expect(within(screen.getByRole("region", { name: "Recent" })).getByText("running one")).toBeInTheDocument();
  });

  it("keeps a job received by event while the first list fetch was in flight, and refetches on reconnect", async () => {
    serve([]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await screen.findByText("Nothing running");
    act(() => FakeES.last.emit("job_updated", jobs[0]));
    expect(screen.getByText("running one")).toBeInTheDocument();
    serve(jobs);
    act(() => { FakeES.last.onerror?.(); FakeES.last.onopen?.(); });
    expect(await screen.findByText("queued one")).toBeInTheDocument();
    expect(screen.getByText("running one")).toBeInTheDocument();
  });

  it("Remove on a queued job deletes it; log opens the full log", async () => {
    serve(jobs, () => job({ id: "q", state: "cancelled", finished: 10 }));
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    await userEvent.click(await screen.findByRole("button", { name: "Remove" }));
    expect(calls).toContainEqual({ method: "DELETE", path: "/api/jobs/q" });
    await userEvent.click(screen.getAllByRole("button", { name: "log" })[0]);
    expect(await screen.findByText("full log text")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("JobsColumn Working on", () => {
  it("is headed Working on and says Nothing running when idle", async () => {
    serve([]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const col = screen.getByRole("complementary", { name: "Working on" });
    expect(within(col).getByRole("heading", { name: "Working on" })).toBeInTheDocument();
    expect(await within(col).findByText("Nothing running")).toBeInTheDocument();
    expect(within(col).queryByText(/Next up:/)).toBeNull();
  });

  it("says Next up: for the first queued job only", async () => {
    serve([job({ id: "q1", label: "first", created: 2 }), job({ id: "q2", label: "second", created: 3 })]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const queued = await screen.findByRole("region", { name: "Queued" });
    expect(await within(queued).findByText(/Next up:/)).toHaveTextContent("Next up: first");
    expect(within(queued).getAllByText(/Next up:/)).toHaveLength(1);
    expect(within(queued).getByText("second")).toBeInTheDocument();
  });

  it("fills the meter from a model download's progress, showing the count but not the file", async () => {
    serve([job({ id: "r", label: "Download models", state: "running", started: 1,
      log_tail: ["fetching 2/5 diffusion_models/qwen_image_edit.safetensors (20.4 GB)", ""] })]);
    render(<JobsColumn />);
    const meter = await screen.findByRole("progressbar");
    expect(meter).toHaveAttribute("aria-valuenow", "40");
    expect(meter).not.toHaveClass("indeterminate");
    expect(screen.getByText("download 2 of 5")).toBeInTheDocument();
    expect(screen.queryByText(/safetensors/)).toBeNull();
  });

  it("fills the meter from a setup step count", async () => {
    serve([job({ id: "r", label: "Set up for stories", state: "running", started: 1, log_tail: ["Step 2 of 3: the voice runtime"] })]);
    render(<JobsColumn />);
    expect(await screen.findByRole("progressbar")).toHaveAttribute("aria-valuenow", "67");
    expect(screen.getByText("step 2 of 3")).toBeInTheDocument();
  });

  it.each([
    "lines 1/1",
    "reused 3 of 5 chapters",
    "wrote stories/tale/beats/b001/1.png",
    "2026/11/24 started",
  ])("does not read progress from %s, and never shows the raw line", async (line) => {
    serve([job({ id: "r", label: "Music", state: "running", started: 1, log_tail: [line] })]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    expect(await screen.findByRole("progressbar")).toHaveClass("indeterminate");
    expect(screen.queryByText(line)).toBeNull();
  });

  it("shows an indeterminate meter when the job reports no progress", async () => {
    serve([job({ id: "r", label: "music", state: "running", started: 1, log_tail: ["drawing"] })]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const meter = await screen.findByRole("progressbar");
    expect(meter).not.toHaveAttribute("aria-valuenow");
    expect(meter).toHaveClass("indeterminate");
  });
});

describe("JobsColumn setup jobs", () => {
  it("shows a setup job in a project column, tagged setup", async () => {
    serve([job({ id: "s", kind: "setup.ffmpeg", project: null, label: "install ffmpeg", state: "running", started: 1 })]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const running = await screen.findByRole("region", { name: "Running" });
    expect(within(running).getByText("install ffmpeg")).toBeInTheDocument();
    expect(within(running).getByText("(setup)")).toBeInTheDocument();
  });

  it("makes a queued project job wait behind the project job, not the setup job", async () => {
    serve([
      job({ id: "s", kind: "setup.models", project: null, label: "get models", state: "running", started: 1, created: 1 }),
      job({ id: "r", label: "running one", state: "running", started: 2, created: 2 }),
      job({ id: "q", label: "queued one", created: 3 }),
    ]);
    render(<JobsColumn project={{ kind: "film", name: "demo" }} />);
    const queued = await screen.findByRole("region", { name: "Queued" });
    expect(await within(queued).findByText(/waiting behind running one/)).toBeInTheDocument();
    expect(within(queued).queryByText(/get models/)).toBeNull();
  });
});
