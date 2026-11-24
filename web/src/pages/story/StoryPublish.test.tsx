import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../../App";
import type { PublishThumb, PublishView } from "../../types";

let streams: FakeES[] = [];
class FakeES {
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  handlers: Record<string, ((e: Event) => void)[]> = {};
  constructor() { streams.push(this); }
  addEventListener(type: string, h: (e: Event) => void) { (this.handlers[type] ??= []).push(h); }
  close() {}
}
/** Delivers a job state change for story t, which makes the tab refetch (as when a rebuild finishes). */
let jobSeq = 0;
function jobChanged() {
  const data = JSON.stringify({ id: `x${jobSeq++}`, kind: "story.publish", project: { kind: "story", name: "t" }, target: {}, options: {}, label: "x", argv: [], log_tail: [], state: "done", created: 1, started: 1, finished: 2, exit_code: 0 });
  act(() => streams.forEach((s) => s.handlers.job_updated?.forEach((h) => h(new MessageEvent("job_updated", { data })))));
}
const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const thumb = (n: number, o: Partial<PublishThumb> = {}): PublishThumb => ({
  n, beat: `b00${n}`, hook: `Hook words ${n}`, side: "left", status: "ok", reason: "", cover_status: "ok", cover_reason: "",
  problem: null, image: `/media/story/t/thumbnail-${n}.jpg`, cover: `/media/story/t/cover-${n}.jpg`, ...o,
});
const DESC = "A story about a door.";
function view(o: Partial<PublishView> = {}): PublishView {
  const thumbnails = [thumb(1), thumb(2), thumb(3)];
  return {
    exists: true,
    plan: {
      title: "Moon landing", alternates: ["Alt one"], description: DESC, tags: ["moon"], hashtags: ["space"],
      credits: "Made with AI.", drafted_from: "h1",
      thumbnails: thumbnails.map((t) => ({ beat: t.beat, hook: t.hook, side: t.side })),
    },
    limits: { title: 100, description: 5000, tags: 500, hashtags: 3, hook_chars: 28 },
    assembled: { title: "Moon landing", description: `${DESC}\n\n00:00 Start\n\nMade with AI.`, tags: "moon" },
    assembled_error: null, description_length: 60, notes: ["one note"], fresh: true, thumbnails,
    pictures: [1, 2, 3, 9].map((n) => ({ beat: `b00${n}`, url: `/media/story/t/b00${n}.png` })),
    checklist: ["Upload story.mp4"], folder: "export/publish",
    files: [{ label: "Video", path: "export/story.mp4", exists: true },
            { label: "Captions", path: "export/captions.srt", exists: false },
            { label: "Title", path: "export/publish/title.txt", exists: true }], ...o,
  };
}

let calls: { path: string; method: string; body: any }[];
let current: PublishView;
let patch: () => Response;
let reveal: () => Response = () => new Response(JSON.stringify({ path: "/x" }));
const open = (path: string) =>
  render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);
const post = (p: string) => calls.find((c) => c.path === p && c.method === "POST")!;
const job = (kind: string) => calls.find((c) => c.path === "/api/jobs" && c.method === "POST" && c.body.job === kind);

beforeEach(() => {
  streams = [];
  vi.stubGlobal("EventSource", FakeES);
  current = view();
  patch = () => new Response(JSON.stringify({ detail: current, changed: [] }));
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "story", name: "t", title: "T", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/stories/t/publish" && method === "PATCH") return patch();
    if (path === "/api/stories/t/publish") return ok(current);
    if (path === "/api/jobs") return ok(method === "POST" ? { id: "j1" } : []);
    if (path === "/api/stories/t/reveal") return reveal();
    return new Response("{}", { status: 404 });
  }));
});

