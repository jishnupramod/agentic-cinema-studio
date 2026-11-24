import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CheckResult } from "../types";
import Setup from "./Setup";

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;
const row = (o: Partial<CheckResult>): CheckResult => ({
  id: "x", group: "Tools", label: "X", status: "ok", message: "", fix: "", action: null, action_args: {},
  needed_by: [], used_for: "", note: "", ...o,
});
const CHECKS = [
  row({ id: "ffmpeg", label: "ffmpeg", status: "missing", message: "not found: ffmpeg", fix: "Install ffmpeg (brew install ffmpeg)", action: "ffmpeg" }),
  row({ id: "claude", label: "Claude CLI", message: "2.1.0", note: "login isn't checked" }),
  row({ id: "comfyui", group: "Pictures & video", label: "ComfyUI", message: "running" }),
  row({ id: "models:t", group: "Pictures & video", label: "Models · T", status: "missing", message: "missing a/b",
        action: "models", action_args: { templates: ["t"], bytes: 21_300_000_000, files: 1 } }),
  row({ id: "models:u", group: "Pictures & video", label: "Models · U", status: "missing", message: "missing c/d",
        action: "models", action_args: { templates: ["u"], bytes: 1_000_000_000, files: 2 } }),
  row({ id: "voicestudio", group: "Voice", label: "VoiceStudio", status: "warn", message: "couldn't check: x" }),
  row({ id: "stable-audio", group: "Sound", label: "Stable Audio", status: "missing", action: "stable-audio", action_args: { dir: "~/stable-audio-3" } }),
  row({ id: "voice-runtime", group: "Voice", label: "Voice runtime", status: "missing", action: "voice", action_args: { dir: "~/qwen3-voice" } }),
  row({ id: "memory", group: "Machine", label: "Memory", status: "warn", message: "16 GB — stories may be slow; films won't fit" }),
];
const HF_ROW = row({ id: "stable-audio", group: "Sound", label: "Stable Audio", status: "missing",
  message: "installed at ~/stable-audio-3, not signed in to Hugging Face", fix: "Accept the licence, then sign in below",
  action: "huggingface" as CheckResult["action"],
  action_args: { licence_url: "https://huggingface.co/stabilityai/stable-audio-3-small-sfx", tokens_url: "https://huggingface.co/settings/tokens" } });

function setup({ models_dir = "/m" as string | null, search = "", es = undefined as unknown, checks = CHECKS,
                 hf = "licence", hfGet = "no_token",
                 stories = ((b: any) => b?.confirm
                   ? new Response(JSON.stringify({ jobs: [{ id: "a" }, { id: "b" }, { id: "c" }], bytes: 2e9, minutes: 2 }), { status: 201 })
                   : new Response(JSON.stringify({ error: "x", needs_confirm: true, bytes: 2e9, minutes: 2 }), { status: 409 })) } = {}) {
  const calls: { url: string; method: string; body: any }[] = [];
  vi.stubGlobal("EventSource", es);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.startsWith("/api/doctor") || url.includes("/doctor")) return new Response(JSON.stringify({ checks, models_dir, projects_dir: "/p" }));
    if (url === "/api/settings") return new Response(JSON.stringify(JSON.parse(String(init!.body))));
    if (url === "/api/setup/stories") return stories(init?.body ? JSON.parse(String(init.body)) : null);
    if (url.startsWith("/api/setup/huggingface")) {
      if (method === "POST") return new Response(JSON.stringify({ status: hf }));
      return new Response(JSON.stringify({ status: hfGet, licence_url: "https://huggingface.co/x", tokens_url: "https://huggingface.co/t" }));
    }
    if (url.startsWith("/api/setup/")) return new Response(JSON.stringify({ id: "j1", kind: "setup.models", project: null, state: "queued", target: {}, options: {}, label: "l", argv: [], created: 1, started: null, finished: null, exit_code: null, log_tail: [], error: null }), { status: 201 });
    if (url === "/api/jobs") return new Response("[]");
    return new Response("{}");
  }));
  render(
    <MemoryRouter future={future} initialEntries={[`/setup${search}`]}>
      <Routes><Route path="/setup" element={<Setup />} /></Routes>
    </MemoryRouter>,
  );
  return calls;
}

