import { render, screen, waitFor, within } from "@testing-library/react";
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

const sheet = (id: string, approved = false) => ({ id, file: `/media/film/demo/${id}.png`, missing: false, outcome: "ok", error: null, approved, created: "c" });
const audition = (id: string, verdict: string, approved = false) => ({
  id, file: `/media/film/demo/${id}.wav`, missing: false, text: "Hello there", instruct: "warm", verdict, reasons: verdict === "fail" ? ["too fast"] : [],
  wer: 0.12, duration: 1.5, approved,
});
const field = (path: string, label: string, kind: string, value: unknown) => ({ path, label, kind, value, options: null, nullable: false, min: null, max: null, help: null });
const rows = [
  { id: "mira", token: "character:mira", kind: "character", name: "Mira", needs_sheet: true, needs_voice: true, sheet_state: "recommended", voice_state: "auditioned" },
  { id: "mira", token: "location:mira", kind: "location", name: "Mira Cove", needs_sheet: true, needs_voice: false, sheet_state: "none", voice_state: "n/a" },
  { id: "tom", token: "character:tom", kind: "character", name: "Tom", needs_sheet: false, needs_voice: true, sheet_state: "none", voice_state: "none" },
];
const mira = {
  id: "mira", token: "character:mira", kind: "character", name: "Mira", description: "A tall sailor",
  sheets: [sheet("s001"), sheet("s002")],
  pick: { status: "recommended", take_id: "s002", reason: "cleanest face", description_rewrite: null }, refs: [],
  voice: { description: "low and calm", instruct: "slow", source: "design", approved: null, auditions: [audition("a001", "fail"), audition("a002", "pass")] },
};
const tom = { ...mira, id: "tom", token: "character:tom", name: "Tom", sheets: [], pick: null, voice: null };
const cove = { ...mira, token: "location:mira", kind: "location", name: "Mira Cove", sheets: [sheet("s009")], pick: null, voice: null };

let miraNow: typeof mira = mira;
let calls: { path: string; method: string; body: any }[];
function mockFetch(approve: () => Response) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "film", name: "demo", title: "Demo", thumb: null, status_line: "", modified: 1 }, { kind: "story", name: "tale", title: "Tale", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/jobs") return ok(method === "POST" ? { id: "j1" } : []);
    if (path === "/api/films/demo/cast") return ok(rows);
    if (path === "/api/films/demo/cast/character%3Amira") return ok(miraNow);
    if (path === "/api/films/demo/cast/location%3Amira") return ok(cove);
    if (path === "/api/films/demo/cast/character%3Atom") return ok(tom);
    if (path === "/api/films/demo/cast/character%3Amira/approve") return approve();
    if (path === "/api/films/demo/style") return method === "PATCH"
      ? ok({ detail: { edit: [field("style", "Style", "textarea", "noir")] }, changed: ["style"], effects: ["all keyframes are now stale"], notes: [] })
      : ok({ edit: [field("style", "Style", "textarea", "watercolor")] });
    if (path === "/api/stories/tale/settings") return method === "PATCH"
      ? ok({ detail: { edit: [field("pronunciations", "Pronunciations", "map", { Xi: "shee" })] }, changed: ["pronunciations"], effects: ["2 lines are now stale"], notes: [] })
      : ok({ edit: [field("pronunciations", "Pronunciations", "map", {})] });
    if (path === "/api/stories/tale/cast") return ok([{ id: "ana", token: "ana", kind: "character", name: "Ana", needs_sheet: true, needs_voice: true, sheet_state: "none", voice_state: "none" }]);
    if (path === "/api/stories/tale/cast/ana") return ok({ ...mira, id: "ana", token: "ana", name: "Ana", voice: null });
    return new Response("{}", { status: 404 });
  }));
}
const open = (path: string) =>
  render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);
const post = (p: string) => calls.find((c) => c.path === p && c.method === "POST")!;

beforeEach(() => { miraNow = mira; vi.stubGlobal("EventSource", FakeES); });

