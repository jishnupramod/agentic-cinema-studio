import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { useDoctor } from "./useDoctor";

const check = (id: string) => ({ id, group: "Tools", label: id, status: "ok", message: "", fix: "", action: null, action_args: {}, needed_by: [], used_for: "", note: "" });

describe("useDoctor", () => {
  it("drops the last project's checks while the next project's load", async () => {
    vi.stubGlobal("EventSource", undefined);
    let release!: (r: Response) => void;
    vi.stubGlobal("fetch", vi.fn((path: string) =>
      path.includes("/a/") ? Promise.resolve(new Response(JSON.stringify({ checks: [check("a")] })))
        : new Promise<Response>((res) => { release = res; })));
    const { result, rerender } = renderHook(({ name }) => useDoctor("film", name), { initialProps: { name: "a" } });
    await waitFor(() => expect(result.current.checks?.[0].id).toBe("a"));
    rerender({ name: "b" });
    await waitFor(() => expect(result.current.checks).toBeNull());
    release(new Response(JSON.stringify({ checks: [check("b")] })));
    await waitFor(() => expect(result.current.checks?.[0].id).toBe("b"));
  });
});
