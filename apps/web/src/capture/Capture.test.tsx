import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { Capture } from "./Capture";
import { Stillness } from "./still";

const close = vi.fn();
const stop = vi.fn();
let still: Stillness;
vi.mock("./session", () => ({
  FPS: 10,
  joinPlace: () => Promise.resolve({ guest: false }),
  connect: () => Promise.resolve({ still, close, wantEstimates: vi.fn() }),
}));
vi.mock("./access", () => ({
  takeAccess: () => ({ placeId: crypto.randomUUID(), key: null }),
  handheld: () => false,
}));

afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(navigator, "mediaDevices");
  vi.clearAllMocks();
  vi.useRealTimers();
});

test.each([true, false])("ten minutes idle with a fixed camera = %s", async (fixed) => {
  vi.useFakeTimers();
  still = new Stillness(Date.now(), false);
  if (fixed) still.observe(Date.now(), [0, 0, 9.8], null);
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue();
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: {
      getUserMedia: () =>
        Promise.resolve({
          getVideoTracks: () => [{ readyState: "live", getSettings: () => ({}) }],
          getTracks: () => [{ stop }],
        }),
    },
  });
  await act(async () => {
    render(<Capture />);
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(screen.getByLabelText("Use this camera")).toBeEnabled();
  const advance = () => act(() => vi.advanceTimersByTime(600_000));
  await advance();
  if (fixed) {
    expect(close).not.toHaveBeenCalled();
    expect(stop).not.toHaveBeenCalled();
    still.observe(Date.now(), [0, 0, 9.8], [20, 0, 0]);
    await advance();
  }
  expect(close).toHaveBeenCalledOnce();
  expect(stop).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("Continue")).toBeVisible();
});
