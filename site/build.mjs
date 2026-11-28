// Renders pages/ with brand.json into dist/, copies assets/ and the media, and, once the repo is public
// (brand.sourceUrl is set), the repo's own scripts/install.sh. No dependencies.
//
//   {{key}}               the brand value
//   {{#key}}…{{/key}}     kept only when the key is set (not null, not "")
//   {{^key}}…{{/key}}     kept only when it isn't
import { cpSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const MEDIA = ["story.mp4", "story.vtt", "poster.jpg"];

export class MissingMedia extends Error {
  constructor(missing, mediaDir) {
    super(
      `The video isn't made yet (missing ${missing.join(", ")} in ${mediaDir}). Make it with:\n` +
        `  sh make-media.sh <story-export-dir>\n` +
        `for example the export folder of the story in ~/Movies/Agentic Cinema Studio/stories/.`,
    );
    this.name = "MissingMedia";
  }
}

function known(brand, key) {
  if (!Object.hasOwn(brand, key)) throw new Error(`The page uses {{${key}}}, which brand.json doesn't have`);
  return brand[key];
}

const isSet = (v) => v !== null && v !== undefined && v !== "" && v !== false;

export function render(template, brand) {
  let out = template;
  // Sections first (innermost-agnostic: they don't nest in these pages), then plain keys.
  out = out.replace(/\{\{([#^])(\w+)\}\}([\s\S]*?)\{\{\/\2\}\}/g, (_, kind, key, body) => {
    const on = isSet(known(brand, key));
    return (kind === "#") === on ? body : "";
  });
  return out.replace(/\{\{(\w+)\}\}/g, (_, key) => String(known(brand, key) ?? ""));
}

export async function build({ brand, outDir, mediaDir, repoRoot }) {
  const missing = MEDIA.filter((f) => !existsSync(join(mediaDir, f)));
  if (missing.length) throw new MissingMedia(missing, mediaDir);

  // The media are cached for a year, so their addresses carry a fingerprint of the files (`?v=…`): a new cut gets a
  // new address instead of hiding behind a visitor's cached copy of the old one.
  const hash = createHash("sha256");
  for (const f of MEDIA) hash.update(f).update(readFileSync(join(mediaDir, f)));
  const pageKeys = { ...brand, mediaVersion: hash.digest("hex").slice(0, 12) };

  rmSync(outDir, { recursive: true, force: true });
  mkdirSync(outDir, { recursive: true });

  for (const name of readdirSync(join(HERE, "pages"))) {
    writeFileSync(join(outDir, name), render(readFileSync(join(HERE, "pages", name), "utf8"), pageKeys));
  }
  cpSync(join(HERE, "assets"), join(outDir, "assets"), { recursive: true });

  mkdirSync(join(outDir, "media"));
  for (const f of MEDIA) cpSync(join(mediaDir, f), join(outDir, "media", f));
  // The range Worker needs each file's size, and the static assets don't always send Content-Length.
  const sizes = Object.fromEntries(MEDIA.map((f) => [f, statSync(join(mediaDir, f)).size]));
  writeFileSync(join(outDir, "media", "sizes.json"), JSON.stringify(sizes));

  if (isSet(brand.sourceUrl)) cpSync(join(repoRoot, "scripts", "install.sh"), join(outDir, "install.sh"));
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const brand = JSON.parse(readFileSync(join(HERE, "brand.json"), "utf8"));
  build({ brand, outDir: join(HERE, "dist"), mediaDir: join(HERE, "media"), repoRoot: resolve(HERE, "..") }).catch((e) => {
    console.error(e.message);
    process.exit(1);
  });
}
