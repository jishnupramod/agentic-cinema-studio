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

const field = (path: string, label: string, kind: string, value: unknown) => ({ path, label, kind, value, options: null, nullable: false, min: null, max: null, help: null });
const story = {
  name: "t", title: "T", aspect: "16:9", status_line: "1/2",
  beats: [
    { id: "b01", kind: "image", summary: "A door", image_picked: false, lines_voiced: 1, lines_total: 2, flags: ["needs_you"], thumb: null, line: "Who is there?", note: "extra hand", needs_you: true, waiting: "image" },
    { id: "b02", kind: "image", summary: "The end", image_picked: true, lines_voiced: 0, lines_total: 0, flags: [], thumb: "/media/story/t/b02.png", line: null, note: "approved ✓", needs_you: false, waiting: null },
    { id: "b03", kind: "card", summary: "Chapter Two", image_picked: false, lines_voiced: 0, lines_total: 0, flags: [], thumb: null, line: null, note: null, needs_you: false, waiting: null },
  ],
};
const beat = {
  id: "b01", kind: "image", picture: "A red door in rain", cast: ["ana"], card: null, overlay: null,
  image_takes: [{ id: "i001", file: "/media/story/t/i.png", missing: false, outcome: "ok", error: null, verdict: "fail", problems: ["extra hand"], picked: false, created: "c1" }],
  lines: [
    { n: 1, speaker: "ana", text: "Who is there?", picked: null, takes: [] },
    { n: 2, speaker: "bo", text: "Me.", picked: null, takes: [{ id: "l001", file: "/media/story/t/l.wav", missing: false, outcome: "ok", verdict: "pass", wer: 0, transcript: "me", reasons: [], duration: 0.8, picked: false }] },
  ],
};
const cue = {
  row: { id: "theme 1", kind: "music", where: "b01 – b02", prompt: "slow piano", state: "ok", picked: null, note: "runs long" },
  takes: [{ id: "m001", file: "/media/story/t/m.wav", missing: false, outcome: "ok", error: null, verdict: "pass", reasons: [], seconds: 12.34, picked: false }],
};

let calls: { path: string; method: string; body: unknown }[];
function mockFetch(handler?: (path: string, method: string) => unknown, pickFail?: Response) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const custom = handler?.(path, method);
    if (custom !== undefined) return new Response(JSON.stringify(custom));
    if (pickFail && method === "POST" && path.includes("pick")) return pickFail;
    if (path === "/api/stories/t") return new Response(JSON.stringify(story));
    if (path === "/api/stories/t/beats/b01") return new Response(JSON.stringify(beat));
    if (path === "/api/stories/t/music") return new Response(JSON.stringify({ cues: [cue.row], notes: ["list note"], problems: [] }));
    if (path === "/api/stories/t/music/theme%201") return new Response(JSON.stringify(cue));
    if (path === "/api/projects") return new Response(JSON.stringify([{ kind: "story", name: "t", title: "T", thumb: null, status_line: "", modified: 1 }]));
    if (path === "/api/jobs") return new Response(JSON.stringify(method === "POST" ? { id: "j1" } : []));
    return new Response("{}", { status: 404 });
  }));
}
const open = (path: string) =>
  render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);
const post = (p: string) => calls.find((c) => c.path === p && c.method === "POST")!;

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

