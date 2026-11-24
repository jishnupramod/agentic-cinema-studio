import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EditField } from "../types";
import { EditPanel } from "./EditPanel";

const f = (over: Partial<EditField> & { path: string; kind: EditField["kind"] }): EditField => ({
  label: over.path, value: "", options: null, nullable: false, min: null, max: null, help: null, ...over,
});

const fields: EditField[] = [
  f({ path: "action", label: "Action", kind: "textarea", value: "walks in" }),
  f({ path: "camera", label: "Camera", kind: "text", value: "wide" }),
  f({ path: "duration", label: "Duration", kind: "number", value: 4, min: 1, max: 10 }),
  f({ path: "location", label: "Location", kind: "select", value: "kitchen", options: ["kitchen", "yard"], nullable: true }),
  f({ path: "characters", label: "Characters", kind: "multiselect", value: ["ann"], options: ["ann", "bo"] }),
  f({ path: "pronounce", label: "Pronunciations", kind: "map", value: { Ann: "an" } }),
];

function reply(status: number, body: unknown) {
  return { ok: status < 300, status, statusText: "x", text: async () => JSON.stringify(body) };
}
let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const sent = (i = 0) => JSON.parse(fetchMock.mock.calls[i][1].body);
function panel(p: Partial<React.ComponentProps<typeof EditPanel>> = {}) {
  const props = { fields, path: "/films/x/shots/s1", onSaved: vi.fn(), onCancel: vi.fn(), onDirtyChange: vi.fn(), ...p };
  const r = render(<EditPanel {...props} />);
  return { ...props, ...r };
}
const ok = { detail: { id: "s1" }, changed: ["camera"], effects: [], notes: [] };