describe("Setup", () => {
  it("groups checks with marks, fixes and notes", async () => {
    setup();
    const tools = await screen.findByRole("region", { name: "Tools" });
    expect(within(tools).getByText("not found: ffmpeg")).toBeInTheDocument();
    expect(within(tools).getByText("Install ffmpeg (brew install ffmpeg)")).toBeInTheDocument();
    expect(within(tools).getByText("login isn't checked")).toBeInTheDocument();
    for (const g of ["Pictures & video", "Voice", "Sound"]) expect(screen.getByRole("region", { name: g })).toBeInTheDocument();
    const machine = screen.getByRole("region", { name: "Machine" });
    expect(within(machine).getByText("16 GB — stories may be slow; films won't fit")).toBeInTheDocument();
  });

  it("downloads after confirming, naming the size and folder", async () => {
    const calls = setup();
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await userEvent.click(await screen.findByRole("button", { name: "Download 1 file (≈ 21.3 GB)" }));
    expect(confirm).toHaveBeenCalledWith("Download ≈ 21.3 GB into /m?");
    const post = calls.find((c) => c.url === "/api/setup/models")!;
    expect(post.body).toEqual({ templates: ["t"] });
    expect(await screen.findByText("under way — see Working on")).toBeInTheDocument();
  });

  it("marks only the row whose download is running, and clears it when that job ends", async () => {
    class FakeES {
      static last: FakeES;
      listeners: Record<string, ((e: MessageEvent) => void)[]> = {};
      readyState = 1;
      onopen: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor() { FakeES.last = this; }
      addEventListener(n: string, f: (e: MessageEvent) => void) { (this.listeners[n] ??= []).push(f); }
      close() {}
      emit(n: string, data: unknown) { this.listeners[n]?.forEach((f) => f({ data: JSON.stringify(data) } as MessageEvent)); }
    }
    setup({ es: FakeES });
    vi.stubGlobal("confirm", vi.fn(() => true));
    await userEvent.click(await screen.findByRole("button", { name: "Download 1 file (≈ 21.3 GB)" }));
    expect(await screen.findAllByText("under way — see Working on")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Download 2 files (≈ 1.0 GB)" })).toBeEnabled();
    act(() => FakeES.last.emit("job_updated", { id: "j1", kind: "setup.models", project: null, state: "done", target: {}, options: {}, label: "l", argv: [], created: 1, started: 1, finished: 2, exit_code: 0, log_tail: [], error: null }));
    await waitFor(() => expect(screen.queryByText("under way — see Working on")).not.toBeInTheDocument());
  });

  it("does nothing when the confirm is declined", async () => {
    const calls = setup();
    vi.stubGlobal("confirm", vi.fn(() => false));
    await userEvent.click(await screen.findByRole("button", { name: "Install with Homebrew" }));
    expect(calls.some((c) => c.url.startsWith("/api/setup/"))).toBe(false);
  });

  it("disables downloads until the models folder is set, and saves it", async () => {
    const calls = setup({ models_dir: null });
    const btn = await screen.findByRole("button", { name: "Download 1 file (≈ 21.3 GB)" });
    expect(btn).toBeDisabled();
    expect(screen.getAllByText("set the models folder first")).toHaveLength(2);
    const models = screen.getByRole("group", { name: "Models folder" });
    await userEvent.type(within(models).getByLabelText("Models folder"), "/new");
    await userEvent.click(within(models).getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.url === "/api/settings")!.body).toEqual({ models_dir: "/new" });
  });

  it("saves the projects folder", async () => {
    const calls = setup();
    const projects = await screen.findByRole("group", { name: "Projects folder" });
    expect(await within(projects).findByText("/p")).toBeInTheDocument();
    await userEvent.type(within(projects).getByLabelText("Projects folder"), "/stories-here");
    await userEvent.click(within(projects).getByRole("button", { name: "Save" }));
    expect(calls.find((c) => c.url === "/api/settings")!.body).toEqual({ projects_dir: "/stories-here" });
  });

  it("re-checks with fresh", async () => {
    const calls = setup();
    await userEvent.click(await screen.findByRole("button", { name: "Re-check all" }));
    expect(calls.some((c) => c.url === "/api/doctor?fresh=1")).toBe(true);
  });

  it("checks one project and passes it to actions", async () => {
    const calls = setup({ search: "?story=tale" });
    expect(await screen.findByRole("heading", { name: /tale/ })).toBeInTheDocument();
    expect(calls.some((c) => c.url === "/api/stories/tale/doctor")).toBe(true);
    vi.stubGlobal("confirm", vi.fn(() => true));
    await userEvent.click(screen.getByRole("button", { name: "Install Stable Audio" }));
    expect(calls.find((c) => c.url === "/api/setup/stable-audio")!.body).toEqual({ project: { kind: "story", name: "tale" } });
  });

  it("installs the voice runtime after confirming the folder", async () => {
    const calls = setup();
    const confirm = vi.fn(() => true);
    vi.stubGlobal("confirm", confirm);
    await userEvent.click(await screen.findByRole("button", { name: "Install the voice runtime" }));
    expect(confirm).toHaveBeenCalledWith("Install the voice runtime into ~/qwen3-voice? (uv venv + mlx-audio, then ≈ 10 GB of models)");
    expect(calls.find((c) => c.url === "/api/setup/voice")).toBeTruthy();
  });

  it("opens the Hugging Face sign-in on the Stable Audio row", async () => {
    setup({ checks: [HF_ROW] });
    const sound = await screen.findByRole("region", { name: "Sound" });
    expect(within(sound).queryByLabelText("Hugging Face token")).toBeNull();
    await userEvent.click(within(sound).getByRole("button", { name: "Sign in to Hugging Face" }));
    const signIn = within(sound).getByRole("group", { name: "Hugging Face sign-in" });
    expect(within(signIn).getByRole("link", { name: "Accept the licence" }))
      .toHaveAttribute("href", "https://huggingface.co/stabilityai/stable-audio-3-small-sfx");
    expect(within(signIn).getByLabelText("Hugging Face token")).toHaveAttribute("type", "password");
    expect(within(signIn).getByLabelText("Hugging Face token")).toHaveAttribute("autocomplete", "new-password");
    expect(within(signIn).getByRole("button", { name: "Save and check" })).toBeInTheDocument();
    expect(await within(signIn).findByText(/Not signed in yet/)).toBeInTheDocument();
  });

  it("sends the token once, clears the box and shows the licence status", async () => {
    const calls = setup({ checks: [HF_ROW], hf: "licence" });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in to Hugging Face" }));
    const box = screen.getByLabelText("Hugging Face token");
    await userEvent.type(box, "hf_secret");
    await userEvent.click(screen.getByRole("button", { name: "Save and check" }));
    expect(await screen.findByText(/Accept the licence first/)).toBeInTheDocument();
    expect(box).toHaveValue("");
    const posts = calls.filter((c) => c.url.startsWith("/api/setup/huggingface") && c.method === "POST");
    expect(posts.map((c) => c.body)).toEqual([{ token: "hf_secret" }]);
    expect(calls.every((c) => !c.url.includes("hf_secret"))).toBe(true);
    // a licence answer means the server dropped its doctor cache: the page asks again, fresh
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/doctor?fresh=1")).toHaveLength(1));
  });

  it("re-checks the licence without a new token", async () => {
    const calls = setup({ checks: [HF_ROW], hfGet: "licence" });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in to Hugging Face" }));
    await userEvent.click(await screen.findByRole("button", { name: "Check again" }));
    expect(calls.some((c) => c.url === "/api/setup/huggingface?check=1")).toBe(true);
  });

  it("says when the token was refused or all is well", async () => {
    setup({ checks: [HF_ROW], hf: "bad_token" });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in to Hugging Face" }));
    await userEvent.type(screen.getByLabelText("Hugging Face token"), "nope");
    await userEvent.click(screen.getByRole("button", { name: "Save and check" }));
    expect(await screen.findByText(/didn't accept that token/)).toBeInTheDocument();
  });

  it("offers Get everything for stories at the top, for this Mac", async () => {
    const calls = setup();
    const top = await screen.findByRole("region", { name: "Get everything for stories" });
    await userEvent.click(within(top).getByRole("button", { name: "Get everything for stories" }));
    const dialog = await screen.findByRole("dialog", { name: "Get everything for stories" });
    expect(dialog).toHaveTextContent("about 2.0 GB — about 2 minutes on a fast connection");
    await userEvent.click(within(dialog).getByRole("button", { name: "Download" }));
    expect(await within(top).findByText("3 downloads queued — follow them in Working on.")).toBeInTheDocument();
    expect(calls.filter((c) => c.url === "/api/setup/stories").map((c) => c.body)).toEqual([{}, { confirm: true }]);
  });

  it("shows a refusal without sending you to Setup again", async () => {
    setup({ stories: () => new Response(JSON.stringify({ error: "set the models folder first" }), { status: 409 }) });
    await userEvent.click(await screen.findByRole("button", { name: "Get everything for stories" }));
    const dialog = await screen.findByRole("dialog", { name: "Get everything for stories" });
    expect(dialog).toHaveTextContent("set the models folder first");
    expect(within(dialog).queryByRole("link", { name: "Open Setup" })).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Not now" })).toHaveFocus();
  });

  it("leaves Get everything to the machine page, not one project's", async () => {
    setup({ search: "?story=tale" });
    await screen.findByRole("region", { name: "Tools" });
    expect(screen.queryByRole("region", { name: "Get everything for stories" })).toBeNull();
  });

  it("uses Comfy Desktop's models folder in one click", async () => {
    const dir = "/Users/a/Documents/ComfyUI/models";
    const calls = setup({ models_dir: null, checks: [row({ id: "models-folder", group: "Settings", label: "Models folder",
      status: "warn", message: "not set", fix: `Use ${dir} on Setup, or run: acs setup models-folder ${dir}.`,
      action: "models-folder" as CheckResult["action"], action_args: { dir } })] });
    const settings = await screen.findByRole("region", { name: "Settings" });
    await userEvent.click(within(settings).getByRole("button", { name: `Use ${dir}` }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/settings").map((c) => c.body)).toEqual([{ models_dir: dir }]));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/doctor?fresh=1")).toBe(true));
  });

  it("takes the licence link from the server when the row has none", async () => {
    setup({ checks: [{ ...HF_ROW, action_args: {} }] });
    await userEvent.click(await screen.findByRole("button", { name: "Sign in to Hugging Face" }));
    expect(await screen.findByRole("link", { name: "Accept the licence" })).toHaveAttribute("href", "https://huggingface.co/x");
    expect(screen.getByRole("link", { name: "your Hugging Face tokens" })).toHaveAttribute("href", "https://huggingface.co/t");
  });
});
