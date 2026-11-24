import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { slugify } from "../format";
import NewProject from "./NewProject";

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;
function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}
function setup(kind: "film" | "story", respond: (body: any) => Response) {
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => respond(JSON.parse(String(init?.body ?? "{}"))));
  vi.stubGlobal("fetch", fetchMock);
  render(
    <MemoryRouter future={future} initialEntries={[`/new/${kind}`]}>
      <Routes>
        <Route path="/new/:kind" element={<NewProject />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  );
  return fetchMock;
}
const created = (b: any) => new Response(JSON.stringify({ kind: b.kind, name: b.name }), { status: 201 });

describe("slugify", () => {
  it("makes folder names", () => {
    expect(slugify("The Last Lighthouse!")).toBe("the-last-lighthouse");
    expect(slugify("  Élan -- vital  ")).toBe("lan-vital");
    expect(slugify("🌊🌊")).toBe("untitled");
    expect(slugify("x".repeat(80))).toHaveLength(64);
  });
});

describe("NewProject", () => {
  it("creates a film and opens its run tab", async () => {
    const f = setup("film", created);
    await userEvent.type(screen.getByLabelText("Title"), "The Lighthouse");
    expect(screen.getByLabelText("Folder name")).toHaveValue("the-lighthouse");
    await userEvent.type(screen.getByLabelText("Screenplay"), "INT. ROOM");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByTestId("where")).toHaveTextContent("/films/the-lighthouse/run");
    expect(JSON.parse(String(f.mock.calls[0][1]!.body))).toEqual(
      { kind: "film", title: "The Lighthouse", name: "the-lighthouse", script: "INT. ROOM" });
  });

  it("stops following the title once the folder name is edited", async () => {
    setup("film", created);
    await userEvent.type(screen.getByLabelText("Title"), "A");
    await userEvent.clear(screen.getByLabelText("Folder name"));
    await userEvent.type(screen.getByLabelText("Folder name"), "mine");
    await userEvent.type(screen.getByLabelText("Title"), "B");
    expect(screen.getByLabelText("Folder name")).toHaveValue("mine");
  });

  it("sends a story topic with its settings", async () => {
    const f = setup("story", created);
    await userEvent.type(screen.getByLabelText("Title"), "Transistor");
    await userEvent.type(screen.getByLabelText("Topic"), "the transistor");
    await userEvent.click(screen.getByLabelText("9:16"));
    await userEvent.clear(screen.getByLabelText("Minutes"));
    await userEvent.type(screen.getByLabelText("Minutes"), "2.5");
    await userEvent.click(screen.getByLabelText("Music"));
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByTestId("where")).toHaveTextContent("/stories/transistor/run");
    expect(JSON.parse(String(f.mock.calls[0][1]!.body))).toEqual({
      kind: "story", title: "Transistor", name: "transistor", topic: "the transistor", aspect: "9:16", minutes: 2.5,
      style: "", music: false, sound: true });
  });

  it("sends only the script when Script is chosen", async () => {
    const f = setup("story", created);
    await userEvent.type(screen.getByLabelText("Title"), "S");
    await userEvent.type(screen.getByLabelText("Topic"), "dropped");
    await userEvent.click(screen.getByLabelText("From a script"));
    await userEvent.type(screen.getByLabelText("Script text"), "Once.");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    await screen.findByTestId("where");
    const body = JSON.parse(String(f.mock.calls[0][1]!.body));
    expect(body.script).toBe("Once.");
    expect("topic" in body).toBe(false);
  });

  it("loads a file into the screenplay", async () => {
    setup("film", created);
    const file = new File(["FADE IN:"], "s.fountain", { type: "text/plain" });
    await userEvent.upload(screen.getByLabelText("Load file…"), file);
    expect(await screen.findByDisplayValue("FADE IN:")).toBeInTheDocument();
  });

  it("styles the file picker as a secondary button over a hidden, focusable input", () => {
    setup("story", created);
    const input = screen.getByLabelText("Load file…");
    expect(input).toHaveClass("visually-hidden");
    expect(input.closest("label")).toHaveClass("btn", "btn-secondary");
    input.focus();
    expect(document.activeElement).toBe(input);
  });

  it("shows field errors and a conflict", async () => {
    setup("film", (b) =>
      b.name === "taken"
        ? new Response(JSON.stringify({ error: "films/taken already exists" }), { status: 409 })
        : new Response(JSON.stringify({ error: "bad", fields: { title: "can't be blank", zzz: "unknown field" } }), { status: 422 }),
    );
    await userEvent.type(screen.getByLabelText("Title"), " ");
    await userEvent.type(screen.getByLabelText("Screenplay"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("can't be blank")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("zzz: unknown field");
    await userEvent.clear(screen.getByLabelText("Folder name"));
    await userEvent.type(screen.getByLabelText("Folder name"), "taken");
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByText("films/taken already exists")).toBeInTheDocument();
  });

  it("asks before leaving with typed text", async () => {
    setup("film", created);
    const confirm = vi.fn(() => false);
    vi.stubGlobal("confirm", confirm);
    await userEvent.type(screen.getByLabelText("Title"), "A");
    await userEvent.click(screen.getByRole("link", { name: "Back to projects" }));
    expect(confirm).toHaveBeenCalled();
    expect(screen.queryByTestId("where")).toBeNull();
  });
});

