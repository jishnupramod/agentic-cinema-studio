import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../App";
import { FilmTab } from "./FilmTab";

class FakeES {
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const field = (path: string, label: string, kind: string, value: unknown) => ({ path, label, kind, value, options: null, nullable: false, min: null, max: null, help: null });
const film = {
  name: "x", title: "X", fps: 24, width: 1280, height: 720, status_line: "0/2", sound_line: null,
  shots: [
    { id: "s01_sh01", scene: "s01", status: "keyframe_ready", duration: 3, flags: ["needs_you"], thumb: null, line: "She opens the door.", note: "Her coat is wrong.", needs_you: true, waiting: "keyframe" },
    { id: "s01_sh02", scene: "s01", status: "planned", duration: 2, flags: ["running"], thumb: null, line: "He waits.", note: null, needs_you: false, waiting: null },
  ],
};
const detail = {
  id: "s01_sh01", scene: "s01", duration: 3, action: "She opens the door.", camera: "wide", characters: ["ana"], location: "hall",
  dialogue: "Hello there", approved: { keyframe: null, video: null, dialogue: null },
  keyframes: [{ id: "t001", file: "/media/film/x/k.png", missing: false, outcome: "ok", error: null, review: null, approved: false, created: "c1" }],
  videos: [],
  dialogue_takes: [{ id: "d001", file: "/media/film/x/d.wav", missing: false, outcome: "ok", verdict: "pass", wer: 0.05, transcript: "hello there", reasons: [], duration: 1.9, approved: false }],
  sound_here: [{ id: "amb1", kind: "ambience", prompt: "wind", state: "none" }],
};

let calls: { path: string; method: string; body: unknown }[];
function mockFetch(handler?: (path: string, method: string) => unknown) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path, method, body });
    const custom = handler?.(path, method);
    if (custom !== undefined) return new Response(JSON.stringify(custom));
    if (path === "/api/films/x") return new Response(JSON.stringify(film));
    if (path === "/api/films/x/shots/s01_sh01") return new Response(JSON.stringify(detail));
    if (path === "/api/projects") return new Response(JSON.stringify([{ kind: "film", name: "x", title: "X", thumb: null, status_line: "0/2", modified: 1 }]));
    if (path === "/api/jobs") return new Response(JSON.stringify(method === "POST" ? { id: "j1" } : []));
    return new Response("{}", { status: 404 });
  }));
}
function open(path: string) {
  render(<MemoryRouter initialEntries={[path]} future={future}><App filmTab={FilmTab} /></MemoryRouter>);
}

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

