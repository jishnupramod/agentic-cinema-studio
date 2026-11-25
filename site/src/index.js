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

export default {
  async fetch(request, env) {
    const asset = await env.ASSETS.fetch(request);
    const size = Number(asset.headers.get("content-length"));
    if (asset.status !== 200 || !Number.isFinite(size) || !asset.headers.has("content-length")) return asset;

    const headers = new Headers(asset.headers);
    headers.set("Accept-Ranges", "bytes");
    const range = parseRange(request.headers.get("Range"), size);
    const head = request.method === "HEAD";

    if (range === null) return new Response(head ? null : asset.body, { status: 200, headers });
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
    return new Response(slice(asset.body, range.start, range.end), { status: 206, headers });
  },
};
