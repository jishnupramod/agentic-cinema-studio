import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const read = (f: string) => readFileSync(join(__dirname, f), "utf8");
const tokens = read("tokens.css");
const app = read("app.css");

describe("design tokens", () => {
  it.each([
    ["--paper", "#EEEEE8"],
    ["--sheet", "#F7F7F2"],
    ["--ink", "#1A1A1A"],
    ["--mute", "#5A5A54"],
    ["--pencil", "#2F5FA7"],
    ["--red", "#C7362B"],
    ["--ok", "#2E7D4F"],
  ])("%s is %s", (name, hex) => {
    expect(tokens).toContain(`${name}: ${hex};`);
  });

  it("defines fonts, border and hard shadows", () => {
    expect(tokens).toMatch(/--font-ui:[^;]*Bricolage Grotesque/);
    expect(tokens).toMatch(/--font-body:[^;]*Literata/);
    expect(tokens).toMatch(/--font-note:[^;]*Caveat/);
    expect(tokens).toContain("--border: 2px solid var(--ink);");
    expect(tokens).toContain("--shadow: 3px 3px 0 var(--ink);");
    expect(tokens).toContain("--shadow-primary: 3px 3px 0 var(--pencil);");
    expect(tokens).toContain("--shadow-need: 3px 3px 0 var(--red);");
  });

  it("has no dark-mode block", () => {
    expect(tokens).not.toContain("prefers-color-scheme: dark");
  });

  it("defines the material utility classes", () => {
    for (const c of [".sheet", ".btn", ".btn-primary", ".btn-secondary", ".note", ".note-need", ".need"]) {
      expect(app).toContain(c + " ");
    }
  });

  it("marks the open step with a pencil rule, keeping the boxed red treatment for needs-you only", () => {
    const rule = (sel: string) => app.match(new RegExp(sel.replace(/\./g, "\\.") + " \\{([^}]*)\\}"))?.[1] ?? "";
    expect(rule(".step.selected")).toMatch(/border-left: 3px solid var\(--pencil\)/);
    expect(rule(".step.selected")).not.toMatch(/box-shadow|background/);
    expect(rule(".step.need")).toMatch(/box-shadow: var\(--shadow-need\)/);
    expect(app).not.toMatch(/\.step\.need\.selected \{[^}]*border-color/);
  });

  it("has a pencil focus ring and reduced-motion handling", () => {
    expect(app).toMatch(/:focus-visible[^}]*var\(--pencil\)/);
    expect(app).toContain("prefers-reduced-motion");
  });
});
