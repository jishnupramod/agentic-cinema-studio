// make-media.sh on a two-second stand-in story; skipped where ffmpeg isn't installed (the site's CI job).
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdtempSync, openSync, readSync, closeSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { SITE } from "./helpers.mjs";

const hasFfmpeg = spawnSync("ffmpeg", ["-version"]).status === 0;

/** The top-level MP4 boxes in order, e.g. ["ftyp", "moov", "free", "mdat"]. */
function topBoxes(path) {
  const fd = openSync(path, "r");
  const size = statSync(path).size;
  const names = [];
  let at = 0;
  const head = Buffer.alloc(16);
  while (at + 8 <= size) {
    readSync(fd, head, 0, 16, at);
    let len = head.readUInt32BE(0);
    if (len === 1) len = Number(head.readBigUInt64BE(8));
    if (len === 0) len = size - at;
    names.push(head.toString("latin1", 4, 8));
    at += len;
  }
  closeSync(fd);
  return names;
}

test("make-media.sh makes a small web video that starts fast, captions and a poster", { skip: !hasFfmpeg && "no ffmpeg" }, () => {
  const story = mkdtempSync(join(tmpdir(), "acs-story-export-"));
  const out = mkdtempSync(join(tmpdir(), "acs-site-media-"));
  execFileSync("ffmpeg", [
    "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30:duration=2",
    "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
    "-shortest", join(story, "story.mp4"),
  ]);
  writeFileSync(join(story, "captions.srt"), "1\n00:00:00,000 --> 00:00:01,000\nHello.\n\n2\n00:00:01,000 --> 00:00:02,000\nAgain.\n");

  execFileSync("sh", [join(SITE, "make-media.sh"), story], { env: { ...process.env, ACS_SITE_MEDIA_OUT: out }, stdio: "pipe" });

  const mp4 = join(out, "story.mp4");
  assert.ok(statSync(mp4).size <= 20 * 1024 * 1024);
  const codecs = execFileSync("ffprobe", ["-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", mp4], { encoding: "utf8" });
  assert.deepEqual(codecs.trim().split("\n").sort(), ["aac", "h264"]);
  const boxes = topBoxes(mp4);
  assert.ok(boxes.indexOf("moov") < boxes.indexOf("mdat"), `moov before mdat: ${boxes}`);
  assert.match(readFileSync(join(out, "story.vtt"), "utf8"), /^WEBVTT/);
  assert.ok(existsSync(join(out, "poster.jpg")));
});

test("make-media.sh refuses a folder without the story", { skip: !hasFfmpeg && "no ffmpeg" }, () => {
  const empty = mkdtempSync(join(tmpdir(), "acs-story-empty-"));
  const r = spawnSync("sh", [join(SITE, "make-media.sh"), empty], {
    env: { ...process.env, ACS_SITE_MEDIA_OUT: mkdtempSync(join(tmpdir(), "acs-site-media-")) },
    encoding: "utf8",
  });
  assert.notEqual(r.status, 0);
  assert.match(r.stderr, /story\.mp4/);
});
