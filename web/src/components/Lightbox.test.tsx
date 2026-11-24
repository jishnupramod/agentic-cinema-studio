import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { Lightbox } from "./Lightbox";

describe("Lightbox", () => {
  it("judges pictures on a dark ink surround and closes", async () => {
    const onClose = vi.fn();
    render(<Lightbox images={[{ url: "/media/a.png", label: "i001" }]} onClose={onClose} />);
    const dialog = screen.getByRole("dialog", { name: "i001" });
    expect(dialog).toHaveClass("lightbox", "ink-surround");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalled();
  });
});
