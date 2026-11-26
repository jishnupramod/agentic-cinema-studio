// Shared helpers for the site's tests: build into a temp folder with a stand-in brand and stand-in media.
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { build } from "../build.mjs";

export const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
export const REPO = resolve(SITE, "..");
export const BRAND = JSON.parse(readFileSync(join(SITE, "brand.json"), "utf8"));
export const SOURCE = "https://github.com/jishnupramod/agentic-cinema-studio";
export const PUBLIC = { sourceUrl: SOURCE, guidesUrl: `${SOURCE}/tree/main/docs` };
export const CSP =
  "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; " +
  "media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

export function standInMedia() {
  const dir = mkdtempSync(join(tmpdir(), "acs-site-media-"));
  writeFileSync(join(dir, "story.mp4"), Buffer.alloc(16));
  writeFileSync(join(dir, "story.vtt"), "WEBVTT\n");
  writeFileSync(join(dir, "poster.jpg"), Buffer.alloc(4));
  return dir;
}

/** Build the site with `overrides` on top of brand.json; returns the output folder. */
export async function buildWith(overrides = {}, { media = true } = {}) {
  const outDir = mkdtempSync(join(tmpdir(), "acs-site-dist-"));
  const mediaDir = media ? standInMedia() : join(mkdtempSync(join(tmpdir(), "acs-site-nomedia-")), "media");
  if (!media) mkdirSync(mediaDir);
  await build({ brand: { ...BRAND, ...overrides }, outDir, mediaDir, repoRoot: REPO });
  return outDir;
}
