import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { activeBindings, useKeyboard } from "./useKeyboard";

function Probe({ run, enabled = true }: { run: () => void; enabled?: boolean }) {
  useKeyboard({ a: { run, label: "approve" } }, enabled);
  return <input aria-label="field" />;
}

describe("useKeyboard", () => {
  it("runs a binding on its key and lists it while active", async () => {
    const run = vi.fn();
    const { unmount } = render(<Probe run={run} />);
    await userEvent.keyboard("a");
    expect(run).toHaveBeenCalledTimes(1);
    expect(activeBindings()).toEqual({ a: "approve" });
    unmount();
    expect(activeBindings()).toEqual({});
    await userEvent.keyboard("a");
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("ignores keys typed in inputs and keys with modifiers", async () => {
    const run = vi.fn();
    render(<Probe run={run} />);
    await userEvent.click(screen.getByLabelText("field"));
    await userEvent.keyboard("a");
    (document.activeElement as HTMLElement).blur();
    await userEvent.keyboard("{Control>}a{/Control}");
    expect(run).not.toHaveBeenCalled();
  });

  it("does nothing and lists nothing while disabled", async () => {
    const run = vi.fn();
    render(<Probe run={run} enabled={false} />);
    await userEvent.keyboard("a");
    expect(run).not.toHaveBeenCalled();
    expect(activeBindings()).toEqual({});
  });
});

describe("useKeyboard and media players", () => {
  it("ignores keys pressed in a focused video or audio element", () => {
    const run = vi.fn();
    render(<><Probe run={run} /><video aria-label="v" tabIndex={0} /><audio aria-label="a" /></>);
    const video = screen.getByLabelText("v");
    video.focus();
    video.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    screen.getByLabelText("a").dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    expect(run).not.toHaveBeenCalled();
  });

  it("ignores events something else already handled", () => {
    const run = vi.fn();
    render(<Probe run={run} />);
    const e = new KeyboardEvent("keydown", { key: "a", bubbles: true, cancelable: true });
    e.preventDefault();
    document.body.dispatchEvent(e);
    expect(run).not.toHaveBeenCalled();
  });
});
