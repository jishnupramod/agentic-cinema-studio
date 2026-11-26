// site/ ships in the public repo: nothing private, secret, generated or heavy may be tracked in it.
// The banned words are assembled from pieces so this file doesn't trip its own check, and the local account name
// and home folder come from the machine running the test rather than being written down here.
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync, statSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { join, basename, extname } from "node:path";

import { REPO } from "./helpers.mjs";

const j = (...parts) => parts.join("");
const esc = (s) => s.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");

const ALLOWED = new Set([".html", ".css", ".js", ".mjs", ".json", ".toml", ".md", ".txt", ".xml", ".svg", ".png", ".jpg", ".woff2", ".sh"]);
const BINARY = new Set([".png", ".jpg", ".woff2"]);
const BANNED_PATH = [/\.(mp4|mov|wav|m4a)$/i, /(^|\/)(node_modules|\.wrangler|dist)(\/|$)/, /(^|\/)(\.dev\.vars|\.env)/];
const WORDS = [
  j("account", "_id"),
  j("\\b(re|sk|ghp)", "_[A-Za-z0-9]{8,}"),
  j("Bear", "er "),
  j("ADMIN", "_TOKEN="),
  j("API", "_KEY="),
  j("gm", "ail"),
  esc(j("/Us", "ers/")),
  esc(homedir()),
  ...(userInfo().username.length >= 4 ? [esc(userInfo().username)] : []),
];
const BANNED_TEXT = new RegExp(WORDS.join("|"), "i");
const ACCOUNT_HEX = /account.*\b[0-9a-f]{32}\b|\b[0-9a-f]{32}\b.*account/i;
const MAX_BYTES = 400 * 1024;

export function problems(path, size, text) {
  const out = [];
  const ext = extname(path).toLowerCase();
  if (!ALLOWED.has(ext) && basename(path) !== "_headers") out.push("kind not allowed");
  if (BANNED_PATH.some((re) => re.test(path))) out.push("banned path");
  if (size > MAX_BYTES) out.push(`over ${MAX_BYTES} bytes`);
  if (text !== null) {
    const hit = text.match(BANNED_TEXT);
    if (hit) out.push(`banned text: ${hit[0]}`);
    if (text.split("\n").some((line) => ACCOUNT_HEX.test(line))) out.push("looks like an account id");
  }
  return out;
}

test("the checker catches what it must", () => {
  const bad = [
    ["site/media/story.mp4", 10, null],
    ["site/node_modules/x/index.js", 10, ""],
    ["site/dist/index.html", 10, ""],
    ["site/.dev.vars", 10, ""],
    ["site/.env.local", 10, ""],
    ["site/notes.docx", 10, null],
    ["site/big.jpg", MAX_BYTES + 1, null],
    ["site/wrangler.toml", 10, j("account", "_id = 'x'")],
    ["site/a.md", 10, "id for account: " + "0123456789abcdef".repeat(2)],
    ["site/a.md", 10, j("key r", "e_abcdefgh1234")],
    ["site/a.md", 10, j("s", "k_abcdefgh1234")],
    ["site/a.md", 10, j("gh", "p_abcdefgh1234")],
    ["site/a.md", 10, j("Authorization: Bea", "rer x")],
    ["site/a.md", 10, j("ADMIN_TO", "KEN=1")],
    ["site/a.md", 10, j("RESEND_API", "_KEY=1")],
    ["site/a.md", 10, j("someone@g", "mail.com")],
    ["site/a.md", 10, j("/Use", "rs/someone/x")],
    ["site/a.md", 10, `see ${homedir()}/x`],
  ];
  for (const [p, s, t] of bad) assert.notDeepEqual(problems(p, s, t), [], `${p}: ${t}`);
  assert.deepEqual(problems("site/pages/_headers", 10, "Cache-Control: no-cache"), []);
  assert.deepEqual(problems("site/assets/fonts/caveat-latin-700-normal.woff2", 1000, null), []);
});

test("every tracked file under site/ is fit for a public repo", () => {
  const files = execFileSync("git", ["ls-files", "site"], { cwd: REPO, encoding: "utf8" }).split("\n").filter(Boolean);
  assert.ok(files.length > 5, "site/ has tracked files");
  const found = {};
  for (const f of files) {
    const full = join(REPO, f);
    const text = BINARY.has(extname(f).toLowerCase()) ? null : readFileSync(full, "utf8");
    const p = problems(f, statSync(full).size, text);
    if (p.length) found[f] = p;
  }
  assert.deepEqual(found, {});
});
