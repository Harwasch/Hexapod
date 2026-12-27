import { beforeEach, describe, expect, it } from "vitest";
import { pickSpot, robotRun } from "./robots";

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
