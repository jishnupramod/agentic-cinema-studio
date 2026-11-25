// The only Worker code on acs.slickagent.ai, and it runs only for /media/* (wrangler.toml: run_worker_first).
// Safari asks for a video in byte ranges and won't play one served whole, and Cloudflare's static assets answer a
// Range request with the whole file. So this answers ranges itself: it streams just the asked-for bytes out of the
// asset, never holding the file in memory. Everything else on the site is served straight from the assets.

/**
 * The asked-for range of a file of `size` bytes: {start, end} (inclusive), "unsatisfiable", or null for "serve the
 * whole file" (no header, a malformed one, or several ranges at once, which the page never asks for).
 */
export function parseRange(header, size) {
  if (!header) return null;
  const m = /^bytes=(\d*)-(\d*)$/.exec(header.trim());
  if (!m || (m[1] === "" && m[2] === "")) return null;
  if (m[1] === "") {
    const suffix = Number(m[2]);
    if (suffix === 0) return "unsatisfiable";
    return { start: Math.max(0, size - suffix), end: size - 1 };
  }
  const start = Number(m[1]);
  const end = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  if (m[2] !== "" && Number(m[2]) < start) return null;
  if (start >= size) return "unsatisfiable";
  return { start, end };
}

/** The body's bytes from `start` to `end` (inclusive), as a stream: skips the head, stops after the tail. */
function slice(body, start, end) {
  let at = 0;
  const want = end - start + 1;
  let sent = 0;
  return body.pipeThrough(
    new TransformStream({
      transform(chunk, controller) {
        const from = Math.max(0, start - at);
        at += chunk.byteLength;
        if (from >= chunk.byteLength) return;
        const part = chunk.subarray(from, from + (want - sent));
        sent += part.byteLength;
        controller.enqueue(part);
        if (sent >= want) controller.terminate();
      },
    }),
  );
}

/** The file's size: its Content-Length, or else the build's media/sizes.json (the assets may stream without one). */
async function sizeOf(request, asset, env) {
  const length = asset.headers.get("content-length");
  if (length !== null && /^\d+$/.test(length)) return Number(length);
  const list = await env.ASSETS.fetch(new Request(new URL("/media/sizes.json", request.url)));
  if (!list.ok) return null;
  const size = (await list.json())[decodeURIComponent(new URL(request.url).pathname.split("/").pop())];
  return Number.isInteger(size) ? size : null;
}

/**
 * On Cloudflare a streamed body is sent chunked, without Content-Length, unless it's a FixedLengthStream, and Safari
 * wants the length. (Node, where the tests run, has no FixedLengthStream and keeps the header as set.)
 */
function fixedLength(body, length) {
  return typeof FixedLengthStream === "function" ? body.pipeThrough(new FixedLengthStream(length)) : body;
}

export default {
  async fetch(request, env) {
    const asset = await env.ASSETS.fetch(request);
    if (asset.status !== 200) return asset;
    const size = await sizeOf(request, asset, env);
    if (size === null) return asset;

    const headers = new Headers(asset.headers);
    headers.set("Accept-Ranges", "bytes");
    const range = parseRange(request.headers.get("Range"), size);
    const head = request.method === "HEAD";

    if (range === null) {
      headers.set("Content-Length", String(size));
      if (head) {
        asset.body?.cancel();
        return new Response(null, { status: 200, headers });
      }
      return new Response(fixedLength(asset.body, size), { status: 200, headers });
    }
    if (range === "unsatisfiable") {
      asset.body?.cancel();
      headers.set("Content-Range", `bytes */${size}`);
      headers.delete("Content-Length");
      return new Response(null, { status: 416, headers });
    }
    headers.set("Content-Range", `bytes ${range.start}-${range.end}/${size}`);
    headers.set("Content-Length", String(range.end - range.start + 1));
    if (head) {
      asset.body?.cancel();
      return new Response(null, { status: 206, headers });
    }
    return new Response(fixedLength(slice(asset.body, range.start, range.end), range.end - range.start + 1), { status: 206, headers });
  },
};