describe("StoryBeats", () => {
  it("shows the beats as storyboard panels: picture, Beat N, the line and a pencilled note", async () => {
    mockFetch();
    open("/stories/t/beats");
    const board = await screen.findByLabelText("Storyboard");
    const flagged = (await within(board).findByText("Beat 1")).closest(".panel")!;
    expect(flagged).toHaveClass("need");
    expect(within(flagged as HTMLElement).getByText("Who is there?")).toHaveClass("panel-line");
    expect(within(flagged as HTMLElement).getByText("extra hand")).toHaveClass("note-need");
    expect(within(flagged as HTMLElement).getByRole("button", { name: "Pick a take" })).toBeInTheDocument();
    expect(within(flagged as HTMLElement).getByRole("button", { name: "Redraw" })).toBeInTheDocument();
    const done = within(board).getByText("Beat 2").closest(".panel")! as HTMLElement;
    expect(done).not.toHaveClass("need");
    expect(within(done).getByText("approved ✓")).toHaveClass("note");
    expect(done.querySelector("img")).toHaveAttribute("src", expect.stringContaining("/media/story/t/b02.png"));
    expect(within(done).queryByRole("button", { name: "Pick a take" })).toBeNull();
    expect(within(done).queryByRole("button", { name: "Redraw" })).toBeNull();
    const card = within(board).getByText("Beat 3").closest(".panel")! as HTMLElement;
    expect(within(card).getByText("Chapter Two")).toBeInTheDocument();   // a card shows its title in place of a picture
    expect(screen.queryByLabelText("List")).toBeNull();                  // the board takes the whole centre
  });

  it("tells screen readers a panel needs you", async () => {
    mockFetch();
    open("/stories/t/beats");
    const board = await screen.findByLabelText("Storyboard");
    expect(await within(board).findByRole("button", { name: "Beat 1" })).toHaveAccessibleDescription(/needs you/);
    expect(within(board).getByRole("button", { name: "Beat 2" })).not.toHaveAccessibleDescription(/needs you/);
  });

  it("a beat waiting only on a line offers Pick a take, which opens its lines, and no Redraw", async () => {
    mockFetch((p) => (p === "/api/stories/t"
      ? { ...story, beats: [{ ...story.beats[0], waiting: "line", note: "Mumbled." }, story.beats[1]] }
      : undefined));
    open("/stories/t/beats");
    const board = await screen.findByLabelText("Storyboard");
    const panel = (await within(board).findByText("Beat 1")).closest(".panel")! as HTMLElement;
    expect(within(panel).queryByRole("button", { name: "Redraw" })).toBeNull();
    await userEvent.click(within(panel).getByRole("button", { name: "Pick a take" }));
    await screen.findByText("A red door in rain");
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-take", "l001"));   // line 2's take
  });

  it("Pick a take opens the beat, Redraw queues a new picture, and clicking a panel opens its detail", async () => {
    mockFetch();
    open("/stories/t/beats");
    const board = await screen.findByLabelText("Storyboard");
    const flagged = (await within(board).findByText("Beat 1")).closest(".panel")! as HTMLElement;
    await userEvent.click(within(flagged).getByRole("button", { name: "Redraw" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.image", target: { beat: "b01" } });
    expect(screen.queryByText("A red door in rain")).toBeNull();          // Redraw stays on the board
    await userEvent.click(within(flagged).getByRole("button", { name: "Pick a take" }));
    expect(await screen.findByText("A red door in rain")).toBeInTheDocument();
    // with a beat open, the panels run down the list column and the open one is marked
    const list = screen.getByLabelText("List");
    expect(within(list).getByRole("button", { name: "Beat 1" })).toHaveAttribute("aria-current", "true");
    await userEvent.click(within(list).getByRole("button", { name: "Beat 2" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/stories/t/beats/b02")).toBe(true));
  });

  it("shows picture, cast, takes and lines", async () => {
    mockFetch();
    open("/stories/t/beats/b01");
    const insp = await screen.findByLabelText("Inspector");
    expect(await within(insp).findByText("A red door in rain")).toBeInTheDocument();
    expect(within(insp).getByText("ana", { selector: ".chip" })).toBeInTheDocument();
    expect(within(insp).getByText("fail")).toBeInTheDocument();
    expect(within(insp).getByText("Who is there?")).toBeInTheDocument();
    expect(within(insp).getByText("Line 2", { selector: "h3" })).toBeInTheDocument();
    expect(insp.querySelector("audio")!.getAttribute("src")).toContain("/media/story/t/l.wav?v=");
  });

  it("shows a card beat's fields", async () => {
    mockFetch((p) => (p === "/api/stories/t/beats/b01" ? { ...beat, kind: "card", card: { title: "Chapter One" }, lines: [], image_takes: [] } : undefined));
    open("/stories/t/beats/b01");
    expect(await screen.findByText("Chapter One")).toBeInTheDocument();
    expect(screen.queryByText("Image", { selector: "h3" })).toBeNull();
  });

  it("picks an image take", async () => {
    mockFetch((p, m) => (p === "/api/stories/t/pick" && m === "POST" ? { detail: beat } : undefined));
    open("/stories/t/beats/b01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Image", { selector: "h3" })).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Pick" }));
    expect(post("/api/stories/t/pick").body).toEqual({ what: "image", beat: "b01", take: "i001" });
  });

  it("picks a line take with its 1-based number and rerolls a line", async () => {
    mockFetch((p, m) => (p === "/api/stories/t/pick" && m === "POST" ? { detail: beat } : undefined));
    open("/stories/t/beats/b01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Line 2", { selector: "h3" })).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Pick" }));
    expect(post("/api/stories/t/pick").body).toEqual({ what: "line", beat: "b01", line: 2, take: "l001" });
    await userEvent.click(within(section).getByRole("button", { name: "Reroll" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.line", target: { beat: "b01", line: 2 } });
  });

  it("rerolls the image", async () => {
    mockFetch();
    open("/stories/t/beats/b01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Image", { selector: "h3" })).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Reroll" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.image", target: { beat: "b01" } });
  });

  it("offers Pick anyway after a refusal that can be forced", async () => {
    mockFetch(undefined, new Response(JSON.stringify({ error: "check failed", can_force: true }), { status: 409 }));
    open("/stories/t/beats/b01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Image", { selector: "h3" })).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Pick" }));
    expect(await within(section).findByText(/check failed/)).toBeInTheDocument();
    await userEvent.click(within(section).getByRole("button", { name: "Pick anyway" }));
    const picks = calls.filter((c) => c.path === "/api/stories/t/pick");
    expect(picks[1].body).toEqual({ what: "image", beat: "b01", take: "i001", force: true });
  });

  describe("editing", () => {
    const edit = [field("picture", "Picture", "textarea", "A red door in rain")];
    const saved = { detail: { ...beat, picture: "A blue door", edit: [field("picture", "Picture", "textarea", "A blue door")] }, changed: ["picture"], effects: ["image b01 is now stale"], notes: ["1 line unchanged"] };

    it("edit opens, saves and shows effects", async () => {
      let done = false;
      mockFetch((p, m) => {
        if (m === "PATCH") done = true;
        if (p === "/api/stories/t/beats/b01") return m === "PATCH" ? saved : done ? saved.detail : { ...beat, edit, image_stale: false };
      });
      open("/stories/t/beats/b01");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      const box = screen.getByLabelText("Picture");
      await userEvent.clear(box);
      await userEvent.type(box, "A blue door");
      await userEvent.click(screen.getByRole("button", { name: "Save" }));
      expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ set: { picture: "A blue door" }, expect: { picture: "A red door in rain" } });
      const status = await screen.findByRole("status");
      expect(status).toHaveTextContent("image b01 is now stale");
      expect(status).toHaveTextContent("1 line unchanged");
      expect(screen.getByText("A blue door")).toBeInTheDocument();
      expect(screen.queryByLabelText("Picture")).toBeNull();
    });

    it("stale chip shows", async () => {
      mockFetch((p) => {
        if (p === "/api/stories/t") return { ...story, beats: [{ ...story.beats[0], flags: ["stale"] }, story.beats[1]] };
        if (p === "/api/stories/t/beats/b01")
          return { ...beat, edit, image_stale: true, image_takes: [{ ...beat.image_takes[0], picked: true }], lines: [{ ...beat.lines[1], stale: true, picked: "l001", takes: [{ ...beat.lines[1].takes[0], picked: true }] }] };
      });
      open("/stories/t/beats/b01");
      const list = await screen.findByLabelText("List");
      expect(await within(list).findByText("stale")).toHaveClass("chip", "stale");
      const insp = screen.getByLabelText("Inspector");
      expect(await within(insp).findByText("stale — picture, cast, style or a sheet changed")).toBeInTheDocument();
      expect(within(insp).getByText("stale — text, speaker or pronunciation changed")).toBeInTheDocument();
    });

    it("switching item with unsaved edits asks first", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      mockFetch((p) => (p === "/api/stories/t/beats/b01" ? { ...beat, edit, image_stale: false } : undefined));
      open("/stories/t/beats/b01");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      await userEvent.type(screen.getByLabelText("Picture"), "!");
      await userEvent.click(screen.getByRole("button", { name: "Beat 2" }));
      expect(confirm).toHaveBeenCalledWith("Discard your changes?");
      expect(screen.getByLabelText("Picture")).toHaveValue("A red door in rain!");
      confirm.mockRestore();
    });
  });
});

