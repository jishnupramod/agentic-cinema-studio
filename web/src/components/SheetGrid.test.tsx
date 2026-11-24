import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { SheetView } from "../types";
import { SheetGrid } from "./SheetGrid";

const sheet = (id: string, extra: Partial<SheetView> = {}): SheetView => ({
  id, file: `/media/film/f/${id}.png`, missing: false, outcome: "ok", error: null, approved: false, created: "c", ...extra,
});
const sheets = [sheet("s001"), sheet("s002", { approved: true }), sheet("s003")];
const pick = { status: "needs_you", take_id: "s003", reason: "hands differ", description_rewrite: "tall, grey coat" };

function setup(p: Record<string, unknown> | null = pick) {
  const onApprove = vi.fn().mockResolvedValue(undefined);
  const onDrawMore = vi.fn().mockResolvedValue(undefined);
  render(<SheetGrid sheets={sheets} pick={p} onApprove={onApprove} onDrawMore={onDrawMore} />);
  return { onApprove, onDrawMore };
}

describe("SheetGrid", () => {
  it("shows the brain's reason and rewrite, and marks the approved sheet", () => {
    setup();
    expect(screen.getByTestId("recommendation")).toHaveTextContent("needs you — hands differ");
    expect(screen.getByText("Suggested description: tall, grey coat")).toBeInTheDocument();
    expect(screen.getByText("✓ approved")).toBeInTheDocument();
    expect(screen.getByText("brain's pick")).toBeInTheDocument();
  });

  it("calls the recommended wording a recommendation", () => {
    setup({ status: "recommended", take_id: "s001", reason: "cleanest", description_rewrite: null });
    expect(screen.getByTestId("recommendation")).toHaveTextContent("recommended — cleanest");
    expect(screen.getByText("recommended", { selector: ".chip" })).toBeInTheDocument();
  });

  it("opens one sheet large on click and closes with Esc", async () => {
    setup(null);
    await userEvent.click(screen.getByRole("button", { name: "Open s001" }));
    expect(screen.getByRole("dialog", { name: "s001" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("compare picks two sheets and shows them side by side", async () => {
    setup(null);
    await userEvent.click(screen.getByRole("button", { name: "Compare" }));
    await userEvent.click(screen.getByRole("button", { name: "Open s001" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open s003" }));
    const dialog = screen.getByRole("dialog", { name: "s001 vs s003" });
    expect(within(dialog).getAllByRole("img")).toHaveLength(2);
  });

  it("approves a sheet and draws more", async () => {
    const { onApprove, onDrawMore } = setup(null);
    await userEvent.click(screen.getAllByRole("button", { name: "Approve" })[0]);
    expect(onApprove).toHaveBeenCalledWith("s001", undefined);
    await userEvent.click(screen.getByRole("button", { name: "Draw more" }));
    expect(onDrawMore).toHaveBeenCalled();
  });
});
