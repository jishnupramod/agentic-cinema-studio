import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import App from "../App";
import { StoryInputsPanel } from "./StoryInputsPanel";
import type { StagesView, StoryInputsView } from "../types";

class FakeES {
  readyState = 1;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}
const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

const stages: StagesView = {
  stages: [{ id: "write", label: "Write", state: "ready", skipped: false, detail: "no script.md yet", job: "story.write", job_options: {},
    options: [], approve_job: null, running: false, last_job: null }],
  next: { stage: "write", label: "Write", why: "x", needs_you: false, job: null, job_options: {}, approve_job: null },
  chain: null,
};
const inputs = (o: Partial<StoryInputsView> = {}, v: Partial<StoryInputsView["values"]> = {}): StoryInputsView => ({
  editable: true, reason: null, version: "v1", locked_fields: [], lock_reason: null,
  values: { title: "Tale", source: "topic", topic: "the moon landing", script: null, aspect: "16:9", minutes: 5,
    style: "", music: true, sound: true, ...v },
  ...o,
});

let calls: { path: string; method: string; body: any }[];
let inputsBody: StoryInputsView;
let putResponse: () => Response;
beforeEach(() => {
  vi.stubGlobal("EventSource", FakeES);
  inputsBody = inputs();
  putResponse = () => new Response(JSON.stringify({ detail: inputsBody, changed: ["title"], notes: [] }));
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = (v: unknown) => new Response(JSON.stringify(v));
    if (path === "/api/projects") return ok([{ kind: "story", name: "tale", title: "Tale", thumb: null, status_line: "", modified: 1 }]);
    if (path === "/api/stories/tale/stages") return ok(stages);
    if (path.startsWith("/api/stories/tale/doctor")) return ok({ checks: [] });
    if (path === "/api/stories/tale/inputs" && method === "PUT") return putResponse();
    if (path === "/api/stories/tale/inputs") return ok(inputsBody);
    if (path === "/api/jobs") return ok([]);
    return new Response("{}", { status: 404 });
  }));
});
const open = (path = "/stories/tale/run/inputs") =>
  render(<MemoryRouter initialEntries={[path]} future={future}><App /></MemoryRouter>);
const puts = () => calls.filter((c) => c.method === "PUT");

