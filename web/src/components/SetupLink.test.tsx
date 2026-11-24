import { render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { SetupLink } from "./SetupLink";

const future = { v7_startTransition: true, v7_relativeSplatPath: true } as const;

function show(respond: () => Response | Promise<Response>) {
  vi.stubGlobal("EventSource", undefined);
  const fetchMock = vi.fn(async () => respond());
  vi.stubGlobal("fetch", fetchMock);
  render(<MemoryRouter future={future}><SetupLink /></MemoryRouter>);
  return fetchMock;
}

describe("SetupLink", () => {
  it("links to /setup", async () => {
    const f = show(() => new Response(JSON.stringify({ checks: [] })));
    expect(screen.getByRole("link", { name: /Setup/ })).toHaveAttribute("href", "/setup");
    await waitFor(() => expect(f).toHaveBeenCalled());
  });

  it("shows a dot when something is missing", async () => {
    show(() => new Response(JSON.stringify({ checks: [{ status: "ok" }, { status: "missing" }] })));
    expect(await screen.findByLabelText("something is missing")).toBeInTheDocument();
  });

  it("shows no dot when nothing is missing", async () => {
    const f = show(() => new Response(JSON.stringify({ checks: [{ status: "ok" }, { status: "warn" }] })));
    await waitFor(() => expect(f).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(screen.queryByLabelText("something is missing")).toBeNull();
    expect(await screen.findByRole("link", { name: "Setup ✓" })).toBeInTheDocument();
  });

  it("stays quiet on an odd or failed response", async () => {
    const f = show(() => new Response(JSON.stringify([{ kind: "film" }])));
    await waitFor(() => expect(f).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(screen.queryByLabelText("something is missing")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("link", { name: "Setup" })).toBeInTheDocument();
  });

  it("stays quiet when the request fails", async () => {
    const f = show(() => new Response("boom", { status: 500 }));
    await waitFor(() => expect(f).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 10));
    expect(screen.queryByLabelText("something is missing")).toBeNull();
  });
});
