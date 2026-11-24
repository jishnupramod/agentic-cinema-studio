import type { ReactNode } from "react";
import { useKeyboard } from "../hooks/useKeyboard";

/** The left list: one button per item, the selected one highlighted; ↑/↓ move the selection. */
export function ItemList<T extends { id: string }>({
  items, selectedId, onSelect, render,
}: {
  items: T[];
  selectedId: string | undefined;
  onSelect: (id: string) => void;
  render: (item: T) => ReactNode;
}) {
  const step = (by: number) => {
    if (items.length === 0) return;
    const at = items.findIndex((i) => i.id === selectedId);
    const next = at < 0 ? (by > 0 ? 0 : items.length - 1) : Math.max(0, Math.min(items.length - 1, at + by));
    onSelect(items[next].id);
  };
  useKeyboard({
    ArrowUp: { run: (e) => { e.preventDefault(); step(-1); }, label: "previous item" },
    ArrowDown: { run: (e) => { e.preventDefault(); step(1); }, label: "next item" },
  });
  return (
    <ul className="item-list">
      {items.map((item) => (
        <li key={item.id}>
          <button
            className={"item" + (item.id === selectedId ? " selected" : "")}
            aria-current={item.id === selectedId ? "true" : undefined}
            onClick={() => onSelect(item.id)}
          >
            {render(item)}
          </button>
        </li>
      ))}
    </ul>
  );
}