describe("StoryInputsPanel", () => {
  it("shows an Inputs entry on a story's Run tab that opens the form", async () => {
    open("/stories/tale/run");
    const entry = await screen.findByRole("link", { name: /Inputs/ });
    await waitFor(() => expect(entry).toHaveTextContent("editable"));
    await userEvent.click(entry);
    expect(await screen.findByLabelText("Title")).toHaveValue("Tale");
    expect(screen.getByLabelText("Topic")).toHaveValue("the moon landing");
    expect(screen.queryByLabelText("Written script")).toBeNull();
  });

  it("disables the locked fields after the storyboard exists", async () => {
    inputsBody = { ...inputs({}, { source: "script", script: "# T\n\nWords.\n", topic: null }),
      locked_fields: ["aspect", "source", "topic"], lock_reason: "the storyboard exists" };
    open();
    expect(await screen.findByText(/Locked: the storyboard exists/)).toBeInTheDocument();
    expect(screen.getByLabelText("16:9")).toBeDisabled();
    expect(screen.getByLabelText("From a topic")).toBeDisabled();
    expect(screen.getByLabelText("Script text")).not.toBeDisabled();
    expect(screen.getByLabelText("Title")).not.toBeDisabled();
  });

  it("saves the edited values with the version", async () => {
    open();
    const title = await screen.findByLabelText("Title");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.clear(title);
    await userEvent.type(title, "Moon");
    await userEvent.click(screen.getByLabelText("9:16"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].path).toBe("/api/stories/tale/inputs");
    expect(puts()[0].body).toEqual({
      version: "v1",
      values: { title: "Moon", source: "topic", topic: "the moon landing", script: null, aspect: "9:16", minutes: 5,
        style: "", music: true, sound: true },
    });
    expect(await screen.findByText("saved")).toBeInTheDocument();
  });

  it("switches to a script, shows the format help, lists script problems and saves anyway", async () => {
    putResponse = () => new Response(JSON.stringify({
      error: "the script has 1 problem", fields: { script: "the script has 1 problem — see the list below" },
      script_problems: [{ line: 3, message: "a bullet is read aloud" }], more: 0,
    }), { status: 422 });
    open();
    await userEvent.click(await screen.findByLabelText("From a script"));
    expect(screen.getByText("Script format")).toBeInTheDocument();
    expect(screen.queryByLabelText("Topic")).toBeNull();
    await userEvent.type(screen.getByLabelText("Script text"), "# T{enter}{enter}- x");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const list = await screen.findByRole("region", { name: "Script problems" });
    expect(list).toHaveTextContent("line 3: a bullet is read aloud");
    expect(screen.getByText(/see the list below/)).toBeInTheDocument();
    putResponse = () => new Response(JSON.stringify({ detail: inputsBody, changed: ["topic", "script"],
      notes: ["the topic was set aside as brief.prev.md"] }));
    await userEvent.click(screen.getByRole("button", { name: "Save anyway" }));
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(puts()[1].body).toMatchObject({ force: true, values: { source: "script", script: "# T\n\n- x" } });
    expect(await screen.findByText("the topic was set aside as brief.prev.md")).toBeInTheDocument();
  });

  it("shows a topic story's written script", async () => {
    inputsBody = inputs({}, { script: "# Moon\n\nWe went.\n" });
    open();
    expect(await screen.findByLabelText("Written script")).toHaveValue("# Moon\n\nWe went.\n");
    expect(screen.getByText(/sets the written script aside/)).toBeInTheDocument();
  });

  it("is read-only with the reason once locked", async () => {
    inputsBody = inputs({ editable: false, reason: "the storyboard exists, so the inputs are locked" });
    open("/stories/tale/run");
    const entry = await screen.findByRole("link", { name: /Inputs/ });
    await waitFor(() => expect(entry).toHaveTextContent("locked"));
    await userEvent.click(entry);
    expect(await screen.findByText(/inputs are locked/)).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toBeDisabled();
  });

  it("offers a reload when the files changed on disk", async () => {
    putResponse = () => new Response(JSON.stringify({ error: "changed on disk since you opened it",
      conflict: inputsBody.values }), { status: 409 });
    open();
    await userEvent.type(await screen.findByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/changed on disk since you opened them/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Reload them" }));
    expect(screen.getByLabelText("Title")).toHaveValue("Tale");
  });

  it("shows other refusals in the banner", async () => {
    putResponse = () => new Response(JSON.stringify({ error: "a job is running on this story", can_force: false }),
      { status: 409 });
    open();
    await userEvent.type(await screen.findByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/a job is running on this story/)).toBeInTheDocument();
  });

  it("takes in newer data from disk when nothing is edited", async () => {
    const onSaved = vi.fn();
    const busy = inputs({ editable: false, reason: "a job is running on this story" });
    const { rerender } = render(<StoryInputsPanel name="tale" view={busy} onSaved={onSaved} />);
    expect(screen.queryByLabelText("Written script")).toBeNull();
    const after = inputs({ version: "v2" }, { script: "# Moon\n\nWe went.\n" });
    rerender(<StoryInputsPanel name="tale" view={after} onSaved={onSaved} />);
    expect(await screen.findByLabelText("Written script")).toHaveValue("# Moon\n\nWe went.\n");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Title"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toMatchObject({ version: "v2", values: { title: "Tale!", script: "# Moon\n\nWe went.\n" } });
  });

  it("keeps edits and the loaded version when newer data arrives, then reloads it on a conflict", async () => {
    putResponse = () => new Response(JSON.stringify({ error: "changed on disk since you opened it",
      conflict: {} }), { status: 409 });
    const onSaved = vi.fn();
    const { rerender } = render(<StoryInputsPanel name="tale" view={inputs()} onSaved={onSaved} />);
    await userEvent.type(screen.getByLabelText("Title"), "!");
    const newer = inputs({ version: "v2" }, { title: "Renamed elsewhere" });
    rerender(<StoryInputsPanel name="tale" view={newer} onSaved={onSaved} />);
    expect(screen.getByLabelText("Title")).toHaveValue("Tale!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body.version).toBe("v1");
    await userEvent.click(await screen.findByRole("button", { name: "Reload them" }));
    expect(screen.getByLabelText("Title")).toHaveValue("Renamed elsewhere");
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(onSaved).toHaveBeenCalled();
  });
});
