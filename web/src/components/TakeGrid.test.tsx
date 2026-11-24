import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import { TakeGrid, type TakeItem } from "./TakeGrid";

const takes: TakeItem[] = [
  { id: "t001", media: "image", file: "/media/film/x/a.png", missing: false, approved: true, outcome: "ok", review: { verdict: "pass", summary: "Looks right.", problems: [] } },
  { id: "t002", media: "image", file: "/media/film/x/b.png", missing: false, approved: false, outcome: "ok", review: { verdict: "fail", summary: "Wrong coat.", problems: ["coat is red"] } },
  { id: "t003", media: "image", file: null, missing: true, approved: false, outcome: "ok" },
  { id: "t004", media: "image", file: null, missing: false, approved: false, outcome: "failed", error: "comfy down" },
];

function grid(props: Partial<React.ComponentProps<typeof TakeGrid>> = {}) {
  const onApprove = vi.fn(async () => {});
  render(<TakeGrid title="Keyframes" takes={takes} approvedId="t001" onApprove={onApprove} {...props} />);
  return onApprove;
}

describe("TakeGrid", () => {
  it("marks only the approved take with the stale note", () => {
    grid({ staleNote: "prompt changed" });
    expect(screen.getAllByText("stale — prompt changed")).toHaveLength(1);
  });

  it("shows no stale note by default", () => {
    grid();
    expect(screen.queryByText(/^stale/)).toBeNull();
  });

  it("shows chips: approved, verdicts with details, missing and failed", async () => {
    grid();
    expect(screen.getByText("✓ approved")).toBeInTheDocument();
    expect(screen.getByText("pass")).toBeInTheDocument();
    expect(screen.getByText("fail")).toBeInTheDocument();
    expect(screen.getByText("missing")).toBeInTheDocument();
    expect(screen.getByText("failed")).toBeInTheDocument();
    expect(screen.getByText("comfy down")).toBeInTheDocument();
    expect(screen.getByText("coat is red")).toBeInTheDocument();
    // the already approved take has no Approve button
    expect(screen.getAllByRole("button", { name: "Approve" })).toHaveLength(1);
  });

  it("approves a take", async () => {
    const onApprove = grid();
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(onApprove).toHaveBeenCalledWith("t002", undefined);
  });

  it("uses the approve label", () => {
    grid({ approveLabel: "Pick" });
    expect(screen.getByRole("button", { name: "Pick" })).toBeInTheDocument();
  });

  it("offers Approve anyway on a forceable refusal and retries with force", async () => {
    const onApprove = vi.fn(async (_id: string, force?: boolean) => {
      if (!force) throw new ApiError(409, "review failed", true);
    });
    grid({ onApprove });
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("review failed")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Approve anyway" }));
    expect(onApprove).toHaveBeenLastCalledWith("t002", true);
    expect(screen.queryByText("review failed")).toBeNull();
  });

  it("shows only the message when the refusal cannot be forced", async () => {
    grid({ onApprove: vi.fn(async () => { throw new ApiError(409, "not allowed", false); }) });
    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("not allowed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve anyway" })).toBeNull();
  });

  it("moves focus with arrows, approves with A and rerolls with R", async () => {
    const onApprove = vi.fn(async () => {});
    const onReroll = vi.fn(async () => {});
    render(<TakeGrid title="Keyframes" takes={takes} approvedId="t001" onApprove={onApprove} onReroll={onReroll} />);
    const cards = screen.getAllByTestId("take");
    await userEvent.click(cards[0]);
    expect(cards[0]).toHaveFocus();
    await userEvent.keyboard("{ArrowRight}");
    expect(cards[1]).toHaveFocus();
    await userEvent.keyboard("a");
    expect(onApprove).toHaveBeenCalledWith("t002", undefined);
    await userEvent.keyboard("r");
    expect(onReroll).toHaveBeenCalledTimes(1);
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(cards[0]).toHaveFocus();
  });

  it("ignores A and R when no take in the section has focus", async () => {
    const onApprove = grid();
    await userEvent.keyboard("a");
    expect(onApprove).not.toHaveBeenCalled();
  });

  it("opens an image in a lightbox that Esc closes", async () => {
    grid();
    await userEvent.click(screen.getAllByRole("button", { name: /open t001/i })[0]);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
