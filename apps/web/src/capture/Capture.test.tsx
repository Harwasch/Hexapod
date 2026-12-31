import { act, fireEvent, render, screen } from "@testing-library/react";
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
  knownPlace: (access: object) => Promise.resolve(access),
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
  expect(screen.getByLabelText("Record")).toBeEnabled();
  expect(screen.getByLabelText("Record")).toHaveTextContent("Record");
  expect(screen.getByText("00:00")).toBeVisible();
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

test("inside another app with no camera, the page offers its link", async () => {
  still = new Stillness(Date.now(), false);
  const writeText = vi.fn(() => Promise.resolve());
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  render(<Capture />);
  fireEvent.click(await screen.findByRole("button", { name: "Copy link" }));
  expect(await screen.findByRole("button", { name: "Link copied" })).toBeVisible();
  expect(writeText).toHaveBeenCalledWith(expect.stringMatching(/\/scan#[0-9a-f-]{36}$/));
  // Nowhere to paste from: the link is on the page instead.
  Reflect.deleteProperty(navigator, "clipboard");
  fireEvent.click(screen.getByRole("button", { name: "Link copied" }));
  expect(await screen.findByLabelText("Link")).toHaveValue(
    (writeText.mock.calls as unknown as string[][])[0]?.[0],
  );
});
