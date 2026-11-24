import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../App";
import type { StageRow, StagesView } from "../../types";

class FakeES {
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}
const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const row = (o: Partial<StageRow> & { id: string; label: string }): StageRow => ({
  state: "ready", skipped: false, detail: "", job: null, job_options: {}, options: [], approve_job: null, running: false, last_job: null, ...o,
});
const failedJob = {
  id: "j9", kind: "film.sheets_draw", project: { kind: "film", name: "demo" }, target: {}, options: {}, label: "Draw sheets",
  argv: [], state: "failed", created: 1, started: 1, finished: 2, exit_code: 1, log_tail: ["a", "b", "c", "d", "e", "f", "boom"], error: "x",
};
const stages: StageRow[] = [
  row({ id: "breakdown", label: "Breakdown", state: "done", detail: "12 shots", job: "film.breakdown",
    options: [{ name: "mode", values: ["beats", "scenes"], default: "beats" }, { name: "pace", values: ["slow", "normal"], default: "slow" }] }),
  row({ id: "sheets", label: "Sheets", state: "ready", detail: "3 to draw", job: "film.sheets_draw", last_job: failedJob as any }),
  row({ id: "keyframes", label: "Keyframes", state: "needs_you", detail: "4 to approve", job: "film.direct_keyframes", approve_job: "film.approve_recommended" }),
  row({ id: "videos", label: "Videos", state: "blocked", detail: "needs keyframes" }),
  row({ id: "sound", label: "Sound", state: "off", detail: "not planned" }),
  row({ id: "dialogue", label: "Dialogue", state: "ready", detail: "", job: "film.dialogue_all", running: true }),
];
const view = (o: Partial<StagesView> = {}): StagesView => ({
  stages, next: { stage: "keyframes", label: "Keyframes", why: "x", needs_you: true, job: null, job_options: {}, approve_job: null }, chain: null, ...o,
});

let calls: { path: string; method: string; body: any }[];
let jobResponse: () => Response;
let stagesBody: StagesView;
let doctorStatus = 200;
let doctorBody: unknown = { checks: [] };
let filmDoctorBody: unknown = null;
function mockFetch() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "film", name: "demo", title: "Demo", thumb: null, status_line: "", modified: 1, next: "Needs you: Keyframes" }, { kind: "story", name: "tale", title: "Tale", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/films/demo/stages" || path === "/api/stories/tale/stages") return ok(stagesBody);
    if (path.startsWith("/api/stories/tale/doctor")) return doctorStatus === 200 ? ok(doctorBody) : new Response("boom", { status: doctorStatus });
    if (path.startsWith("/api/films/demo/doctor") && filmDoctorBody) return ok(filmDoctorBody);
    if (path === "/api/setup/models" && method === "POST") return ok({ id: "js1", kind: "setup.models", project: null });
    if (path === "/api/jobs" && method === "POST") return jobResponse();
    if (path === "/api/jobs") return ok([]);
    if (path === "/api/jobs/j9/log") return new Response("full log text");
    return new Response("{}", { status: 404 });
  }));
}
const open = (path: string) => render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);
const jobPosts = () => calls.filter((c) => c.path === "/api/jobs" && c.method === "POST");

beforeEach(() => {
  vi.stubGlobal("EventSource", FakeES);
  stagesBody = view();
  doctorStatus = 200;
  doctorBody = { checks: [] };
  filmDoctorBody = null;
  jobResponse = () => new Response(JSON.stringify({ id: "j1" }));
  mockFetch();
});

