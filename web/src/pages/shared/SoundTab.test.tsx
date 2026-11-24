import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../App";

class FakeES {
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}
const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const row = (id: string, running = false) => ({
  id, kind: "effect", where: "s01_sh02", prompt: "door creak", state: "fresh", picked: null, note: "timed against v009", running,
});
const take = { id: "x001", file: "/media/film/demo/x001.wav", missing: false, outcome: "ok", error: null, verdict: "pass", reasons: [], seconds: 2, picked: false };
const list = { cues: [row("e 01"), row("e02", true)], notes: ["1 shots not yet watched"], problems: ["unknown shot nope"] };

let calls: { path: string; method: string; body: any }[];
function mockFetch() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "film", name: "demo", title: "Demo", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/jobs") return ok(method === "POST" ? { id: "j1" } : []);
    if (path === "/api/films/demo/sound") return ok(list);
    if (path === "/api/films/demo/sound/e%2001") return ok({ row: row("e 01"), takes: [take] });
    if (path === "/api/films/demo/sound/e02") return ok({ row: row("e02", true), takes: [take] });
    if (path === "/api/films/demo/sound/e%2001/pick") return ok({ detail: { row: { ...row("e 01"), picked: "x001" }, takes: [{ ...take, picked: true }] }, notes: ["e 01 mistimed against v001"] });
    return new Response("{}", { status: 404 });
  }));
}
const field = (path: string, label: string, kind: string, value: unknown) => ({ path, label, kind, value, options: null, nullable: false, min: null, max: null, help: null });
const open = (path: string) =>
  render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

describe("SoundTab", () => {
  it("shows plan notes and problems and a running chip on busy cues", async () => {
    mockFetch();
    open("/films/demo/sound");
    expect(await screen.findByText("1 shots not yet watched")).toBeInTheDocument();
    expect(screen.getByText("unknown shot nope")).toBeInTheDocument();
    expect(screen.getByText("e02")).toBeInTheDocument();
    expect(screen.getAllByText("running")).toHaveLength(1);
  });

  it("picks a take at the encoded cue path and shows the returned notes", async () => {
    mockFetch();
    open("/films/demo/sound/e%2001");
    await userEvent.click(await screen.findByRole("button", { name: "Pick" }));
    const pick = calls.find((c) => c.method === "POST" && c.path.endsWith("/pick"))!;
    expect(pick.path).toBe("/api/films/demo/sound/e%2001/pick");
    expect(pick.body).toEqual({ take: "x001" });
    expect(await screen.findByText("e 01 mistimed against v001")).toBeInTheDocument();
  });

  it("queues film.sound for a reroll, and waits while the cue's job runs", async () => {
    mockFetch();
    open("/films/demo/sound/e%2001");
    await userEvent.click(await screen.findByRole("button", { name: "Reroll" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toMatchObject({ job: "film.sound", target: { cue: "e 01" } });
  });

  it("disables Reroll while that cue is running", async () => {
    mockFetch();
    open("/films/demo/sound/e02");
    expect(await screen.findByRole("button", { name: "Reroll" })).toBeDisabled();
  });

  describe("editing", () => {
    const edit = [field("prompt", "Prompt", "textarea", "door creak")];
    const saved = { detail: { row: { ...row("e 01"), prompt: "door slam" }, takes: [take], edit: [field("prompt", "Prompt", "textarea", "door slam")] }, changed: ["prompt"], effects: ["e 01 takes are now stale"], notes: ["re-roll to hear it"] };

    it("edit opens, saves and shows effects", async () => {
      mockFetch();
      const base = fetch as unknown as ReturnType<typeof vi.fn>;
      const orig = base.getMockImplementation()! as (path: string, init?: RequestInit) => Promise<Response>;
      let done = false;
      base.mockImplementation(async (path: string, init?: RequestInit) => {
        if (path === "/api/films/demo/sound/e%2001") {
          if (init?.method === "PATCH") { done = true; calls.push({ path, method: "PATCH", body: JSON.parse(String(init.body)) }); return new Response(JSON.stringify(saved)); }
          return new Response(JSON.stringify(done ? saved.detail : { row: row("e 01"), takes: [take], edit }));
        }
        return orig(path, init);
      });
      open("/films/demo/sound/e%2001");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      const box = screen.getByLabelText("Prompt");
      await userEvent.clear(box);
      await userEvent.type(box, "door slam");
      await userEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ set: { prompt: "door slam" }, expect: { prompt: "door creak" } });
      const status = await screen.findByText("e 01 takes are now stale");
      expect(status.closest("[role=status]")).toHaveTextContent("re-roll to hear it");
      expect(screen.getByText("door slam")).toBeInTheDocument();
      expect(screen.queryByLabelText("Prompt")).toBeNull();
    });

    it("stale chip shows", async () => {
      mockFetch();
      const base = fetch as unknown as ReturnType<typeof vi.fn>;
      const orig = base.getMockImplementation()! as (path: string, init?: RequestInit) => Promise<Response>;
      base.mockImplementation(async (path: string, init?: RequestInit) =>
        path === "/api/films/demo/sound"
          ? new Response(JSON.stringify({ ...list, cues: [{ ...row("e 01"), state: "stale" }, row("e02")] }))
          : orig(path, init));
      open("/films/demo/sound");
      expect(await screen.findByText("stale")).toHaveClass("chip", "warn");
    });

    it("switching item with unsaved edits asks first", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      mockFetch();
      const base = fetch as unknown as ReturnType<typeof vi.fn>;
      const orig = base.getMockImplementation()! as (path: string, init?: RequestInit) => Promise<Response>;
      base.mockImplementation(async (path: string, init?: RequestInit) =>
        path === "/api/films/demo/sound/e%2001" ? new Response(JSON.stringify({ row: row("e 01"), takes: [take], edit })) : orig(path, init));
      open("/films/demo/sound/e%2001");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      await userEvent.type(screen.getByLabelText("Prompt"), "!");
      await userEvent.click(screen.getByRole("button", { name: /e02/ }));
      expect(confirm).toHaveBeenCalledWith("Discard your changes?");
      expect(screen.getByLabelText("Prompt")).toHaveValue("door creak!");
      confirm.mockRestore();
    });
  });
});