describe("EditPanel", () => {
  it("sends only changed fields with expect", async () => {
    fetchMock.mockResolvedValue(reply(200, ok));
    const { onSaved } = panel();
    await userEvent.clear(screen.getByLabelText("Camera"));
    await userEvent.type(screen.getByLabelText("Camera"), "close");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/films/x/shots/s1");
    expect(fetchMock.mock.calls[0][1].method).toBe("PATCH");
    expect(sent()).toEqual({ set: { camera: "close" }, expect: { camera: "wide" } });
    expect(onSaved).toHaveBeenCalledWith(ok);
  });

  it("number and nullable values are typed", async () => {
    fetchMock.mockResolvedValue(reply(200, ok));
    panel();
    await userEvent.clear(screen.getByLabelText("Duration"));
    await userEvent.type(screen.getByLabelText("Duration"), "6.5");
    await userEvent.selectOptions(screen.getByLabelText("Location"), "—");
    await userEvent.click(screen.getByLabelText("bo"));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(sent()).toEqual({
      set: { duration: 6.5, location: null, characters: ["ann", "bo"] },
      expect: { duration: 4, location: "kitchen", characters: ["ann"] },
    });
  });

  it("map rows add and remove", async () => {
    fetchMock.mockResolvedValue(reply(200, ok));
    panel();
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    await userEvent.type(screen.getByLabelText("Pronunciations key 2"), "Bo");
    await userEvent.type(screen.getByLabelText("Pronunciations value 2"), "boh");
    await userEvent.click(screen.getByRole("button", { name: "Remove Pronunciations 1" }));
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(sent().set).toEqual({ pronounce: { Bo: "boh" } });
    expect(sent().expect).toEqual({ pronounce: { Ann: "an" } });
  });

  async function conflict() {
    fetchMock.mockResolvedValueOnce(reply(409, { error: "changed on disk since you opened it", conflict: { camera: "tracking" } }));
    const p = panel();
    await userEvent.clear(screen.getByLabelText("Camera"));
    await userEvent.type(screen.getByLabelText("Camera"), "close");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    return p;
  }

  it("keep mine resends with disk values", async () => {
    const { onSaved } = await conflict();
    expect(screen.getByText("tracking")).toBeInTheDocument();
    fetchMock.mockResolvedValueOnce(reply(200, ok));
    await userEvent.click(screen.getByRole("button", { name: "Keep mine" }));
    expect(sent(1)).toEqual({ set: { camera: "close" }, expect: { camera: "tracking" } });
    expect(onSaved).toHaveBeenCalled();
  });

  it("use disk resets the field", async () => {
    await conflict();
    await userEvent.click(screen.getByRole("button", { name: "Use disk" }));
    expect(screen.getByLabelText("Camera")).toHaveValue("tracking");
    expect(screen.queryByRole("button", { name: "Keep mine" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("field errors show under fields", async () => {
    fetchMock.mockResolvedValue(reply(422, { error: "bad", fields: { duration: "must be at most 10" } }));
    panel();
    await userEvent.type(screen.getByLabelText("Duration"), "0");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("must be at most 10")).toBeInTheDocument();
  });

  it("field errors that match no field still show", async () => {
    fetchMock.mockResolvedValue(
      reply(422, { error: "bad", fields: { "": "the shot is invalid", expect: "must cover the set paths", "characters.0": "unknown character zed" } }),
    );
    panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("the shot is invalid");
    expect(alert).toHaveTextContent("expect: must cover the set paths");
    // a message for an item of a list field shows under that field
    expect(screen.getByText("characters.0: unknown character zed")).toBeInTheDocument();
    await userEvent.click(screen.getByLabelText("bo"));
    expect(screen.queryByText("characters.0: unknown character zed")).not.toBeInTheDocument();
  });

  it("other errors use the banner", async () => {
    fetchMock.mockResolvedValue(reply(409, { error: "fix shots.yaml first" }));
    panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("fix shots.yaml first");
  });

  it("ctrl+enter saves and escape cancels", async () => {
    fetchMock.mockResolvedValue(reply(200, ok));
    const { onSaved, onCancel } = panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(onSaved).toHaveBeenCalled();
    await userEvent.keyboard("{Escape}");
    expect(onCancel).toHaveBeenCalled();
  });

  it("reports dirtiness", async () => {
    const { onDirtyChange } = panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    expect(onDirtyChange).toHaveBeenLastCalledWith(true);
    await userEvent.type(screen.getByLabelText("Camera"), "{Backspace}");
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });

  it("props refresh does not clobber edits", async () => {
    const { rerender, onSaved, onCancel } = panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    rerender(<EditPanel fields={[{ ...fields[1], value: "from disk" }]} path="/films/x/shots/s1" onSaved={onSaved} onCancel={onCancel} />);
    expect(screen.getByLabelText("Camera")).toHaveValue("wide!");
  });
});

describe("EditPanel lifecycle", () => {
  it("clears dirty on unmount", async () => {
    const { onDirtyChange, unmount } = panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    unmount();
    expect(onDirtyChange).toHaveBeenLastCalledWith(false);
  });

  it("rebases on the saved detail's edit fields", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, { ...ok, detail: { edit: [{ ...fields[1], value: "Close" }] } }));
    panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByLabelText("Camera")).toHaveValue("Close");
    fetchMock.mockResolvedValueOnce(reply(200, ok));
    await userEvent.type(screen.getByLabelText("Camera"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(sent(1).expect).toEqual({ camera: "Close" });
  });

  it("clears a field error when that field is edited", async () => {
    fetchMock.mockResolvedValue(reply(422, { error: "bad", fields: { duration: "too big" } }));
    panel();
    await userEvent.type(screen.getByLabelText("Duration"), "0");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText("too big");
    await userEvent.type(screen.getByLabelText("Duration"), "1");
    expect(screen.queryByText("too big")).not.toBeInTheDocument();
  });

  it("keep mine with nothing left to save closes the bar", async () => {
    fetchMock.mockResolvedValueOnce(reply(409, { error: "x", conflict: { camera: "tracking" } }));
    panel();
    await userEvent.type(screen.getByLabelText("Camera"), "!");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await userEvent.type(screen.getByLabelText("Camera"), "{Backspace}");
    await userEvent.click(screen.getByRole("button", { name: "Keep mine" }));
    expect(screen.queryByRole("button", { name: "Keep mine" })).not.toBeInTheDocument();
  });
});
