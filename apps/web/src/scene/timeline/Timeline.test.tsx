import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import type { join, Sensor } from "../room";
import { memory, type Snapshot } from "../store";
import { Timeline } from "./Timeline";

afterEach(() => {
  localStorage.removeItem("twin.timeline.v1");
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function recording(hidden: string[] = []) {
  vi.useFakeTimers();
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response(null, { status: 404 }))),
  );
  localStorage.setItem("twin.timeline.v1", JSON.stringify(hidden));
  const state = memory();
  const start = Date.now() - 60_000;
  const scans = [
    { id: "visit", sensorId: "sensor", startedAt: new Date(start).toISOString(), stoppedAt: null },
  ] as NonNullable<Snapshot["scans"]>;
  state.store.setState({ start, scans });
  const session = { state, seek: vi.fn(() => Promise.resolve()) } as unknown as ReturnType<
    typeof join
  >;
  const phone = {
    id: "sensor",
    deviceId: "old-phone",
    name: "Phone 1",
    kind: "phone",
    color: 0xffb400,
  } as Sensor;
  await act(async () => {
    render(
      <Timeline
        session={session}
        place="room"
        sensors={[phone]}
        live
        open
        setOpen={vi.fn()}
        suspended={false}
        onCursor={vi.fn()}
        onDeleted={vi.fn()}
      />,
    );
    await vi.advanceTimersByTimeAsync(0);
  });
  const slider = screen.getByRole("slider", { name: "Time" });
  return { slider, track: slider.parentElement! };
}

test("a zoom at the live edge follows the recording until panned away", async () => {
  const { track, slider } = await recording();
  fireEvent.wheel(track, { clientX: track.clientWidth || 1, deltaY: -400 });
  const length = Number(track.dataset.end) - Number(track.dataset.start);
  expect(length).toBeLessThan(60_000);
  await act(() => vi.advanceTimersByTimeAsync(1500));
  expect(track.dataset.end).toBe(slider.getAttribute("max"));
  expect(Number(track.dataset.end) - Number(track.dataset.start)).toBe(length);
  expect(screen.queryByRole("button", { name: /Return to/ })).toBeNull();
  fireEvent.wheel(track, { deltaX: -100 });
  const end = track.dataset.end;
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(track.dataset.end).toBe(end);
  expect(screen.getByRole("button", { name: /Return to/ })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /Return to/ }));
  await act(() => vi.advanceTimersByTimeAsync(500));
  expect(track.dataset.end).toBe(slider.getAttribute("max"));
});

test("a past cursor freezes a window that followed the live edge", async () => {
  const { track, slider } = await recording();
  fireEvent.wheel(track, { clientX: track.clientWidth || 1, deltaY: -400 });
  await act(() => vi.advanceTimersByTimeAsync(1000));
  const end = track.dataset.end;
  fireEvent.change(slider, { target: { value: String(Number(end) - 500) } });
  await act(() => vi.advanceTimersByTimeAsync(1000));
  expect(track.dataset.end).toBe(end);
});

test.each([
  ["old-phone", "1"],
  ["scans", "0"],
])("only Scans can hide a phone's recording (%s)", async (id, count) => {
  const { track } = await recording([id]);
  expect(track.dataset.spans).toBe(count);
});
