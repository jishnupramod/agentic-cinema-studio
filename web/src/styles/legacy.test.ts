import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname, "..");
const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? files(p) : /\.(css|tsx?|html)$/.test(f) ? [p] : [];
  });
const OLD = ["accent", "radius", "bg", "panel", "run", "bad", "warn", "line", "muted", "font"];

describe("old token names", () => {
  it("are gone from every stylesheet and component", () => {
    const pattern = new RegExp(`var\\(--(${OLD.join("|")})\\)`, "g");
    const hits = files(SRC)
      .filter((f) => !f.endsWith("legacy.test.ts"))
      .flatMap((f) => (readFileSync(f, "utf8").match(pattern) ?? []).map((m) => `${f.slice(SRC.length + 1)}: ${m}`));
    expect(hits).toEqual([]);
  });

  it("are no longer defined", () => {
    const tokens = readFileSync(join(__dirname, "tokens.css"), "utf8");
    for (const name of OLD) expect(tokens).not.toMatch(new RegExp(`--${name}:`));
  });

  it("button hover never flips the border colour, and warn marks differ from missing ones", () => {
    const app = readFileSync(join(__dirname, "app.css"), "utf8");
    expect(app).not.toMatch(/button:hover \{[^}]*border-color/);
    const rule = (sel: string) => app.match(new RegExp(sel.replace(/\./g, "\\.") + " \\{([^}]*)\\}"))?.[1] ?? "";
    expect(rule(".mark.warn")).not.toBe("");
    expect(rule(".mark.warn")).not.toContain("var(--red)");
  });
});
