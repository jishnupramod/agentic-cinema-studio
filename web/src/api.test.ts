import { describe, expect, it, vi } from "vitest";
import { ApiError, api, mediaUrl } from "./api";

function respond(status: number, body: unknown, statusText = "") {
  const text = body === null ? "" : typeof body === "string" ? body : JSON.stringify(body);
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(text, { status, statusText })));
}

describe("api errors", () => {
  it("maps our error body, including can_force", async () => {
    respond(409, { error: "shot is stale", can_force: true });
    const e = (await api.post("/x", {}).catch((x) => x)) as ApiError;
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 409, message: "shot is stale", canForce: true });
  });

  it("defaults can_force to false", async () => {
    respond(404, { error: "no film named 'x'" });
    const e = (await api.get("/films/x").catch((x) => x)) as ApiError;
    expect(e).toMatchObject({ status: 404, canForce: false });
  });

  it("renders FastAPI validation errors as a readable string", async () => {
    respond(422, { detail: [{ loc: ["body", "take"], msg: "Field required", type: "missing" }, { loc: ["body", "kind"], msg: "bad value" }] });
    const e = (await api.post("/x", {}).catch((x) => x)) as ApiError;
    expect(e.status).toBe(422);
    expect(e.message).toBe("take: Field required; kind: bad value");
    expect(e.message).not.toContain("[object Object]");
  });

  it("falls back to the status text for a non-JSON body", async () => {
    respond(500, "boom", "Internal Server Error");
    const e = (await api.get("/x").catch((x) => x)) as ApiError;
    expect(e.message).toBe("Internal Server Error");
  });

  it("sends JSON with the cookie credentials and returns parsed data", async () => {
    respond(201, { id: "j1" });
    const out = await api.post("/jobs", { a: 1 });
    expect(out).toEqual({ id: "j1" });
    const [path, init] = (fetch as any).mock.calls[0];
    expect(path).toBe("/api/jobs");
    expect(init).toMatchObject({ method: "POST", credentials: "same-origin", body: '{"a":1}' });
  });
});

describe("api.log", () => {
  it("throws ApiError for a failed request instead of returning the error page", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("nope", { status: 404, statusText: "Not Found" })));
    await expect(api.log("j1")).rejects.toMatchObject({ status: 404 });
  });
});

describe("mediaUrl", () => {
  it("returns null without a path, and adds an encoded cache-buster", () => {
    expect(mediaUrl(null)).toBeNull();
    expect(mediaUrl("/media/a.png")).toBe("/media/a.png");
    expect(mediaUrl("/media/a.png", 12.5)).toBe("/media/a.png?v=12.5");
    expect(mediaUrl("/media/a.png", "a b")).toBe("/media/a.png?v=a%20b");
  });
});
