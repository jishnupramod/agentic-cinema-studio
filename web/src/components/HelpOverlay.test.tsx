import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { useKeyboard } from "../hooks/useKeyboard";
import { HelpOverlay } from "./HelpOverlay";

function Page() {
  useKeyboard({ ArrowLeft: { run: () => {}, label: "previous take" }, a: { run: () => {}, label: "approve" } });
  return <HelpOverlay />;
}

describe("HelpOverlay", () => {
  it("opens on ? with the page's bindings, closes on ? and Esc", async () => {
    render(<Page />);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.keyboard("?");
    const dialog = screen.getByRole("dialog", { name: "Keyboard shortcuts" });
    expect(dialog).toHaveTextContent("previous take");
    expect(dialog).toHaveTextContent("approve");
    expect(dialog).toHaveTextContent("←");
    expect(dialog).toHaveTextContent("⌘/Ctrl+Enter");
    expect(dialog).toHaveTextContent("cancel the open edit form");
    await userEvent.keyboard("?");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.keyboard("?");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
