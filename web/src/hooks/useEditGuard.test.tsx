import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEditGuard } from "./useEditGuard";

afterEach(() => vi.restoreAllMocks());

describe("useEditGuard", () => {
  it("runs go when clean without asking", () => {
    const confirm = vi.spyOn(window, "confirm");
    const { result } = renderHook(() => useEditGuard());
    const go = vi.fn();
    act(() => result.current.guard(go));
    expect(go).toHaveBeenCalled();
    expect(confirm).not.toHaveBeenCalled();
  });

  it("asks when dirty and honours the answer", () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const { result } = renderHook(() => useEditGuard());
    act(() => result.current.setDirty(true));
    const go = vi.fn();
    act(() => result.current.guard(go));
    expect(go).not.toHaveBeenCalled();
    act(() => result.current.guard(go));
    expect(go).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledWith("Discard your changes?");
  });

  it("listens for beforeunload only while dirty", () => {
    const add = vi.spyOn(window, "addEventListener");
    const remove = vi.spyOn(window, "removeEventListener");
    const { result } = renderHook(() => useEditGuard());
    expect(add).not.toHaveBeenCalledWith("beforeunload", expect.anything());
    act(() => result.current.setDirty(true));
    expect(add).toHaveBeenCalledWith("beforeunload", expect.anything());
    act(() => result.current.setDirty(false));
    expect(remove).toHaveBeenCalledWith("beforeunload", expect.anything());
  });
});
