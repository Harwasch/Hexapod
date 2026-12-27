import { expect, test, vi } from "vitest";
import { watchStarts } from "./follow";

test("a visible list discovers an admission before room presence and stops on abort", async () => {
  vi.useFakeTimers();
  const read = vi
    .fn()
    .mockResolvedValueOnce([])
    .mockResolvedValue([["room", "scan"]]);
  const open = vi.fn();
  const control = new AbortController();
  try {
    watchStarts(control.signal, read, open);
    await vi.advanceTimersByTimeAsync(450);
    expect(open).toHaveBeenCalledWith("room");
    await vi.advanceTimersByTimeAsync(450);
    expect(open).toHaveBeenCalledTimes(1);
    control.abort();
    const count = read.mock.calls.length;
    await vi.advanceTimersByTimeAsync(1000);
    expect(read).toHaveBeenCalledTimes(count);
  } finally {
    vi.useRealTimers();
  }
});
