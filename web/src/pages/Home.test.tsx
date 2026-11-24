import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CheckResult, ProjectSummary } from "../types";
import Home from "./Home";

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const now = Date.now() / 1000;
const projects: ProjectSummary[] = [
  { kind: "film", name: "demo", title: "Demo Film", thumb: "/media/film/demo/a.png", status_line: "2/5 shots approved",
    modified: now - 7200, next: "Needs you: Keyframes", beats: null, minutes: null, needs_you: true },
  { kind: "story", name: "tale", title: "The Tale", thumb: null, status_line: "1/3 beats with a picture",
    modified: now - 30, next: "Next: Pictures", beats: 12, minutes: 4, needs_you: false },
  { kind: "story", name: "moon", title: "Man on the Moon", thumb: "/media/story/moon/b.png", status_line: "x",
    modified: now - 60, next: "Needs you: Pictures", beats: 18, minutes: 2.5, needs_you: true },
];

const row = (o: Partial<CheckResult>): CheckResult => ({
  id: "x", group: "Tools", label: "X", status: "ok", message: "", fix: "", action: null, action_args: {},
  needed_by: [], used_for: "", note: "", ...o,
});
const CHECKS = [
  row({ id: "ffmpeg", label: "ffmpeg", message: "7.1" }),
  row({ id: "comfyui", group: "Pictures & video", label: "ComfyUI", status: "missing", message: "not running",
        fix: "Open Comfy Desktop" }),
  row({ id: "voice-runtime", group: "Voice", label: "Voice runtime", status: "missing", fix: "Press Get everything" }),
  row({ id: "stable-audio", group: "Sound", label: "Stable Audio", status: "skipped" }),
];

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

type Call = { url: string; method: string; body: any };

function setup(body: unknown = projects, stories: (b: any) => Response = () => new Response("{}"), checks = CHECKS) {
  const calls: Call[] = [];
  vi.stubGlobal("EventSource", undefined);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const b = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push({ url, method: init?.method ?? "GET", body: b });
    if (url === "/api/projects") return new Response(JSON.stringify(body));
    if (url.startsWith("/api/doctor")) return new Response(JSON.stringify({ checks, models_dir: "/m" }));
    if (url === "/api/setup/stories") return stories(b);
    return new Response("{}");
  }));
  render(
    <MemoryRouter future={future}>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
  return calls;
}

describe("Home", () => {
  it("puts stories first, as posters, then films", async () => {
    setup();
    const stories = await screen.findByRole("region", { name: "Stories" });
    const films = screen.getByRole("region", { name: "Films" });
    expect(stories.compareDocumentPosition(films) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(stories).getByText("The Tale")).toBeInTheDocument();
    expect(within(stories).getByText("12 beats · 4 min")).toBeInTheDocument();
    expect(within(stories).getByText("18 beats · 2.5 min")).toBeInTheDocument();
    expect(within(stories).getByText("no picture yet")).toBeInTheDocument();
    expect(within(films).getByText("Demo Film")).toBeInTheDocument();
    expect(within(films).getByText("Screenplay to animated shots. Slower and heavier; experimental.")).toBeInTheDocument();
    expect(films.querySelector("img")).toHaveAttribute("src", "/media/film/demo/a.png");
  });

  it("pencils the status: red with what needs you, else the next step", async () => {
    setup();
    const moon = (await screen.findByText("Man on the Moon")).closest("a")!;
    expect(moon).toHaveClass("need");
    expect(within(moon).getByText("Pictures needs you")).toHaveClass("note-need");
    const tale = screen.getByText("The Tale").closest("a")!;
    expect(tale).not.toHaveClass("need");
    expect(within(tale).getByText("Next: Pictures")).toHaveClass("note");
  });

  it("opens a film or a story on its run tab", async () => {
    setup();
    await userEvent.click(await screen.findByText("Demo Film"));
    expect(screen.getByTestId("where")).toHaveTextContent("/films/demo/run");
  });

  it("opens a story on its run tab", async () => {
    setup();
    await userEvent.click(await screen.findByText("The Tale"));
    expect(screen.getByTestId("where")).toHaveTextContent("/stories/tale/run");
  });

  it("shows an error banner when the request fails", async () => {
    vi.stubGlobal("EventSource", undefined);
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ error: "nope" }), { status: 401 })));
    render(<MemoryRouter future={future}><Home /></MemoryRouter>);
    expect(await screen.findByRole("alert")).toHaveTextContent("nope");
  });

  it("has New story first and primary, New film secondary, and Setup", async () => {
    setup();
    await screen.findByRole("region", { name: "Stories" });
    const story = screen.getByRole("link", { name: "New story" });
    const film = screen.getByRole("link", { name: "New film" });
    expect(story).toHaveAttribute("href", "/new/story");
    expect(story).toHaveClass("btn-primary");
    expect(film).toHaveAttribute("href", "/new/film");
    expect(film).toHaveClass("btn-secondary");
    expect(story.compareDocumentPosition(film) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole("link", { name: /^Setup/ })).toHaveAttribute("href", "/setup");
    expect(screen.getByRole("link", { name: /Agentic Cinema Studio/ })).toHaveAttribute("href", "/");
  });
});

