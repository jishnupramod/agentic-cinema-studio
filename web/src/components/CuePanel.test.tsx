import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import type { CueDetail } from "../types";
import { CuePanel } from "./CuePanel";

const cue: CueDetail = {
  row: { id: "amb1", kind: "ambience", where: "s01 – s02", prompt: "wind in trees", state: "ok", picked: "a002", note: "2 shots unwatched", running: false },
  takes: [
    { id: "a001", file: "/media/x/a1.wav", missing: false, outcome: "ok", error: null, verdict: "fail", reasons: ["clipping"], seconds: 5, picked: false },
    { id: "a002", file: "/media/x/a2.wav", missing: false, outcome: "ok", error: null, verdict: "pass", reasons: [], seconds: 6.5, picked: true },
  ],
  edit: [],
};

describe("CuePanel", () => {
  it("shows prompt, notes, audio takes with verdicts and the picked one marked", () => {
    const { container } = render(<CuePanel cue={cue} notes={["mistimed"]} onPick={vi.fn()} onReroll={vi.fn()} />);
    expect(screen.getByText("wind in trees")).toBeInTheDocument();
    expect(screen.getByText("2 shots unwatched")).toBeInTheDocument();
    expect(screen.getByText("mistimed")).toBeInTheDocument();
    expect(container.querySelectorAll("audio")).toHaveLength(2);
    expect(screen.getByText("✓ approved")).toBeInTheDocument();
    expect(screen.getByText("fail")).toBeInTheDocument();
    expect(screen.getByText("6.5 s")).toBeInTheDocument();
  });

  it("picks and rerolls", async () => {
    const onPick = vi.fn().mockResolvedValue(undefined);
    const onReroll = vi.fn().mockResolvedValue(undefined);
    render(<CuePanel cue={cue} onPick={onPick} onReroll={onReroll} />);
    await userEvent.click(screen.getByRole("button", { name: "Pick" }));
    expect(onPick).toHaveBeenCalledWith("a001", undefined);
    await userEvent.click(screen.getByRole("button", { name: "Reroll" }));
    expect(onReroll).toHaveBeenCalled();
  });

  it("offers Pick anyway when the refusal can be forced", async () => {
    const onPick = vi.fn()
      .mockRejectedValueOnce(new ApiError(409, "take failed its check", true))
      .mockResolvedValue(undefined);
    render(<CuePanel cue={cue} onPick={onPick} onReroll={vi.fn()} />);
    await userEvent.click(screen.getByRole("button", { name: "Pick" }));
    await userEvent.click(await screen.findByRole("button", { name: "Pick anyway" }));
    expect(onPick).toHaveBeenLastCalledWith("a001", true);
  });
});
