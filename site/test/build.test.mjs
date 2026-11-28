import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { render, MissingMedia } from "../build.mjs";
import { buildWith, PUBLIC, REPO, CSP, BRAND, standInMedia } from "./helpers.mjs";
import { build } from "../build.mjs";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";

test("render fills keys and keeps blocks by whether the key is set", () => {
  const b = { name: "ACS", sourceUrl: null, youtubeUrl: "https://y" };
  assert.equal(
    render("{{name}}{{#sourceUrl}}S{{/sourceUrl}}{{^sourceUrl}}N{{/sourceUrl}}{{#youtubeUrl}}{{youtubeUrl}}{{/youtubeUrl}}", b),
    "ACSNhttps://y",
  );
});

test("render refuses an unknown key", () => {
  assert.throws(() => render("{{nope}}", {}), /nope/);
  assert.throws(() => render("{{#nope}}x{{/nope}}", {}), /nope/);
});

test("before go-public there is no installer and no curl line", async () => {
  const out = await buildWith({ sourceUrl: null, guidesUrl: null });
  assert.equal(existsSync(join(out, "install.sh")), false);
  const html = readFileSync(join(out, "index.html"), "utf8");
  assert.doesNotMatch(html, /curl -fsSL/);
  assert.match(html, /GitHub \(soon\)/);
  assert.doesNotMatch(html, /\{\{|\}\}/);
});

test("after go-public the installer is the repo's own, byte for byte", async () => {
  const out = await buildWith(PUBLIC);
  assert.deepEqual(readFileSync(join(out, "install.sh")), readFileSync(join(REPO, "scripts/install.sh")));
  assert.match(readFileSync(join(out, "index.html"), "utf8"), /curl -fsSL https:\/\/acs\.slickagent\.ai\/install\.sh \| sh/);
});

test("the curl line on the page is the README's", async () => {
  const readme = readFileSync(join(REPO, "README.md"), "utf8");
  const line = "curl -fsSL https://acs.slickagent.ai/install.sh | sh";
  assert.ok(readme.includes(line));
  assert.ok(readFileSync(join(await buildWith(PUBLIC), "index.html"), "utf8").includes(line));
});

test("media is copied, and missing media stops the build with the command to run", async () => {
  const out = await buildWith({});
  for (const f of ["story.mp4", "story.vtt", "poster.jpg"]) assert.ok(existsSync(join(out, "media", f)), f);
  assert.deepEqual(JSON.parse(readFileSync(join(out, "media", "sizes.json"), "utf8")), { "story.mp4": 16, "story.vtt": 7, "poster.jpg": 4 });
  await assert.rejects(buildWith({}, { media: false }), (e) => e instanceof MissingMedia && /make-media\.sh/.test(e.message));
});

test("the security headers are exactly the design's", async () => {
  const h = readFileSync(join(await buildWith({}), "_headers"), "utf8");
  assert.ok(h.includes(`Content-Security-Policy: ${CSP}`), h);
  assert.match(h, /\/install\.sh\n\s+Content-Type: text\/plain; charset=utf-8\n\s+Cache-Control: no-cache/);
  assert.match(h, /\/media\/\*\n\s+Cache-Control: public, max-age=31536000, immutable/);
});

test("robots and sitemap point at the site", async () => {
  const out = await buildWith({});
  assert.match(readFileSync(join(out, "robots.txt"), "utf8"), /Sitemap: https:\/\/acs\.slickagent\.ai\/sitemap\.xml/);
  assert.match(readFileSync(join(out, "sitemap.xml"), "utf8"), /<loc>https:\/\/acs\.slickagent\.ai\/<\/loc>/);
});

test("the page is served only at its own address, not at a workers.dev one or per-version previews", () => {
  const toml = readFileSync(join(REPO, "site", "wrangler.toml"), "utf8");
  assert.match(toml, /^workers_dev = false$/m);
  assert.match(toml, /^preview_urls = false$/m);
  assert.match(toml, /pattern = "acs\.slickagent\.ai", custom_domain = true/);
});

test("the media fingerprint follows the media: same files, same address; a new cut, a new one", async () => {
  const version = async (mediaDir) => {
    const outDir = mkdtempSync(join(tmpdir(), "acs-site-dist-"));
    await build({ brand: BRAND, outDir, mediaDir, repoRoot: REPO });
    return readFileSync(join(outDir, "index.html"), "utf8").match(/story\.mp4\?v=([0-9a-f]{12})/)[1];
  };
  const a = standInMedia(), b = standInMedia();
  assert.equal(await version(a), await version(b));
  writeFileSync(join(b, "story.mp4"), Buffer.alloc(17));
  assert.notEqual(await version(a), await version(b));
});

test("the README's video and the page's YouTube link are the same published video", async () => {
  const readme = readFileSync(join(REPO, "README.md"), "utf8");
  const linked = readme.match(/\(docs\/images\/thumbnail\.jpg\)\]\(([^)]+)\)/)?.[1];
  assert.match(BRAND.youtubeUrl ?? "", /^https:\/\/youtu\.be\/[\w-]{11}$/);
  assert.equal(linked, BRAND.youtubeUrl);
  const html = readFileSync(join(await buildWith({}), "index.html"), "utf8");
  assert.ok(html.includes(`<a href="${BRAND.youtubeUrl}">Also on YouTube</a>`));
});

test("the site is switched on for the public repo: the installer is served and GitHub is linked", async () => {
  assert.equal(BRAND.sourceUrl, "https://github.com/jishnupramod/agentic-cinema-studio");
  assert.equal(BRAND.guidesUrl, `${BRAND.sourceUrl}/tree/main/docs`);
  const out = await buildWith({});
  assert.deepEqual(readFileSync(join(out, "install.sh")), readFileSync(join(REPO, "scripts/install.sh")));
  assert.doesNotMatch(readFileSync(join(out, "index.html"), "utf8"), /\(soon\)|Coming soon/);
});