describe("FilmShots", () => {
  it("shows the shots as storyboard panels; a shot that needs you has its actions on the panel", async () => {
    mockFetch();
    open("/films/x/shots");
    const board = await screen.findByLabelText("Storyboard");
    const flagged = (await within(board).findByText("s01_sh01")).closest(".panel")! as HTMLElement;
    expect(flagged).toHaveClass("need");
    expect(within(flagged).getByText("She opens the door.")).toHaveClass("panel-line");
    expect(within(flagged).getByText("Her coat is wrong.")).toHaveClass("note-need");
    await userEvent.click(within(flagged).getByRole("button", { name: "Redraw" }));
    const post = calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!;
    expect(post.body).toEqual({ project: { kind: "film", name: "x" }, job: "film.keyframe", target: { shot: "s01_sh01" } });
    const other = within(board).getByText("s01_sh02").closest(".panel")! as HTMLElement;
    expect(other).not.toHaveClass("need");
    expect(within(other).queryByRole("button", { name: "Pick a take" })).toBeNull();
    expect(within(other).getByText("making…")).toBeInTheDocument();
    expect(within(other).getByText("keyframe next")).toBeInTheDocument();
    await userEvent.click(within(flagged).getByRole("button", { name: "Pick a take" }));
    expect(await screen.findByText("She opens the door.", { selector: "p" })).toBeInTheDocument();
  });

  it("Redraw makes the kind of take that waits, and unfinished shots say what comes next", async () => {
    mockFetch((p) => (p === "/api/films/x"
      ? { ...film, shots: [
          { ...film.shots[0], status: "video_ready", waiting: "video" },
          { ...film.shots[1], status: "keyframe_approved", flags: [] },
          { ...film.shots[1], id: "s02_sh01", status: "approved", flags: [], note: "approved ✓" },
        ] }
      : undefined));
    open("/films/x/shots");
    const board = await screen.findByLabelText("Storyboard");
    const flagged = (await within(board).findByText("s01_sh01")).closest(".panel")! as HTMLElement;
    await userEvent.click(within(flagged).getByRole("button", { name: "Redraw" }));
    expect(calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!.body).toEqual(
      { project: { kind: "film", name: "x" }, job: "film.video", target: { shot: "s01_sh01" } });
    expect(within(flagged).getByText("video next")).toBeInTheDocument();
    const keyed = within(board).getByText("s01_sh02").closest(".panel")! as HTMLElement;
    expect(within(keyed).getByText("video next")).toBeInTheDocument();
    expect(within(keyed).queryByText("approved ✓")).toBeNull();
    const done = within(board).getByText("s02_sh01").closest(".panel")! as HTMLElement;
    expect(within(done).getByText("approved ✓")).toBeInTheDocument();
    expect(within(done).queryByText(/next$/)).toBeNull();
  });

  it("lists shots with flags and shows the selected shot's inspector", async () => {
    mockFetch();
    open("/films/x/shots/s01_sh01");
    const list = await screen.findByLabelText("List");
    expect(await within(list).findByText("s01_sh02")).toBeInTheDocument();
    expect(within(list).getByText("making…")).toBeInTheDocument();
    const insp = screen.getByLabelText("Inspector");
    expect(await within(insp).findByText("She opens the door.", { selector: "p" })).toBeInTheDocument();
    expect(within(insp).getByText("Keyframes")).toBeInTheDocument();
    expect(within(insp).getByText("Dialogue")).toBeInTheDocument();
    expect(within(insp).getByText("Hello there")).toBeInTheDocument();
    expect(within(insp).getByRole("link", { name: "amb1" })).toHaveAttribute("href", "/films/x/sound/amb1");
  });

  it("rerolling keyframes posts the job", async () => {
    mockFetch();
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Keyframes")).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Reroll" }));
    const post = calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!;
    expect(post.body).toEqual({ project: { kind: "film", name: "x" }, job: "film.keyframe", target: { shot: "s01_sh01" } });
  });

  it("video Reroll waits for an approved keyframe and says why", async () => {
    mockFetch();
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    const videos = (await within(insp).findByText("Videos")).closest("section")!;
    expect(within(videos).getByRole("button", { name: "Reroll" })).toBeDisabled();
    expect(within(videos).getByText("approve a keyframe first")).toBeInTheDocument();
  });

  it("video Reroll is available once a keyframe is approved", async () => {
    mockFetch((path) => (path === "/api/films/x/shots/s01_sh01" ? { ...detail, approved: { ...detail.approved, keyframe: "t001" } } : undefined));
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    const videos = (await within(insp).findByText("Videos")).closest("section")!;
    expect(within(videos).getByRole("button", { name: "Reroll" })).toBeEnabled();
    expect(within(videos).queryByText("approve a keyframe first")).toBeNull();
  });

  it("choosing a shot with the arrow keys focuses its first take, so A approves it", async () => {
    mockFetch((path, method) => (path === "/api/films/x/approve" && method === "POST" ? { detail, notes: [] } : undefined));
    open("/films/x/shots");
    await screen.findByRole("button", { name: /s01_sh01/ });
    await userEvent.keyboard("{ArrowDown}");
    await within(await screen.findByLabelText("Inspector")).findByText("She opens the door.");
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-take", "t001"));
    await userEvent.keyboard("a");
    await waitFor(() => expect(calls.find((c) => c.path === "/api/films/x/approve")?.body).toEqual({ kind: "keyframe", shot: "s01_sh01", take: "t001" }));
  });

  it("does not take focus away from a text field", async () => {
    mockFetch();
    render(<MemoryRouter initialEntries={["/films/x/shots/s01_sh01"]} future={future}><input aria-label="note" /><App filmTab={FilmTab} /></MemoryRouter>);
    const field = screen.getByLabelText("note");
    field.focus();
    await within(await screen.findByLabelText("Inspector")).findByText("She opens the door.");
    expect(document.activeElement).toBe(field);
  });

  it("keeps Render preview disabled while a preview job is pending", async () => {
    mockFetch((path, method) => {
      if (path === "/api/films/x/preview") return { file: null, rendered: null };
      if (path === "/api/jobs" && method === "GET") return [{ id: "j", kind: "film.preview", project: { kind: "film", name: "x" }, state: "running", target: {}, label: "preview", created: 1, started: 1, log_tail: [] }];
    });
    open("/films/x/preview");
    await screen.findByText(/No preview yet/);
    await waitFor(() => expect(screen.getByRole("button", { name: "Render preview" })).toBeDisabled());
  });

  it("approving a dialogue take posts kind dialogue and shows the notes", async () => {
    mockFetch((path, method) =>
      path === "/api/films/x/approve" && method === "POST"
        ? { detail, notes: ["duration set to 1.9 s"] }
        : undefined,
    );
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    const section = (await within(insp).findByText("Dialogue", { selector: "h3" })).closest("section")!;
    await userEvent.click(within(section).getByRole("button", { name: "Approve" }));
    const post = calls.find((c) => c.path === "/api/films/x/approve")!;
    expect(post.body).toEqual({ kind: "dialogue", shot: "s01_sh01", take: "d001" });
    expect(await screen.findByText("duration set to 1.9 s")).toBeInTheDocument();
  });

  it("busts the cache for dialogue audio", async () => {
    mockFetch();
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    await within(insp).findByText("Hello there");
    const audio = insp.querySelector("audio")!;
    expect(audio.getAttribute("src")).toContain("/media/film/x/d.wav?v=");
  });

  it("hides the dialogue section for a shot without a line", async () => {
    mockFetch((path) => (path === "/api/films/x/shots/s01_sh01" ? { ...detail, dialogue: null, dialogue_takes: [] } : undefined));
    open("/films/x/shots/s01_sh01");
    const insp = await screen.findByLabelText("Inspector");
    await within(insp).findByText("Keyframes");
    expect(within(insp).queryByText("Dialogue", { selector: "h3" })).toBeNull();
  });

  it("selecting a shot loads it into the inspector", async () => {
    mockFetch();
    open("/films/x/shots");
    await userEvent.click(await screen.findByRole("button", { name: /s01_sh01/ }));
    expect(await screen.findByText("She opens the door.", { selector: "p" })).toBeInTheDocument();
  });

  it("shows the preview with its render time and a render button", async () => {
    mockFetch((path) => (path === "/api/films/x/preview" ? { file: "/media/film/x/p.mp4", rendered: Date.now() / 1000 - 300 } : undefined));
    open("/films/x/preview");
    expect(await screen.findByText(/rendered 5 min ago/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Render preview" }));
    const post = calls.find((c) => c.path === "/api/jobs" && c.method === "POST")!;
    expect(post.body).toEqual({ project: { kind: "film", name: "x" }, job: "film.preview", target: {} });
  });

  it("shows an empty state when there is no preview", async () => {
    mockFetch((path) => (path === "/api/films/x/preview" ? { file: null, rendered: null } : undefined));
    open("/films/x/preview");
    expect(await screen.findByText(/No preview yet/)).toBeInTheDocument();
  });

  describe("editing", () => {
    const edit = [field("action", "Action", "textarea", "She opens the door.")];
    const saved = { detail: { ...detail, action: "She slams the door.", edit: [field("action", "Action", "textarea", "She slams the door.")] }, changed: ["action"], effects: ["keyframe is now stale"], notes: ["dialogue unchanged"] };

    it("edit opens, saves and shows effects", async () => {
      let done = false;
      mockFetch((p, m) => {
        if (m === "PATCH") done = true;
        if (p === "/api/films/x/shots/s01_sh01") return m === "PATCH" ? saved : done ? saved.detail : { ...detail, edit, stale: {} };
      });
      open("/films/x/shots/s01_sh01");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      expect(screen.queryByText("She opens the door.", { selector: "p" })).toBeNull();
      const box = screen.getByLabelText("Action");
      await userEvent.clear(box);
      await userEvent.type(box, "She slams the door.");
      await userEvent.click(screen.getByRole("button", { name: "Save" }));
      const patch = calls.find((c) => c.method === "PATCH")!;
      expect(patch.path).toBe("/api/films/x/shots/s01_sh01");
      expect(patch.body).toEqual({ set: { action: "She slams the door." }, expect: { action: "She opens the door." } });
      const status = await screen.findByRole("status");
      expect(status).toHaveTextContent("keyframe is now stale");
      expect(status).toHaveTextContent("dialogue unchanged");
      expect(screen.getByText("She slams the door.", { selector: "p" })).toBeInTheDocument();
      expect(screen.queryByLabelText("Action")).toBeNull();
    });

    it("e opens the form", async () => {
      mockFetch((p) => (p === "/api/films/x/shots/s01_sh01" ? { ...detail, edit, stale: {} } : undefined));
      open("/films/x/shots/s01_sh01");
      await screen.findByRole("button", { name: "Edit" });
      await userEvent.keyboard("e");
      expect(await screen.findByLabelText("Action")).toBeInTheDocument();
    });

    it("stale chip shows", async () => {
      mockFetch((p) => {
        if (p === "/api/films/x") return { ...film, shots: [{ ...film.shots[0], flags: ["stale"] }, film.shots[1]] };
        if (p === "/api/films/x/shots/s01_sh01") return { ...detail, edit, approved: { keyframe: "t001", video: null, dialogue: null }, stale: { keyframe: "prompt changed" } };
      });
      open("/films/x/shots/s01_sh01");
      const list = await screen.findByLabelText("List");
      const chip = await within(list).findByText("stale");
      expect(chip).toHaveClass("chip", "stale");
      const insp = screen.getByLabelText("Inspector");
      expect(await within(insp).findByText("Stale keyframe")).toBeInTheDocument();
      expect(within(insp).getAllByText("prompt changed").length).toBeGreaterThan(0);
      expect(within(insp).getByText("stale — prompt changed")).toBeInTheDocument();
    });

    it("switching item with unsaved edits asks first", async () => {
      const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
      mockFetch((p) => (p === "/api/films/x/shots/s01_sh01" ? { ...detail, edit, stale: {} } : undefined));
      open("/films/x/shots/s01_sh01");
      await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
      await userEvent.type(screen.getByLabelText("Action"), "!");
      await userEvent.click(screen.getByRole("button", { name: /s01_sh02/ }));
      expect(confirm).toHaveBeenCalledWith("Discard your changes?");
      expect(screen.getByLabelText("Action")).toHaveValue("She opens the door.!");
      confirm.mockReturnValue(true);
      await userEvent.click(screen.getByRole("button", { name: /s01_sh02/ }));
      await waitFor(() => expect(screen.queryByLabelText("Action")).toBeNull());
      confirm.mockRestore();
    });
  });
});
