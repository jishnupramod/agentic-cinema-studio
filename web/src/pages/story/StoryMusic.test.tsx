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
const field = (path: string, label: string, kind: string, value: unknown) => ({ path, label, kind, value, options: null, nullable: false, min: null, max: null, help: null });

const row = (prompt: string) => ({ id: "theme 1", kind: "music", where: "b01 – b02", prompt, state: "stale", picked: null, note: null, running: false });
const cue = (prompt: string) => ({ row: row(prompt), takes: [], edit: [field("prompt", "Prompt", "textarea", prompt)] });

let calls: { path: string; method: string; body: any }[];
function mockFetch() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "story", name: "t", title: "T", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/jobs") return ok([]);
    if (path === "/api/stories/t/music") return ok({ cues: [row("slow piano")], notes: [], problems: [] });
    if (path === "/api/stories/t/music/theme%201") {
      return method === "PATCH"
        ? ok({ detail: cue("fast piano"), changed: ["prompt"], effects: ["music takes are now stale"], notes: [] })
        : ok(cue("slow piano"));
    }
    return new Response("{}", { status: 404 });
  }));
}

beforeEach(() => vi.stubGlobal("EventSource", FakeES));

describe("StoryMusic", () => {
  it("edit opens, saves and shows effects", async () => {
    mockFetch();
    render(<MemoryRouter initialEntries={["/stories/t/music/theme%201"]} future={future}><App /></MemoryRouter>);
    expect((await screen.findAllByText("stale")).length).toBeGreaterThan(0);
    await userEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const box = screen.getByLabelText("Prompt");
    await userEvent.clear(box);
    await userEvent.type(box, "fast piano");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const patch = calls.find((c) => c.method === "PATCH")!;
    expect(patch.path).toBe("/api/stories/t/music/theme%201");
    expect(patch.body).toEqual({ set: { prompt: "fast piano" }, expect: { prompt: "slow piano" } });
    expect(await screen.findByText("music takes are now stale")).toBeInTheDocument();
  });
});