describe("StoryPublish", () => {
  it("lists the files to upload, each one shown in Finder on click", async () => {
    reveal = () => new Response(JSON.stringify({ path: "/x" }));
    open("/stories/t/publish/kit");
    const insp = await screen.findByLabelText("Inspector");
    const video = await within(insp).findByRole("button", { name: "Show video in Finder" });
    expect(video).toHaveTextContent("export/story.mp4");
    await userEvent.click(video);
    expect(post("/api/stories/t/reveal").body).toEqual({ path: "export/story.mp4" });
    expect(within(insp).queryByRole("button", { name: "Show captions in Finder" })).toBeNull();
    expect(within(insp).getByText(/export\/captions\.srt/)).toBeInTheDocument();
    expect(within(insp).getByText(/not made yet/)).toBeInTheDocument();
    await userEvent.click(within(insp).getByRole("button", { name: "Show the kit folder in Finder" }));
    expect(calls.filter((c) => c.path === "/api/stories/t/reveal").map((c) => c.body))
      .toEqual([{ path: "export/story.mp4" }, { path: "export/publish" }]);
  });

  it("shows why Finder could not open", async () => {
    reveal = () => new Response(JSON.stringify({ error: "Show in Finder works on macOS only; the file is at /x" }), { status: 501 });
    open("/stories/t/publish/kit");
    const insp = await screen.findByLabelText("Inspector");
    await userEvent.click(await within(insp).findByRole("button", { name: "Show title in Finder" }));
    expect(await within(insp).findByText(/macOS only/)).toBeInTheDocument();
  });

  it("says plainly when the file has gone", async () => {
    reveal = () => new Response(JSON.stringify({ error: "not found" }), { status: 404 });
    open("/stories/t/publish/kit");
    const insp = await screen.findByLabelText("Inspector");
    await userEvent.click(await within(insp).findByRole("button", { name: "Show video in Finder" }));
    expect(await within(insp).findByText(/isn't there any more/)).toBeInTheDocument();
  });

  it("lists the kit parts with thumbnail status chips and an out-of-date banner", async () => {
    current = view({ fresh: false, thumbnails: [thumb(1), thumb(2, { status: "needs_you", reason: "soft" }), thumb(3)] });
    open("/stories/t/publish");
    const list = await screen.findByLabelText("List");
    expect(await within(list).findByText("Title")).toBeInTheDocument();
    const row = within(list).getByText("Thumbnail 2").closest("button")!;
    expect(within(row).getByText("needs you")).toBeInTheDocument();
    expect(within(list).getByText(/The kit is out of date/)).toBeInTheDocument();
    expect(within(list).getByText("one note")).toBeInTheDocument();
    await userEvent.click(within(list).getByRole("button", { name: "Rebuild kit" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.publish", target: {}, options: { redraft: "false" } });
  });

  it("edits the title with a counter and an alternate", async () => {
    open("/stories/t/publish/title");
    const input = await screen.findByLabelText("Title");
    expect(screen.getByText("12 / 100")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Use: Alt one" }));
    expect(input).toHaveValue("Alt one");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")).toBeTruthy());
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ set: { title: "Alt one" }, expect: { title: "Moon landing" } });
  });

  it("shows a 422 field error under the input", async () => {
    patch = () => new Response(JSON.stringify({ error: "bad", fields: { title: "101 characters — YouTube allows 100" } }), { status: 422 });
    open("/stories/t/publish/title");
    await userEvent.type(await screen.findByLabelText("Title"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("101 characters — YouTube allows 100")).toBeInTheDocument();
  });

  it("offers a reload when the file changed on disk", async () => {
    patch = () => new Response(JSON.stringify({ error: "changed" }), { status: 409 });
    open("/stories/t/publish/credits");
    await userEvent.type(await screen.findByLabelText("Credits"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/changed on disk/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload" })).toBeInTheDocument();
  });

  it("saves tags and hashtags as lists", async () => {
    open("/stories/t/publish/tags");
    const tags = await screen.findByLabelText("Tags");
    await userEvent.clear(tags);
    await userEvent.type(tags, "a, b ,, c");
    const hashtags = screen.getByLabelText("Hashtags");
    await userEvent.clear(hashtags);
    await userEvent.type(hashtags, "#One two");
    expect(screen.getByText("2 / 3")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")).toBeTruthy());
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({
      set: { tags: ["a", "b", "c"], hashtags: ["One", "two"] },
      expect: { tags: ["moon"], hashtags: ["space"] },
    });
  });

  it("redoes and accepts a thumbnail", async () => {
    current = view({ thumbnails: [thumb(1), thumb(2, { cover_status: "needs_you", cover_reason: "soft" }), thumb(3)] });
    open("/stories/t/publish/thumb-2");
    const insp = await screen.findByLabelText("Inspector");
    expect(await within(insp).findByAltText("Thumbnail 2")).toBeInTheDocument();
    expect(within(insp).getByAltText("Cover 2")).toBeInTheDocument();
    expect(within(insp).getAllByRole("button", { name: "Accept" })).toHaveLength(1);
    await userEvent.click(within(insp).getAllByRole("button", { name: "Redo with GPU" })[1]);
    expect(job("story.thumbnail_redo")!.body.target).toEqual({ n: "2", shape: "cover" });
    await userEvent.click(within(insp).getByRole("button", { name: "Accept" }));
    expect(job("story.thumbnail_accept")!.body.target).toEqual({ n: "2", shape: "cover" });
  });

  it("shows a thumbnail whose beat is gone as needing you, with the reason", async () => {
    const problem = "thumbnail 3: beat b003 no longer exists — pick another picture";
    current = view({ thumbnails: [thumb(1), thumb(2), thumb(3, { problem })] });
    open("/stories/t/publish/thumb-3");
    const list = await screen.findByLabelText("List");
    const row = (await within(list).findByText("Thumbnail 3")).closest("button")!;
    expect(within(row).getByText("needs you")).toBeInTheDocument();
    const insp = screen.getByLabelText("Inspector");
    expect(await within(insp).findByText(problem)).toBeInTheDocument();
    expect(insp.querySelector(".publish-tab")).not.toBeNull();       // the tab's styles are scoped to it
  });

  it("counts the hook trimmed, as the server does", async () => {
    open("/stories/t/publish/thumb-1");
    const hook = await screen.findByLabelText("Hook");
    expect(screen.getByText("12 / 28")).toBeInTheDocument();
    await userEvent.type(hook, "  ");
    expect(screen.getByText("12 / 28")).toBeInTheDocument();
  });

  it("counts the assembled description with the trimmed draft", async () => {
    open("/stories/t/publish/description");
    const desc = await screen.findByLabelText("Description");
    expect(screen.getByText("60 / 5000")).toBeInTheDocument();
    await userEvent.type(desc, "   ");
    expect(screen.getByText("60 / 5000")).toBeInTheDocument();
    await userEvent.type(desc, "!");
    expect(screen.getByText("64 / 5000")).toBeInTheDocument();                  // "door.   !" is 4 longer
    await userEvent.clear(desc);
    expect(screen.getByText("37 / 5000")).toBeInTheDocument();                  // no description, no blank line
  });

  it("counts the quotes YouTube adds around tags with spaces", async () => {
    open("/stories/t/publish/tags");
    const tags = await screen.findByLabelText("Tags");
    await userEvent.clear(tags);
    await userEvent.type(tags, "cold war, x");
    expect(screen.getByText("13 / 500")).toBeInTheDocument();
  });

  it("accepts a thumbnail image that needs you", async () => {
    current = view({ thumbnails: [thumb(1), thumb(2, { status: "needs_you", reason: "soft" }), thumb(3)] });
    open("/stories/t/publish/thumb-2");
    await userEvent.click(await screen.findByRole("button", { name: "Accept" }));
    expect(job("story.thumbnail_accept")!.body.target).toEqual({ n: "2", shape: "thumbnail" });
  });

  it("picks another picture and side", async () => {
    open("/stories/t/publish/thumb-1");
    await userEvent.click(await screen.findByRole("button", { name: "Picture b009" }));
    expect(screen.getByRole("button", { name: "Picture b009" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Right" }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")).toBeTruthy());
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({
      set: { "thumbnails.1.beat": "b009", "thumbnails.1.side": "right" },
      expect: { "thumbnails.1.beat": "b001", "thumbnails.1.side": "left" },
    });
  });

  it("copies the assembled description and confirms a redraft", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const confirm = vi.spyOn(window, "confirm");
    open("/stories/t/publish/kit");
    await userEvent.click(await screen.findByRole("button", { name: "Copy Description" }));
    expect(writeText).toHaveBeenCalledWith(current.assembled!.description);
    expect(await screen.findByText("Copied")).toBeInTheDocument();

    confirm.mockReturnValue(false);
    await userEvent.click(screen.getByRole("button", { name: "Redraft with the brain" }));
    expect(job("story.publish")).toBeUndefined();
    confirm.mockReturnValue(true);
    await userEvent.click(screen.getByRole("button", { name: "Redraft with the brain" }));
    await waitFor(() => expect(job("story.publish")).toBeTruthy());
    expect(job("story.publish")!.body.options).toEqual({ redraft: "true" });
    confirm.mockRestore();
  });

  it("says so when the clipboard is unavailable", async () => {
    Object.assign(navigator, { clipboard: { writeText: vi.fn().mockRejectedValue(new Error("no")) } });
    open("/stories/t/publish/kit");
    await userEvent.click(await screen.findByRole("button", { name: "Copy Tags" }));
    expect(await screen.findByText(/Copy failed — select the text/)).toBeInTheDocument();
  });

  it("offers to make the kit when there is none", async () => {
    current = view({ exists: false, plan: null, assembled: null, thumbnails: [], notes: [], fresh: false });
    open("/stories/t/publish");
    expect(await screen.findByText("No publish kit yet.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Make the kit" }));
    expect(post("/api/jobs").body).toEqual({ project: { kind: "story", name: "t" }, job: "story.publish", target: {} });
  });

  const withTitle = (title: string) => view({ plan: { ...view().plan!, title } });

  it("adopts a newer file value while the editor is clean", async () => {
    open("/stories/t/publish/title");
    const input = await screen.findByLabelText("Title");
    current = withTitle("Rebuilt title");
    jobChanged();
    await waitFor(() => expect(input).toHaveValue("Rebuilt title"));
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("keeps a dirty draft when the file changes and saves against the loaded value", async () => {
    open("/stories/t/publish/title");
    const input = await screen.findByLabelText("Title");
    await userEvent.type(input, "!");
    current = withTitle("Rebuilt title");
    jobChanged();
    await waitFor(() => expect(calls.filter((c) => c.path === "/api/stories/t/publish" && c.method === "GET").length).toBeGreaterThan(1));
    expect(input).toHaveValue("Moon landing!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")).toBeTruthy());
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ set: { title: "Moon landing!" }, expect: { title: "Moon landing" } });
  });

  it("replaces the draft with the new value on Reload after a conflict", async () => {
    patch = () => new Response(JSON.stringify({ error: "changed" }), { status: 409 });
    open("/stories/t/publish/title");
    const input = await screen.findByLabelText("Title");
    await userEvent.type(input, "!");
    current = withTitle("Rebuilt title");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await userEvent.click(await screen.findByRole("button", { name: "Reload" }));
    await waitFor(() => expect(input).toHaveValue("Rebuilt title"));
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });
});