describe("NewProject script check", () => {
  const PROBLEMS = {
    error: "the script has 3 problems that would break the storyboard",
    fields: { script: "the script has 3 problems that would break the storyboard — see the list below" },
    script_problems: [
      { line: 3, message: "'**Frames**' looks like a label; it would be read aloud — remove it" },
      { line: 5, message: "a bullet or numbered list item is read aloud" },
    ],
    more: 1,
  };

  async function fillScript() {
    await userEvent.type(screen.getByLabelText("Title"), "Cold War");
    await userEvent.click(screen.getByLabelText("From a script"));
    await userEvent.type(screen.getByLabelText("Script text"), "# Cold War");
  }

  it("shows the script format help with the target length", async () => {
    setup("story", created);
    expect(screen.queryByText("Script format")).toBeNull();          // topic mode: no help
    await userEvent.click(screen.getByLabelText("From a script"));
    expect(screen.getByText("Script format")).toBeInTheDocument();
    expect(screen.getByText(/about 750 words for 5 minutes/)).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Minutes"));
    await userEvent.type(screen.getByLabelText("Minutes"), "3");
    expect(screen.getByText(/about 450 words for 3 minutes/)).toBeInTheDocument();
  });

  it("lists the problems and creates anyway on request", async () => {
    const f = setup("story", (b) => (b.force ? created(b) : new Response(JSON.stringify(PROBLEMS), { status: 422 })));
    await fillScript();
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    const list = await screen.findByRole("region", { name: "Script problems" });
    expect(list).toHaveTextContent("line 3: '**Frames**' looks like a label");
    expect(list).toHaveTextContent("line 5: a bullet or numbered list item is read aloud");
    expect(list).toHaveTextContent("…and 1 more");
    expect(screen.getByText(/3 problems that would break the storyboard — see the list below/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create anyway" }));
    expect(await screen.findByTestId("where")).toHaveTextContent("/stories/cold-war/run");
    expect(JSON.parse(String(f.mock.calls[1][1]!.body)).force).toBe(true);
    expect("force" in JSON.parse(String(f.mock.calls[0][1]!.body))).toBe(false);
  });

  it("drops the list once the script is edited", async () => {
    setup("story", () => new Response(JSON.stringify(PROBLEMS), { status: 422 }));
    await fillScript();
    await userEvent.click(screen.getByRole("button", { name: "Create" }));
    await screen.findByRole("region", { name: "Script problems" });
    await userEvent.type(screen.getByLabelText("Script text"), "!");
    expect(screen.queryByRole("region", { name: "Script problems" })).toBeNull();
  });
});

describe("NewProject look", () => {
  it("has the studio bar, segmented choices and a primary Create", () => {
    setup("story", created);
    expect(screen.getByRole("link", { name: /Agentic Cinema Studio/ })).toHaveAttribute("href", "/");
    const source = screen.getByRole("radiogroup", { name: "Start from" });
    expect(source).toHaveClass("segmented");
    expect(screen.getByRole("radiogroup", { name: "Shape" })).toHaveClass("segmented");
    expect(screen.getByLabelText("From a topic")).toBeChecked();
    expect(screen.getByRole("button", { name: "Create" })).toHaveClass("btn", "btn-primary");
  });

  it("shows the script help when starting from a script", async () => {
    setup("story", created);
    expect(screen.queryByText("Script format")).toBeNull();
    await userEvent.click(screen.getByLabelText("From a script"));
    expect(screen.getByText("Script format")).toBeInTheDocument();
  });
});