describe("RunTab", () => {
  it("lists the stages in the step sidebar, not in a list of its own", async () => {
    open("/films/demo/run");
    const side = await screen.findByRole("navigation", { name: "Steps" });
    const step = (name: RegExp) => within(side).getByRole("link", { name });
    await within(side).findByRole("link", { name: /Breakdown/ });
    expect(step(/Breakdown/)).toHaveClass("done");
    expect(step(/Breakdown/)).toHaveTextContent("✓");
    expect(step(/Sheets/)).toHaveClass("failed");
    expect(step(/Keyframes/)).toHaveClass("need");
    expect(step(/Keyframes/)).toHaveTextContent("for you");
    expect(step(/Videos/)).toHaveClass("later");
    expect(step(/Sound/)).toHaveClass("later");
    expect(step(/Dialogue/)).toHaveClass("run");
    expect(step(/Dialogue/)).toHaveTextContent("making…");
    expect(step(/Videos/)).toHaveAttribute("href", "/films/demo/run/videos");
    // the open stage is the next one when none is chosen
    expect(step(/Keyframes/)).toHaveAttribute("aria-current", "step");
    expect(within(screen.getByRole("main")).queryByRole("list")).toBeNull();
  });

  it("moves between stages with the arrow keys on the Run tab", async () => {
    open("/films/demo/run/sheets");
    await screen.findByRole("heading", { name: /Sheets/ });
    await userEvent.keyboard("{ArrowDown}");
    expect(await screen.findByRole("heading", { name: /Keyframes/ })).toBeInTheDocument();
    await userEvent.keyboard("{ArrowUp}{ArrowUp}");
    expect(await screen.findByRole("heading", { name: /Breakdown/ })).toBeInTheDocument();
  });

  it("shows options for breakdown and posts them after a change", async () => {
    open("/films/demo/run/breakdown");
    const mode = await screen.findByLabelText("mode");
    expect(mode).toHaveValue("beats");
    expect(screen.getByLabelText("pace")).toHaveValue("slow");
    await userEvent.selectOptions(mode, "scenes");
    await userEvent.selectOptions(screen.getByLabelText("pace"), "normal");
    await userEvent.click(screen.getByRole("button", { name: "Run" }));
    await waitFor(() => expect(jobPosts()).toHaveLength(1));
    expect(jobPosts()[0].body).toEqual({
      project: { kind: "film", name: "demo" }, job: "film.breakdown", target: {}, options: { mode: "scenes", pace: "normal" },
    });
  });

  it("offers Approve all recommended and review links for a needs-you stage", async () => {
    open("/films/demo/run/keyframes");
    await userEvent.click(await screen.findByRole("button", { name: "Approve all recommended" }));
    await waitFor(() => expect(jobPosts()).toHaveLength(1));
    expect(jobPosts()[0].body.job).toBe("film.approve_recommended");
    expect(screen.getByRole("link", { name: "Review in Shots" })).toHaveAttribute("href", "/films/demo/shots");
  });

  it("disables Run while the stage is running", async () => {
    open("/films/demo/run/dialogue");
    expect(await screen.findByRole("button", { name: "Run" })).toBeDisabled();
  });

  it("disables Run while the chain runs", async () => {
    stagesBody = view({ chain: { project: { kind: "film", name: "demo" }, state: "running", started: 1, step: "Sheets", job_id: null, last_command: null, reason: null, history: [], stop_requested: false } });
    open("/films/demo/run/sheets");
    await screen.findByRole("heading", { name: /Sheets/ });
    expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
  });

  it("shows a 409 inline", async () => {
    jobResponse = () => new Response(JSON.stringify({ error: "a chain is running", can_force: false }), { status: 409 });
    open("/films/demo/run/sheets");
    await userEvent.click(await screen.findByRole("button", { name: "Run" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("a chain is running");
  });

  it("shows the last run with five log lines and opens the full log", async () => {
    open("/films/demo/run/sheets");
    const pre = await screen.findByTestId("last-log");
    expect(pre.textContent).toBe("c\nd\ne\nf\nboom");
    await userEvent.click(screen.getByRole("button", { name: "full log" }));
    expect(await screen.findByText("full log text")).toBeInTheDocument();
  });

  it("Enter runs with the chosen options", async () => {
    open("/films/demo/run/breakdown");
    await userEvent.selectOptions(await screen.findByLabelText("mode"), "scenes");
    await userEvent.click(document.body);
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(jobPosts()).toHaveLength(1));
    expect(jobPosts()[0].body.options).toEqual({ mode: "scenes", pace: "slow" });
  });

  it("shows a 409 from Enter inline", async () => {
    jobResponse = () => new Response(JSON.stringify({ error: "a chain is running", can_force: false }), { status: 409 });
    open("/films/demo/run/sheets");
    await screen.findByRole("button", { name: "Run" });
    await userEvent.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("a chain is running");
  });

  it("Enter on the focused Run button posts exactly once", async () => {
    open("/films/demo/run/sheets");
    const btn = await screen.findByRole("button", { name: "Run" });
    btn.focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(jobPosts()).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(jobPosts()).toHaveLength(1);
  });

  it("runs the selected stage on Enter", async () => {
    open("/films/demo/run/sheets");
    await screen.findByRole("button", { name: "Run" });
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(jobPosts()).toHaveLength(1));
    expect(jobPosts()[0].body.job).toBe("film.sheets_draw");
  });

  it("selects a stage by clicking", async () => {
    open("/films/demo/run");
    const side = await screen.findByRole("navigation", { name: "Steps" });
    await userEvent.click(await within(side).findByRole("link", { name: /Videos/ }));
    expect(await screen.findByRole("heading", { name: /Videos/ })).toBeInTheDocument();
  });

  describe("film models", () => {
    it("offers to download the film models when they are missing", async () => {
      filmDoctorBody = { checks: [], film_models: { bytes: 41_234_000_000, minutes: 28 } };
      open("/films/demo/run/sheets");
      const banner = await screen.findByText(/This film needs the film models/);
      expect(banner).toHaveTextContent(
        "This film needs the film models (41.2 GB, about 28 minutes on a fast connection). Download");
      await userEvent.click(within(banner).getByRole("button", { name: "Download" }));
      await waitFor(() => expect(calls.filter((c) => c.path === "/api/setup/models")).toHaveLength(1));
      expect(calls.find((c) => c.path === "/api/setup/models")!.body).toEqual({ films: true });
      expect(await screen.findByText(/downloading — see Working on/)).toBeInTheDocument();
    });

    it("says nothing when the film models are there", async () => {
      filmDoctorBody = { checks: [], film_models: null };
      open("/films/demo/run/sheets");
      await screen.findByRole("button", { name: "Run" });
      await waitFor(() => expect(calls.some((c) => c.path.startsWith("/api/films/demo/doctor"))).toBe(true));
      expect(screen.queryByText(/film models/)).toBeNull();
    });
  });

  describe("setup warnings", () => {
    const miss = (id: string, label: string, needed_by: string[], message = "down") =>
      ({ id, group: "g", label, status: "missing", message, fix: "", action: null, action_args: {}, needed_by, used_for: "", note: "" });
    const doctorCalls = () => calls.filter((c) => c.path.includes("/doctor"));
    beforeEach(() => {
      stagesBody = view({ stages: [
        row({ id: "voice", label: "Voice", state: "ready", job: "story.voices" }),
        row({ id: "images", label: "Images", state: "ready", job: "story.images" }),
        row({ id: "music", label: "Music", state: "done" }),
      ], next: { stage: "voice", label: "Voice", why: "x", needs_you: false, job: null, job_options: {}, approve_job: null } });
    });

    it("warns about a missing check without blocking Run", async () => {
      doctorBody = { checks: [miss("voicestudio", "VoiceStudio", ["voice"], "not running")] };
      open("/stories/tale/run/voice");
      expect(await screen.findByText("Needs VoiceStudio. Fix in Setup — not running")).toBeInTheDocument();
      const banner = await screen.findByRole("status");
      expect(banner).toHaveTextContent("1 thing this project needs is missing — Open Setup");
      expect(within(banner).getByRole("link", { name: "Open Setup" })).toHaveAttribute("href", "/setup?story=tale");
      expect(await screen.findByRole("button", { name: "Run" })).toBeEnabled();
    });

    it("shows nothing when every check is ok", async () => {
      doctorBody = { checks: [{ ...miss("voicestudio", "VoiceStudio", ["voice"]), status: "ok" }] };
      open("/stories/tale/run/voice");
      await screen.findByRole("button", { name: "Run" });
      await waitFor(() => expect(doctorCalls().length).toBeGreaterThan(0));
      expect(screen.queryByRole("status")).toBeNull();
      expect(screen.queryByText(/Needs /)).toBeNull();
    });

    it("shows nothing when the doctor request fails", async () => {
      doctorStatus = 500;
      open("/stories/tale/run/voice");
      await screen.findByRole("button", { name: "Run" });
      await waitFor(() => expect(doctorCalls().length).toBeGreaterThan(0));
      expect(screen.queryByRole("status")).toBeNull();
      expect(screen.queryByRole("alert")).toBeNull();
      expect(screen.getByRole("link", { name: /Images/ })).toBeInTheDocument();
    });

    it("counts distinct missing checks across stages", async () => {
      doctorBody = { checks: [miss("voicestudio", "VoiceStudio", ["voice"]), miss("comfyui", "ComfyUI", ["images", "music"])] };
      open("/stories/tale/run/voice");
      expect(await screen.findByText("2 things this project needs are missing", { exact: false })).toBeInTheDocument();
    });

    it("re-checks setup with a fresh request", async () => {
      doctorBody = { checks: [miss("voicestudio", "VoiceStudio", ["voice"])] };
      open("/stories/tale/run/voice");
      await userEvent.click(await screen.findByRole("button", { name: "Re-check setup" }));
      await waitFor(() => expect(doctorCalls().map((c) => c.path)).toContain("/api/stories/tale/doctor?fresh=1"));
    });
  });
});
