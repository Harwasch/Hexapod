import { afterEach, expect, test, vi } from "vitest";
import { useSettings } from "@/state/settings";
import { apiBase } from "../api";
import { placeScene, readScenes, undoPlacement } from "./api";
import { poseBody } from "./pose";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("scenes, a hand pose and its undo go to the place routes with the exact bodies", async () => {
  vi.spyOn(useSettings, "getState").mockReturnValue({
    ...useSettings.getState(),
    writeToken: "t",
  });
  const batch = { batch: "b1", reason: "nudge", moves: [], merged: [] };
  const request = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json({ scenes: [], links: [], batches: [] }))
    .mockResolvedValueOnce(Response.json(batch))
    .mockResolvedValueOnce(Response.json({ ...batch, batch: "b2", reason: "undo" }))
    .mockResolvedValueOnce(new Response(null, { status: 409 }));
  vi.stubGlobal("fetch", request);
  const auth = { Authorization: "Bearer t" };
  await readScenes("p/1");
  expect(request).toHaveBeenLastCalledWith(apiBase + "/places/p%2F1/scenes", {
    signal: undefined,
    cache: "no-store",
    headers: auth,
  });
  const pose = poseBody({ x: 1, y: 0.5, z: -2, yaw: Math.PI / 2 });
  expect(await placeScene("p/1", "g1", pose)).toEqual(batch);
  expect(request).toHaveBeenLastCalledWith(apiBase + "/places/p%2F1/scenes/g1/pose", {
    method: "POST",
    headers: { ...auth, "Content-Type": "application/json" },
    body: JSON.stringify(pose),
  });
  expect(JSON.parse(request.mock.lastCall?.[1]?.body as string)).toEqual({
    mode: "set",
    x: 1,
    y: 0.5,
    z: -2,
    yawDeg: 90,
    uncertaintyM: 0.25,
    uncertaintyDeg: 5,
  });
  expect((await undoPlacement("p/1", "b1")).batch).toBe("b2");
  expect(request).toHaveBeenLastCalledWith(apiBase + "/places/p%2F1/placements/b1/undo", {
    method: "POST",
    headers: auth,
    body: undefined,
  });
  await expect(undoPlacement("p/1", "b1")).rejects.toMatchObject({ status: 409 });
});