describe("Home on first run", () => {
  it("shows the doctor summary, Get everything for stories and New story", async () => {
    setup([]);
    const panel = await screen.findByRole("region", { name: "First run" });
    expect(within(panel).getByRole("button", { name: "Get everything for stories" })).toBeInTheDocument();
    expect(within(panel).getByRole("link", { name: "New story" })).toHaveAttribute("href", "/new/story");
    const ready = await within(panel).findByRole("list", { name: "Ready" });
    expect(within(ready).getByText("ffmpeg")).toBeInTheDocument();
    expect(within(ready).getByText("✓")).toBeInTheDocument();
    const missing = within(panel).getByRole("list", { name: "Missing" });
    expect(within(missing).getByText("ComfyUI")).toBeInTheDocument();
    expect(within(missing).getByText("Open Comfy Desktop")).toBeInTheDocument();
    expect(within(missing).getByText("Press Get everything")).toBeInTheDocument();
    expect(within(panel).queryByText("Stable Audio")).toBeNull();     // skipped rows are left out
    expect(screen.queryByRole("region", { name: "Stories" })).toBeNull();
  });

  it("asks with the size and time from the server before getting everything", async () => {
    const calls = setup([], (b) =>
      b?.confirm
        ? new Response(JSON.stringify({ jobs: [{ id: "a" }, { id: "b" }, { id: "c" }], bytes: 21_300_000_000, minutes: 12 }), { status: 201 })
        : new Response(JSON.stringify({ error: "This downloads about 21.3 GB — about 12 minutes on a fast connection.",
                                        needs_confirm: true, bytes: 21_300_000_000, minutes: 12 }), { status: 409 }));
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    const dialog = await screen.findByRole("dialog", { name: "Get everything for stories" });
    expect(dialog).toHaveTextContent("21.3 GB");
    expect(dialog).toHaveTextContent("12 minutes");
    expect(dialog).not.toHaveTextContent("Hugging Face");              // Stable Audio's row is skipped, not missing
    expect(calls.filter((c) => c.url === "/api/setup/stories").map((c) => c.body)).toEqual([{}]);
    await userEvent.click(within(dialog).getByRole("button", { name: "Download" }));
    expect(await screen.findByText(/3 downloads queued/)).toBeInTheDocument();
    expect(calls.filter((c) => c.url === "/api/setup/stories").map((c) => c.body)).toEqual([{}, { confirm: true }]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes the confirm without downloading on Not now", async () => {
    const calls = setup([], () => new Response(JSON.stringify({ error: "x", bytes: 1e9, minutes: 1 }), { status: 409 }));
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    await userEvent.click(await screen.findByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.filter((c) => c.url === "/api/setup/stories")).toHaveLength(1);
  });

  const ask = (bytes: number, minutes: number) =>
    new Response(JSON.stringify({ error: "x", needs_confirm: true, bytes, minutes }), { status: 409 });

  it("mentions the Hugging Face sign-in only when Stable Audio isn't ready, and says 1 download", async () => {
    const sound = CHECKS.map((c) => (c.id === "stable-audio" ? { ...c, status: "missing" as const } : c));
    setup([], (b) => (b?.confirm ? new Response(JSON.stringify({ jobs: [{ id: "a" }], bytes: 1e9, minutes: 1 }), { status: 201 })
                                 : ask(1e9, 1)), sound);
    await screen.findByRole("list", { name: "Missing" });
    await userEvent.click(screen.getByRole("button", { name: "Get everything for stories" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent("about 1.0 GB — about 1 minute on a fast connection");
    expect(dialog).toHaveTextContent("Stable Audio also needs a free Hugging Face sign-in");
    await userEvent.click(within(dialog).getByRole("button", { name: "Download" }));
    expect(await screen.findByText(/^1 download queued — follow it on/)).toBeInTheDocument();
  });

  it("says everything is already downloaded instead of asking about 0 GB", async () => {
    setup([], () => ask(0, 0));
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    expect(await screen.findByText("Everything for stories is already downloaded.")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows the refusal with Open Setup, focused so Escape closes it", async () => {
    setup([], () => new Response(JSON.stringify({ error: "set the models folder first" }), { status: 409 }));
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    const dialog = await screen.findByRole("dialog", { name: "Get everything for stories" });
    expect(dialog).toHaveTextContent("set the models folder first");
    const open = within(dialog).getByRole("link", { name: "Open Setup" });
    expect(open).toHaveAttribute("href", "/setup");
    expect(open).toHaveFocus();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows an error when queueing the downloads fails", async () => {
    setup([], (b) => (b?.confirm ? new Response(JSON.stringify({ error: "the setup lane is busy" }), { status: 500 })
                                 : ask(2e9, 2)));
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    await userEvent.click(await screen.findByRole("button", { name: "Download" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("the setup lane is busy");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "Get everything for stories" })).toBeEnabled();
  });
});