describe("StoryMusic and StoryRender", () => {
  it("lists cues, encodes the id in the path and shows the panel", async () => {
    mockFetch();
    open("/stories/t/music/theme%201");
    const list = await screen.findByLabelText("List");
    expect(await within(list).findByText("theme 1")).toBeInTheDocument();
    expect(within(list).getByText("list note")).toBeInTheDocument();
    const insp = screen.getByLabelText("Inspector");
    expect(await within(insp).findByText("slow piano")).toBeInTheDocument();
    expect(within(insp).getByText("runs long")).toBeInTheDocument();
  });

  it("picks a music take and rerolls it", async () => {
    mockFetch((p, m) => (p.endsWith("/pick") && m === "POST" ? { detail: cue, notes: ["mistimed by 2 s"] } : undefined));
    open("/stories/t/music/theme%201");
    const insp = await screen.findByLabelText("Inspector");
    await userEvent.click(await within(insp).findByRole("button", { name: "Pick" }));
    expect(post("/api/stories/t/music/theme%201/pick").body).toEqual({ take: "m001" });
    expect(await screen.findByText("mistimed by 2 s")).toBeInTheDocument();
    await userEvent.click(within(insp).getByRole("button", { name: "Reroll" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.music", target: { cue: "theme 1" } });
  });

  it("keeps the render buttons disabled while that render is queued or running", async () => {
    mockFetch((p, m) => (p === "/api/stories/t/render" ? { preview: null, final: null }
      : p === "/api/jobs" && m === "GET"
        ? [{ id: "j", kind: "story.render", project: { kind: "story", name: "t" }, state: "queued", target: {}, label: "render", created: 1, log_tail: [] }]
        : undefined));
    open("/stories/t/render");
    await screen.findByText(/No final yet/);
    expect(await screen.findByRole("button", { name: "Render final" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Render preview" })).toBeEnabled();
  });

  it("renders preview and final players and queues renders", async () => {
    const now = Date.now() / 1000;
    mockFetch((p) => (p === "/api/stories/t/render"
      ? { preview: { file: "/media/story/t/p.mp4", rendered: now - 300, path: "export/preview.mp4" }, final: null }
      : undefined));
    open("/stories/t/render");
    expect(await screen.findByText(/rendered 5 min ago/)).toBeInTheDocument();
    expect(screen.getByText("export/preview.mp4")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Show preview in Finder" }));
    expect(post("/api/stories/t/reveal").body).toEqual({ path: "export/preview.mp4" });
    expect(screen.getByText(/No final yet/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Render preview" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.render_preview", target: {} });
    await userEvent.click(screen.getByRole("button", { name: "Render final" }));
    expect(calls.filter((c) => c.path === "/api/jobs" && c.method === "POST")[1].body).toEqual({
      project: { kind: "story", name: "t" }, job: "story.render", target: {},
    });
  });
});
