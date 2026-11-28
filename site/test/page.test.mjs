import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { buildWith, PUBLIC, SOURCE } from "./helpers.mjs";

const YT = "https://www.youtube.com/watch?v=example";
const before = await buildWith({ sourceUrl: null, guidesUrl: null, youtubeUrl: null });
const after = await buildWith({ ...PUBLIC, youtubeUrl: YT });
const page = (out, name = "index.html") => readFileSync(join(out, name), "utf8");
const css = (out) => readFileSync(join(out, "assets/styles.css"), "utf8");
const visible = (html) =>
  html.replace(/<head>[\s\S]*?<\/head>/, "").replace(/<script[\s\S]*?<\/script>/g, "").replace(/<[^>]+>/g, " ")
    .replace(/&#39;|&rsquo;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");
const attrs = (html, name) => [...html.matchAll(new RegExp(`\\s${name}="([^"]*)"`, "g"))].map((m) => m[1]);

const ALLOWED_OFFSITE = (url) =>
  url === "mailto:agent@slickagent.ai" || url === "https://slickagent.ai" || url === "https://slickagent.ai/" ||
  url.startsWith(SOURCE) || url === YT || url.startsWith("https://acs.slickagent.ai/");

for (const [label, out] of [["before go-public", before], ["after go-public", after]]) {
  test(`${label}: nothing is loaded from another site, and every local link exists`, () => {
    for (const name of ["index.html", "404.html"]) {
      const html = page(out, name);
      assert.doesNotMatch(html, /<iframe/i);
      const urls = [...attrs(html, "src"), ...attrs(html, "href"), ...attrs(html, "poster"), ...attrs(html, "content").filter((u) => /^https?:/.test(u))];
      for (const u of urls) {
        if (u.startsWith("#")) continue;
        if (/^(https?:|mailto:)/.test(u)) { assert.ok(ALLOWED_OFFSITE(u), `${name}: ${u}`); continue; }
        assert.ok(u.startsWith("/"), `${name}: relative link ${u}`);
        const path = u.split(/[?#]/)[0];
        assert.ok(existsSync(join(out, path === "/" ? "index.html" : path)), `${name}: ${u} is missing from dist`);
      }
      for (const id of attrs(html, "href").filter((h) => h.startsWith("#") && h.length > 1)) {
        assert.match(html, new RegExp(`id="${id.slice(1)}"`), `${name}: anchor ${id}`);
      }
    }
    for (const [, u] of css(out).matchAll(/url\(["']?([^"')]+)["']?\)/g)) {
      assert.ok(u.startsWith("/") || u.startsWith("data:"), `css ${u}`);
      if (u.startsWith("/")) assert.ok(existsSync(join(out, u)), `css ${u} is missing`);
    }
  });

  test(`${label}: the page says only true things about ACS`, () => {
    const text = visible(page(out)).toLowerCase();
    // "chapters": the Publish kit includes them only when a story has enough, and the screenshot shows one without.
    for (const banned of ["any agent", "upload", "windows", "intel", "nothing leaves", "chapters"]) {
      assert.ok(!text.includes(banned), `says "${banned}"`);
    }
    for (const needed of [
      "your script.", "on the big screen.", "with your claude code in the director's chair",
      "made by local models on your mac", "apple silicon", "comfy desktop", "no cookies, no analytics.",
      "agent@slickagent.ai",
    ]) {
      assert.ok(text.includes(needed), `missing "${needed}"`);
    }
  });
}

test("the video plays only when asked, with captions and a poster", () => {
  const html = page(before);
  const video = html.match(/<video[^>]*>/g);
  assert.equal(video.length, 1);
  for (const a of ["controls", "playsinline", 'preload="metadata"']) assert.ok(video[0].includes(a), a);
  assert.doesNotMatch(video[0], /autoplay/);
  // Each media address carries the media's fingerprint, so a new cut is never hidden behind a year-long browser cache.
  const v = video[0].match(/src="\/media\/story\.mp4\?v=([0-9a-f]{12})"/)?.[1];
  assert.ok(v, video[0]);
  assert.ok(video[0].includes(`poster="/media/poster.jpg?v=${v}"`), video[0]);
  assert.match(html, new RegExp(`<track kind="captions"[^>]*src="/media/story\\.vtt\\?v=${v}"[^>]*default`));
});

test("before go-public: GitHub is coming, and there's no install line or guides", () => {
  const html = page(before);
  assert.equal(visible(html).match(/GitHub \(soon\)/g)?.length, 2, "in the nav and the footer");
  assert.match(visible(html), /Coming soon to GitHub/);
  assert.doesNotMatch(html, /curl|Guides|Copy/);
  assert.ok(!attrs(html, "href").some((h) => /youtube/i.test(h)), "no YouTube link before there's a URL");
});

test("after go-public: GitHub, Guides, the install line and Copy; and the YouTube link once it exists", () => {
  const html = page(after);
  assert.doesNotMatch(html, /\(soon\)|Coming soon/);
  assert.equal(attrs(html, "href").filter((h) => h === SOURCE).length >= 2, true);
  assert.equal(attrs(html, "href").filter((h) => h === PUBLIC.guidesUrl).length, 2);
  assert.ok(html.includes("curl -fsSL https://acs.slickagent.ai/install.sh | sh"));
  assert.match(html, /<button[^>]*data-copy[^>]*>Copy<\/button>/);
  assert.match(html, new RegExp(`<a href="${YT.replace(/[.?]/g, "\\$&")}"[^>]*>Also on YouTube`));
});

test("the basics: language, skip link, one h1, alt text, sharing tags, icon", () => {
  const html = page(before);
  assert.match(html, /<html lang="en">/);
  assert.match(html, /<a class="skip" href="#main">/);
  assert.equal(html.match(/<h1[\s>]/g).length, 1);
  for (const img of html.match(/<img[^>]*>/g) ?? []) assert.match(img, /alt="[^"]+"/, img);
  assert.match(html, /<meta name="viewport"/);
  assert.match(html, /<meta property="og:title"/);
  assert.match(html, /<meta property="og:image" content="https:\/\/acs\.slickagent\.ai\/assets\/img\/og\.jpg"/);
  assert.match(html, /<meta name="twitter:card" content="summary_large_image"/);
  assert.match(html, /<link rel="icon" href="\/assets\/favicon\.svg"/);
});

test("the styles respect reduced motion and show keyboard focus", () => {
  assert.match(css(before), /@media \(prefers-reduced-motion: reduce\)/);
  assert.match(css(before), /:focus-visible/);
});

test("the 404 page leads home", () => {
  assert.match(page(before, "404.html"), /<a[^>]*href="\/"/);
});
