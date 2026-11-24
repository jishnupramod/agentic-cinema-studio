import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ItemList } from "./ItemList";

const items = [{ id: "a" }, { id: "b" }];
const list = (onSelect: (id: string) => void) => (
  <>
    <ItemList items={items} selectedId="a" onSelect={onSelect} render={(i) => i.id} />
    <video aria-label="player" tabIndex={0} />
  </>
);

describe("ItemList keyboard", () => {
  it("ArrowDown selects the next item", () => {
    const onSelect = vi.fn();
    render(list(onSelect));
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(onSelect).toHaveBeenCalledWith("b");
  });

  it("arrow keys in a focused player do not switch items", () => {
    const onSelect = vi.fn();
    render(list(onSelect));
    screen.getByLabelText("player").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    expect(onSelect).not.toHaveBeenCalled();
  });
});