describe("CastTab", () => {
  it("lists characters and locations with sheet and voice chips", async () => {
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast");
    expect(await screen.findByText("Mira Cove")).toBeInTheDocument();
    expect(screen.getByText("sheet: recommended")).toBeInTheDocument();
    expect(screen.getByText("voice: auditioned")).toBeInTheDocument();
    expect(screen.getByText("voice: n/a")).toBeInTheDocument();
    expect(screen.getByText("voice: none")).toBeInTheDocument();
  });

  it("selects by token, approves a sheet and shows the stale-shot notes", async () => {
    const after = { ...mira, sheets: [sheet("s001"), sheet("s002", true)] };
    mockFetch(() => new Response(JSON.stringify({ detail: after, notes: ["s01_sh01 needs a new keyframe"] })));
    open("/films/demo/cast");
    await userEvent.click(await screen.findByRole("button", { name: /Mira Cove/ }));
    expect(await screen.findByText("Mira Cove", { selector: "h2" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^Mira character/ }));
    expect(await screen.findByText("A tall sailor")).toBeInTheDocument();
    expect(screen.getByTestId("recommendation")).toHaveTextContent("recommended — cleanest face");
    const grid = screen.getByText("Reference sheets").closest("section")!;
    await userEvent.click(within(grid).getAllByRole("button", { name: "Approve" })[0]);
    expect(post("/api/films/demo/cast/character%3Amira/approve").body).toEqual({ what: "sheet", take: "s001" });
    expect(await screen.findByText("s01_sh01 needs a new keyframe")).toBeInTheDocument();
  });

  it("shows the voice licence warning when the voice's engine is not commercial", async () => {
    miraNow = { ...mira, voice: { ...mira.voice, licence: { kind: "noncommercial", text: "OmniVoice weights are CC-BY-NC — not for monetised videos" } } } as typeof mira;
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast/character%3Amira");
    expect(await screen.findByText(/OmniVoice weights are CC-BY-NC/)).toBeInTheDocument();
  });

  it("offers Approve anyway for a voice refusal that can be forced", async () => {
    let n = 0;
    mockFetch(() => n++ === 0
      ? new Response(JSON.stringify({ error: "audition failed its check", can_force: true }), { status: 409 })
      : new Response(JSON.stringify({ detail: mira, notes: [] })));
    open("/films/demo/cast/character%3Amira");
    const voice = (await screen.findByText("Auditions")).closest("section")!;
    expect(within(voice).getAllByText("WER 0.12")).toHaveLength(2);
    await userEvent.click(within(voice).getAllByRole("button", { name: "Approve" })[0]);
    expect(await screen.findByText("audition failed its check")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve anyway" }));
    const approves = calls.filter((c) => c.method === "POST" && c.path.endsWith("/approve"));
    expect(approves.map((c) => c.body)).toEqual([{ what: "voice", take: "a001" }, { what: "voice", take: "a001", force: true }]);
  });

  it("queues sheet and voice jobs, and drafts a voice only when there is none", async () => {
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast/character%3Amira");
    await userEvent.click(await screen.findByRole("button", { name: "Draw more" }));
    await userEvent.click(screen.getByRole("button", { name: "Audition again" }));
    const jobs = calls.filter((c) => c.method === "POST" && c.path === "/api/jobs").map((c) => [c.body.job, c.body.target]);
    expect(jobs).toEqual([["film.sheets", { token: "character:mira" }], ["film.audition", { cid: "mira" }]]);
    expect(screen.queryByRole("button", { name: "Draft voice" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /^Tom character/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Draft voice" }));
    expect(calls.filter((c) => c.path === "/api/jobs" && c.method === "POST").pop()!.body).toMatchObject({ job: "film.draft_voice", target: { cid: "tom" } });
  });

  describe("re-voice banner", () => {
    const storyRows = (lic: string | null) => [
      { id: "ana", token: "ana", kind: "character", name: "Ana", needs_sheet: true, needs_voice: true, sheet_state: "none", voice_state: "approved", voice_licence: lic },
    ];
    const withRows = (r: unknown[]) => {
      mockFetch(() => new Response("{}"));
      const base = (fetch as any).getMockImplementation();
      vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) =>
        path === "/api/stories/tale/cast" ? new Response(JSON.stringify(r)) : path === "/api/films/demo/cast" ? new Response(JSON.stringify(r)) : base(path, init)));
    };
    const jobPosts = () => calls.filter((c) => c.path === "/api/jobs" && c.method === "POST");

    it("offers Re-voice with Qwen3 on a story with a noncommercial voice, after a confirm", async () => {
      withRows(storyRows("noncommercial"));
      const confirm = vi.fn(() => true);
      vi.stubGlobal("confirm", confirm);
      open("/stories/tale/cast");
      await userEvent.click(await screen.findByRole("button", { name: "Re-voice with Qwen3" }));
      expect(confirm).toHaveBeenCalledWith("Set aside every designed voice's auditions and reference, switch this story to qwen3, and re-speak every line on the next run? Your own recorded voices are kept.");
      expect(jobPosts()[0].body).toMatchObject({ job: "story.revoice", target: {} });
    });

    it("does nothing when the confirm is declined", async () => {
      withRows(storyRows("unknown"));
      vi.stubGlobal("confirm", vi.fn(() => false));
      open("/stories/tale/cast");
      await userEvent.click(await screen.findByRole("button", { name: "Re-voice with Qwen3" }));
      expect(jobPosts()).toHaveLength(0);
    });

    it("says noncommercial when any voice is noncommercial, even after an unknown one", async () => {
      const ana = storyRows("unknown")[0];
      withRows([ana, { ...ana, id: "bo", token: "bo", name: "Bo", voice_licence: "noncommercial" }]);
      open("/stories/tale/cast");
      expect(await screen.findByText(/licence is noncommercial/)).toBeInTheDocument();
      expect(screen.queryByText(/licence is unknown/)).not.toBeInTheDocument();
    });

    it("shows no banner when no voice has a licence flag", async () => {
      withRows(storyRows(null));
      open("/stories/tale/cast");
      await screen.findByText("Ana");
      expect(screen.queryByRole("button", { name: "Re-voice with Qwen3" })).not.toBeInTheDocument();
    });

    it("never shows it for a film", async () => {
      withRows(storyRows("noncommercial").map((r) => ({ ...r, token: "character:ana" })));
      open("/films/demo/cast");
      await screen.findByText("Ana");
      expect(screen.queryByRole("button", { name: "Re-voice with Qwen3" })).not.toBeInTheDocument();
    });
  });

  it("has no voice section for a location", async () => {
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast/location%3Amira");
    expect(await screen.findByText("Reference sheets")).toBeInTheDocument();
    expect(screen.queryByText("Auditions")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Draft voice" })).not.toBeInTheDocument();
  });

  it("story cast draws sheets with story.sheets and auditions with story.audition", async () => {
    mockFetch(() => new Response("{}"));
    open("/stories/tale/cast/ana");
    await userEvent.click(await screen.findByRole("button", { name: "Draw more" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toMatchObject({ job: "story.sheets", target: { cid: "ana" } });
    expect(screen.queryByRole("button", { name: "Draft voice" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Audition" }));
    expect(calls.filter((c) => c.path === "/api/jobs" && c.method === "POST")[1].body).toMatchObject({ job: "story.audition", target: { cid: "ana" } });
  });

  it("story cast with a voice auditions again with story.audition", async () => {
    mockFetch(() => new Response("{}"));
    const base = (fetch as any).getMockImplementation();
    vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) =>
      path === "/api/stories/tale/cast/ana" ? new Response(JSON.stringify({ ...mira, id: "ana", token: "ana" })) : base(path, init)));
    open("/stories/tale/cast/ana");
    await userEvent.click(await screen.findByRole("button", { name: "Audition again" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toMatchObject({ job: "story.audition", target: { cid: "ana" } });
  });

  it("disables Draw more and Audition while the same job is queued or running", async () => {
    mockFetch(() => new Response("{}"));
    const base = (fetch as any).getMockImplementation();
    const job = (kind: string, state: string, target: object) => ({ id: kind, kind, project: { kind: "film", name: "demo" }, state, target, label: kind, created: 1, started: 1, log_tail: [] });
    vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) =>
      path === "/api/jobs" && (init?.method ?? "GET") === "GET"
        ? new Response(JSON.stringify([job("film.sheets", "running", { token: "character:mira" }), job("film.audition", "queued", { cid: "tom" })]))
        : base(path, init)));
    open("/films/demo/cast/character%3Amira");
    await screen.findByRole("button", { name: "Draw more" });
    await waitFor(() => expect(screen.getByRole("button", { name: "Draw more" })).toBeDisabled());
    expect(screen.getByRole("button", { name: "Audition again" })).toBeEnabled();     // that one is for tom
  });

  it("style row edits style", async () => {
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast");
    const list = await screen.findByLabelText("List");
    const first = within(list).getAllByRole("button")[0];
    expect(first).toHaveTextContent("Style");
    expect(first).not.toHaveTextContent("sheet:");
    await userEvent.click(first);
    const box = await screen.findByLabelText("Style");
    expect(box).toHaveValue("watercolor");
    expect(calls.some((c) => c.path.startsWith("/api/films/demo/cast/%40style"))).toBe(false);
    await userEvent.clear(box);
    await userEvent.type(box, "noir");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.path).toBe("/api/films/demo/style");
    expect(patch.body).toEqual({ set: { style: "noir" }, expect: { style: "watercolor" } });
    expect(await screen.findByText("all keyframes are now stale")).toBeInTheDocument();
    expect(screen.queryByLabelText("Style")).toBeNull();
  });

  it("settings row edits pronunciations", async () => {
    mockFetch(() => new Response("{}"));
    open("/stories/tale/cast");
    const first = within(await screen.findByLabelText("List")).getAllByRole("button")[0];
    expect(first).toHaveTextContent("Style & words");
    await userEvent.click(first);
    await userEvent.click(await screen.findByRole("button", { name: "Add" }));
    await userEvent.type(screen.getByLabelText("Pronunciations key 1"), "Xi");
    await userEvent.type(screen.getByLabelText("Pronunciations value 1"), "shee");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.path).toBe("/api/stories/tale/settings");
    expect(patch.body).toEqual({ set: { pronunciations: { Xi: "shee" } }, expect: { pronunciations: {} } });
    expect(await screen.findByText("2 lines are now stale")).toBeInTheDocument();
  });

  it("edit opens, saves and shows effects for a cast member", async () => {
    mockFetch(() => new Response("{}"));
    const base = fetch as unknown as ReturnType<typeof vi.fn>;
    const orig = base.getMockImplementation()! as (path: string, init?: RequestInit) => Promise<Response>;
    let done = false;
    base.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/films/demo/cast/character%3Amira") {
        if (init?.method === "PATCH") {
          done = true;
          calls.push({ path, method: "PATCH", body: JSON.parse(String(init.body)) });
          return new Response(JSON.stringify({ detail: { ...mira, description: "A short sailor", edit: [field("description", "Description", "textarea", "A short sailor")] }, changed: ["description"], effects: ["sheets are now stale"], notes: [] }));
        }
        return new Response(JSON.stringify(done ? { ...mira, description: "A short sailor", edit: [] } : { ...mira, edit: [field("description", "Description", "textarea", "A tall sailor")] }));
      }
      return orig(path, init);
    });
    open("/films/demo/cast/character%3Amira");
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const box = screen.getByLabelText("Description");
    await userEvent.clear(box);
    await userEvent.type(box, "A short sailor");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.method === "PATCH")!.path).toBe("/api/films/demo/cast/character%3Amira");
    expect(await screen.findByText("sheets are now stale")).toBeInTheDocument();
    expect(screen.getByText("A short sailor")).toBeInTheDocument();
  });

  it("switching item with unsaved edits asks first", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    mockFetch(() => new Response("{}"));
    open("/films/demo/cast/%40style");
    await userEvent.type(await screen.findByLabelText("Style"), "!");
    await userEvent.click(screen.getByRole("button", { name: /Tom/ }));
    expect(confirm).toHaveBeenCalledWith("Discard your changes?");
    expect(screen.getByLabelText("Style")).toHaveValue("watercolor!");
    confirm.mockRestore();
  });
});
