import { beforeEach, describe, expect, it } from "vitest";
import { advance, pickSpot, reset, robotRun, togglePlay } from "./robots";

describe("robot run store", () => {
  beforeEach(() => robotRun.getState().set({ phase: "idle", from: undefined, to: undefined }));

  it("takes a start, then a goal, then stops taking clicks", () => {
    expect(pickSpot([1, 0, 1])).toBe(false);
    robotRun.getState().set({ phase: "from" });
    expect(pickSpot([1, 0, 1], 0.5)).toBe(true);
    expect(robotRun.getState()).toMatchObject({ phase: "to", from: { at: [1, 0, 1], yaw: 0.5 } });
    expect(pickSpot([2, 0, -1])).toBe(true);
    expect(robotRun.getState()).toMatchObject({ phase: "idle", to: [2, 0, -1] });
    expect(pickSpot([3, 0, 0])).toBe(false);
  });
});

describe("playback", () => {
  const frames = Array.from({ length: 51 }, (_, i) => ({ t: i / 25, try: 0, bodies: [] }));
  beforeEach(() =>
    robotRun.getState().set({ frames, at: 0, playing: true, speed: 1, phase: "done" }),
  );
  const now = () => robotRun.getState();

  it("plays at the chosen speed, stops at the end, and starts over", () => {
    advance(1000);
    expect(now()).toMatchObject({ at: 25, playing: true });
    now().set({ speed: 4 });
    advance(1000);
    expect(now()).toMatchObject({ at: 50, playing: false });
    togglePlay();
    expect(now()).toMatchObject({ at: 0, playing: true });
  });

  it("holds still while paused, and goes on from there", () => {
    togglePlay();
    advance(1000);
    expect(now()).toMatchObject({ at: 0, playing: false });
    now().set({ at: 10 });
    togglePlay();
    expect(now()).toMatchObject({ at: 10, playing: true });
  });

  it("leaves nothing behind for the next place", () => {
    now().set({ from: { at: [1, 0, 1], yaw: 0 }, to: [2, 0, 2] });
    reset();
    expect(now()).toMatchObject({ phase: "idle", frames: [], misses: [], path: [] });
    expect([now().from, now().to, now().last, now().scene]).toEqual([
      undefined,
      undefined,
      undefined,
      undefined,
    ]);
  });
});
