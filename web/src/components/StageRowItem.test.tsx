import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { Job, StageRow } from "../types";
import { StageRowItem, needsLine, stageChip, stageMark, stageNeeds, waitingCount } from "./StageRowItem";

const failed = { id: "j1", kind: "film.approve_recommended", state: "failed" } as Job;
const row = (o: Partial<StageRow> = {}): StageRow => ({
  id: "keyframes", label: "Keyframes", state: "ready", skipped: false, detail: "", job: null, job_options: {}, options: [],
  approve_job: null, running: false, last_job: null, ...o,
});

describe("stageChip", () => {
  it("shows a failed last job on a row that is not done", () => {
    expect(stageChip(row({ last_job: failed }))).toEqual({ cls: "bad", text: "failed" });
    expect(stageChip(row({ state: "needs_you", last_job: failed }))).toEqual({ cls: "bad", text: "failed" });
  });

  it("keeps a done row done when its last job failed", () => {
    expect(stageChip(row({ state: "done", last_job: failed }))).toEqual({ cls: "ok", text: "done" });
  });

  it("shows running over everything", () => {
    expect(stageChip(row({ state: "done", running: true, last_job: failed }))).toEqual({ cls: "run", text: "running" });
  });
});

const ROW = row();
const miss = (id: string, label: string, needed_by: string[], message = "down") =>
  ({ id, group: "g", label, status: "missing", message, fix: "", action: null, action_args: {}, needed_by, used_for: "", note: "" }) as const;

it("finds the failed checks a stage still needs", () => {
  const checks = [miss("voicestudio", "VoiceStudio", ["voice"]), { ...miss("claude", "Claude CLI", ["voice"]), status: "ok" as const },
                  { ...miss("x", "X", ["voice"]), status: "warn" as const }];
  expect(stageNeeds("voice", "ready", checks as any).map((c) => c.id)).toEqual(["voicestudio"]);
  expect(stageNeeds("voice", "done", checks as any)).toEqual([]);
  expect(stageNeeds("voice", "off", checks as any)).toEqual([]);
  expect(stageNeeds("voice", "ready", null)).toEqual([]);
});

it("shows one needs line (plain text: rows are links)", () => {
  render(<StageRowItem row={ROW} needs={[miss("comfyui", "ComfyUI", ["images"], "not running")] as any} />);
  expect(screen.getByText("Needs ComfyUI. Fix in Setup")).toBeInTheDocument();
  expect(screen.queryByRole("link")).toBeNull();
});

it("adds VoiceStudio's message when it is the only missing check", () => {
  const vs = miss("voicestudio", "VoiceStudio", ["voice"], "VoiceStudio is not running (used by tale, moon)");
  expect(needsLine([vs] as any)).toBe("Needs VoiceStudio. Fix in Setup — VoiceStudio is not running (used by tale, moon)");
  expect(needsLine([vs, miss("comfyui", "ComfyUI", ["voice"])] as any)).toBe("Needs VoiceStudio, ComfyUI. Fix in Setup");
  expect(needsLine([])).toBe("");
});

it("names several needs together", () => {
  render(<StageRowItem row={ROW} needs={[miss("comfyui", "ComfyUI", ["images"]), miss("models:t", "Models · T", ["images"])] as any} />);
  expect(screen.getByText("Needs ComfyUI, Models · T. Fix in Setup")).toBeInTheDocument();
});

describe("stageMark", () => {
  it("ticks a done step", () => {
    expect(stageMark(row({ state: "done" }))).toEqual({ cls: "done", mark: "✓" });
  });

  it("boxes a step that needs you, with how many items wait when the detail says", () => {
    expect(stageMark(row({ state: "needs_you", detail: "3 of 5 chapters have music · approve a take for: c1, c2" })))
      .toEqual({ cls: "need", mark: "2 for you" });
    expect(stageMark(row({ state: "needs_you", detail: "something to look at" }))).toEqual({ cls: "need", mark: "for you" });
  });

  it("says making… for a running step, over its own state", () => {
    expect(stageMark(row({ state: "done", running: true }))).toEqual({ cls: "run", mark: "making…" });
  });

  it("keeps ready in ink and greys blocked and off steps", () => {
    expect(stageMark(row({ state: "ready" }))).toEqual({ cls: "ready", mark: "" });
    expect(stageMark(row({ state: "blocked" }))).toEqual({ cls: "later", mark: "" });
    expect(stageMark(row({ state: "off" }))).toEqual({ cls: "later", mark: "off" });
  });

  it("marks a failed last job on a step that is not done", () => {
    expect(stageMark(row({ last_job: failed }))).toEqual({ cls: "failed", mark: "failed" });
    expect(stageMark(row({ state: "done", last_job: failed }))).toEqual({ cls: "done", mark: "✓" });
  });
});

describe("waitingCount", () => {
  it.each([
    ["approve: alice voice, bob voice", 2],
    ["approve sheets: hero", 1],
    ["approve an audition: a, b, c", 3],
    ["2 of 4 cues have sound · approve a take for: c1", 1],
    ["4 shots to approve · 2 recommended to approve", 4],
    ["1 shot to approve · 1 recommended to approve", 1],
    ["3 cues ready · 2 need you", 2],
    ["approve or redo: wide 1 — too dark, too busy; tall 2 — cut off", 2],
  ])("%s -> %i", (detail, n) => {
    expect(waitingCount(detail)).toBe(n);
  });

  it.each([
    "2 of 6 shots approved · 2 recommended to approve",
    "the thumbnail's beat is gone",
    "",
  ])("%s -> none", (detail) => {
    expect(waitingCount(detail)).toBeNull();
  });
});

describe("a skipped stage", () => {
  const skipped = row({ id: "sound", label: "Sound", state: "off", skipped: true,
                        detail: "Skipped: sign in to Hugging Face on Setup to add sound." });

  it("reads skipped, not off", () => {
    expect(stageMark(skipped)).toEqual({ cls: "later skipped", mark: "skipped" });
    expect(stageChip(skipped)).toEqual({ cls: "muted", text: "skipped" });
    expect(stageMark(row({ state: "off" }))).toEqual({ cls: "later", mark: "off" });
  });

  it("still needs what Setup is missing, unlike a stage that is off", () => {
    const checks = [miss("stable-audio", "Stable Audio", ["sound"])];
    expect(stageNeeds("sound", "off", checks as any, true).map((c) => c.id)).toEqual(["stable-audio"]);
    expect(stageNeeds("sound", "off", checks as any)).toEqual([]);
  });
});
