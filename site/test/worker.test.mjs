import { test } from "node:test";
import assert from "node:assert/strict";

import worker, { parseRange } from "../src/index.js";

const SIZE = 1000;
const BODY = Uint8Array.from({ length: SIZE }, (_, i) => i % 256);

/** A stand-in for the static assets: the whole file, in chunks, as Cloudflare answered in the live test. */
function assets({ status = 200, headers = {}, length = true } = {}) {
  return {
    fetch: async (request) => {
      if (new URL(request.url).pathname === "/media/sizes.json") {
        return new Response(JSON.stringify({ "story.mp4": SIZE }), { headers: { "content-type": "application/json" } });
      }
      const chunks = [BODY.subarray(0, 333), BODY.subarray(333, 777), BODY.subarray(777)];
      const body = new ReadableStream({
        start(c) { chunks.forEach((x) => c.enqueue(x)); c.close(); },
      });
      return new Response(body, {
        status,
        headers: { ...(length ? { "content-length": String(SIZE) } : {}), "content-type": "video/mp4", ...headers },
      });
    },
  };
}

const req = (headers = {}, method = "GET") =>
  new Request("https://acs.slickagent.ai/media/story.mp4", { method, headers });
const bytes = async (r) => [...new Uint8Array(await r.arrayBuffer())];

test("parseRange", () => {
  assert.deepEqual(parseRange("bytes=0-1", SIZE), { start: 0, end: 1 });
  assert.deepEqual(parseRange("bytes=100-", SIZE), { start: 100, end: 999 });
  assert.deepEqual(parseRange("bytes=-100", SIZE), { start: 900, end: 999 });
  assert.deepEqual(parseRange("bytes=-5000", SIZE), { start: 0, end: 999 });
  assert.deepEqual(parseRange("bytes=990-5000", SIZE), { start: 990, end: 999 });
  assert.equal(parseRange("bytes=1000-", SIZE), "unsatisfiable");
  assert.equal(parseRange("bytes=-0", SIZE), "unsatisfiable");
  assert.equal(parseRange("bytes=5-4", SIZE), null);
  assert.equal(parseRange("bytes=0-1,5-6", SIZE), null);
  assert.equal(parseRange(null, SIZE), null);
  assert.equal(parseRange("items=0-1", SIZE), null);
  assert.equal(parseRange("bytes=a-b", SIZE), null);
});

test("Safari's first probe gets exactly two bytes", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1" }), { ASSETS: assets() });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), "bytes 0-1/1000");
  assert.equal(r.headers.get("content-length"), "2");
  assert.equal(r.headers.get("accept-ranges"), "bytes");
  assert.equal(r.headers.get("content-type"), "video/mp4");
  assert.deepEqual(await bytes(r), [0, 1]);
});

test("a range across chunk edges streams the right bytes", async () => {
  const r = await worker.fetch(req({ Range: "bytes=300-800" }), { ASSETS: assets() });
  const got = await bytes(r);
  assert.equal(r.headers.get("content-length"), "501");
  assert.deepEqual(got, [...BODY.subarray(300, 801)]);
});

test("open-ended and suffix ranges reach the end of the file", async () => {
  assert.deepEqual(await bytes(await worker.fetch(req({ Range: "bytes=990-" }), { ASSETS: assets() })), [...BODY.subarray(990)]);
  const r = await worker.fetch(req({ Range: "bytes=-3" }), { ASSETS: assets() });
  assert.equal(r.headers.get("content-range"), "bytes 997-999/1000");
  assert.deepEqual(await bytes(r), [...BODY.subarray(997)]);
});

test("an unsatisfiable range is 416 with the size", async () => {
  const r = await worker.fetch(req({ Range: "bytes=5000-" }), { ASSETS: assets() });
  assert.equal(r.status, 416);
  assert.equal(r.headers.get("content-range"), "bytes */1000");
});

test("no range: the whole file, advertising ranges", async () => {
  const r = await worker.fetch(req(), { ASSETS: assets() });
  assert.equal(r.status, 200);
  assert.equal(r.headers.get("accept-ranges"), "bytes");
  assert.equal((await bytes(r)).length, SIZE);
});

test("a multi-range request gets the whole file", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1,5-6" }), { ASSETS: assets() });
  assert.equal(r.status, 200);
});

test("a 206 from the assets passes through unchanged", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1" }), {
    ASSETS: assets({ status: 206, headers: { "content-range": "bytes 0-1/1000", "content-length": "2" } }),
  });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), "bytes 0-1/1000");
});

test("a 404 from the assets passes through", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1" }), { ASSETS: assets({ status: 404 }) });
  assert.equal(r.status, 404);
});

test("HEAD with a range has the headers and no body", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1" }, "HEAD"), { ASSETS: assets() });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-length"), "2");
  assert.equal(r.body, null);
});

test("when the assets leave out Content-Length, the size comes from media/sizes.json", async () => {
  const r = await worker.fetch(req({ Range: "bytes=0-1" }), { ASSETS: assets({ length: false }) });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), "bytes 0-1/1000");
  assert.deepEqual(await bytes(r), [0, 1]);
});

test("a file the size list doesn't know is served whole", async () => {
  const r = await worker.fetch(new Request("https://acs.slickagent.ai/media/other.mp4", { headers: { Range: "bytes=0-1" } }),
    { ASSETS: assets({ length: false }) });
  assert.equal(r.status, 200);
});

test("without a range, the whole file still says how long it is, even when the assets don't", async () => {
  for (const method of ["GET", "HEAD"]) {
    const r = await worker.fetch(req({}, method), { ASSETS: assets({ length: false }) });
    assert.equal(r.status, 200);
    assert.equal(r.headers.get("content-length"), "1000", method);
    if (method === "GET") assert.equal((await bytes(r)).length, SIZE);
    else assert.equal(r.body, null);
  }
});

test("a fingerprinted address is answered like the plain one", async () => {
  const r = await worker.fetch(new Request("https://acs.slickagent.ai/media/story.mp4?v=0123456789ab", { headers: { Range: "bytes=0-1" } }),
    { ASSETS: assets({ length: false }) });
  assert.equal(r.status, 206);
  assert.equal(r.headers.get("content-range"), "bytes 0-1/1000");
});
