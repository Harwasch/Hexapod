import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { SceneError } from "../api";
import type { Flight } from "./flight";
import { watch, type Board } from "./watch";
import { readMission, sendAnswer, type Offer } from "./missionApi";

vi.mock("./missionApi", () => ({ readMission: vi.fn(), sendAnswer: vi.fn() }));
const zone = {
  id: "a",
  kind: "found" as const,
  name: "Barn",
  error: 0.1,
  outline: [
    [0, 0],
    [1, 0],
    [1, 1],
  ],
};
const offer: Offer = {
  id: "q",
  leg: 0,
  version: 1,
  shown: { ...zone, source: "found" },
  identity: "frozen",
  area: zone,
  cost: 6,
  expires: 5000,
};
const state = {
  phoneDecided: false,
  openings: [],
  now: 1,
  sequence: 1,
  zones: [zone],
  offer,
  leg: 0,
  answer: undefined,
};
const flight = {
  signal: () => "live",
  latest: { drone: { leg: 0, flight: "flying", tracking: "locked" } },
} as unknown as Flight;
let board: Board | undefined;
let stop: () => void;
const read = vi.mocked(readMission),
  send = vi.mocked(sendAnswer);
beforeEach(() => {
  vi.useFakeTimers();
  read.mockResolvedValue(state);
  board = undefined;
  stop = watch("place", "scan", flight, (b) => {
    board = b;
  });
});

it("marks waiting offline and clears the old door when a new battery starts", async () => {
  const drone = flight.latest!.drone;
  const waiting = {
    target: "a",
    opening: "door" as const,
    name: "Room 2",
    state: "waiting" as const,
  };
  try {
    read.mockResolvedValueOnce({ ...state, now: 1001, sequence: 80, openings: [waiting] });
    await vi.advanceTimersByTimeAsync(1100);
    expect(board?.passage).toEqual(waiting);
    read.mockRejectedValueOnce(Error("offline"));
    await vi.advanceTimersByTimeAsync(1050);
    expect(board?.status).toBe("Offline");
    drone.leg = 1;
    read.mockResolvedValue({ ...state, now: 5010, leg: 1, sequence: 0, offer: undefined });
    await vi.advanceTimersByTimeAsync(2100);
    expect(board?.passage).toBeUndefined();
    expect(board?.question).toBeUndefined();
    expect(board?.zones).toEqual(state.zones);
  } finally {
    drone.leg = 0;
  }
});
afterEach(() => {
  stop();
  vi.resetAllMocks();
  vi.useRealTimers();
});
it("binds the tap to the rendered offer and ignores a second click before a reply", async () => {
  await vi.advanceTimersByTimeAsync(1);
  const tap = board?.question?.answer;
  send.mockResolvedValue({ choice: "notNow", phoneDecided: true });
  tap?.("scan");
  tap?.("dontAsk");
  await vi.advanceTimersByTimeAsync(20);
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith("place", "scan", offer, "scan", expect.any(AbortSignal));
  expect(board?.receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
  expect(board?.question).toBeUndefined();
});
it("locks a changed outline with the same question ID, and ignores old click handlers", async () => {
  await vi.advanceTimersByTimeAsync(1);
  const tap = board?.question?.answer;
  read.mockResolvedValueOnce({ ...state, now: 1001, offer: { ...offer, identity: "replaced" } });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.question?.status).toBe("Stale");
  tap?.("scan");
  expect(send).not.toHaveBeenCalled();
  read.mockResolvedValueOnce({ ...state, now: 2001, offer: { ...offer, id: "other" } });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.question?.id).toBe("other");
  tap?.("scan");
  expect(send).not.toHaveBeenCalled();
});
it("does not queue an answer while offline or resurrect a phone decision", async () => {
  await vi.advanceTimersByTimeAsync(1);
  const tap = board?.question?.answer;
  read.mockRejectedValueOnce(Error("offline"));
  await vi.advanceTimersByTimeAsync(1050);
  expect(board?.question?.status).toBe("Offline");
  tap?.("scan");
  read.mockResolvedValueOnce({
    ...state,
    now: 3001,
    phoneDecided: true,
    offer: { ...offer, choice: "dontAsk" as const },
  });
  await vi.advanceTimersByTimeAsync(2000);
  expect(board?.receipt).toMatchObject({ choice: "dontAsk", phoneDecided: true });
  tap?.("scan");
  await vi.advanceTimersByTimeAsync(5000);
  expect(board?.receipt).toBeUndefined();
  expect(board?.question).toBeUndefined();
  expect(send).not.toHaveBeenCalled();
});
it.each([401, 403, 404])("clears the card after access is revoked (%s)", async (status) => {
  await vi.advanceTimersByTimeAsync(1);
  const tap = board?.question?.answer;
  read.mockRejectedValueOnce(new SceneError(status));
  await vi.advanceTimersByTimeAsync(3100);
  expect(board).toBeUndefined();
  tap?.("scan");
  expect(send).not.toHaveBeenCalled();
  expect(read).toHaveBeenCalledTimes(2);
});
it("waits for the write receipt if a poll beats it back", async () => {
  await vi.advanceTimersByTimeAsync(1);
  let finish: (() => void) | undefined;
  send.mockReturnValue(
    new Promise((resolve) => {
      finish = () => resolve({ choice: "scan", phoneDecided: false });
    }),
  );
  board?.question?.answer("scan");
  read.mockResolvedValueOnce({ ...state, now: 1001, offer: { ...offer, choice: "scan" as const } });
  await vi.advanceTimersByTimeAsync(1000);
  expect(board?.receipt).toBeUndefined();
  finish?.();
  await vi.advanceTimersByTimeAsync(10);
  expect(board?.receipt).toMatchObject({ choice: "scan", phoneDecided: false });
});
it("does not renew an earlier map or accept a stale click on a replacement battery", async () => {
  const current = flight.latest!.drone;
  await vi.advanceTimersByTimeAsync(1);
  const old = board?.question?.answer;
  read.mockResolvedValueOnce({ ...state, sequence: 0, now: 1001, offer: undefined });
  await vi.advanceTimersByTimeAsync(1050);
  expect(board?.question?.id).toBe("q");
  current.leg = 1;
  try {
    await vi.advanceTimersByTimeAsync(260);
    expect(board?.question?.status).toBe("Stale");
    read.mockResolvedValueOnce({
      ...state,
      leg: 1,
      now: 2001,
      offer: { ...offer, leg: 1, identity: "new" },
    });
    await vi.advanceTimersByTimeAsync(1000);
    expect(board?.question?.id).toBe("q");
    expect(board?.question?.status).toBeUndefined();
    old?.("scan");
    expect(send).not.toHaveBeenCalled();
  } finally {
    current.leg = 0;
  }
});

it("closes a withdrawn phone question without inferring how the owner answered", async () => {
  await vi.advanceTimersByTimeAsync(1);
  const staleTap = board?.question?.answer;
  read.mockResolvedValue({ ...state, now: 1001, sequence: 2, offer: undefined });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.status).toBe("Closed");
  expect(board?.receipt).toBeUndefined();
  expect(board?.question).toBeUndefined();
  staleTap?.("scan");
  expect(send).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(2500);
  expect(board?.status).toBeUndefined();
});
it("keeps a recorded phone decision when the next map no longer asks", async () => {
  await vi.advanceTimersByTimeAsync(1);
  read.mockResolvedValueOnce({
    ...state,
    now: 1001,
    sequence: 2,
    offer: undefined,
    phoneDecided: true,
    answer: { questionId: offer.id, choice: "notNow" as const, shown: offer.shown, leg: 0 },
  });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
  expect(board?.question).toBeUndefined();
});
it("keeps Sent through a disconnect and accepts a delayed outcome after closure", async () => {
  await vi.advanceTimersByTimeAsync(1);
  send.mockResolvedValue({ choice: "scan", phoneDecided: false });
  board?.question?.answer("scan");
  read.mockRejectedValue(Error("offline"));
  await vi.advanceTimersByTimeAsync(6500);
  expect(board?.receipt).toMatchObject({ choice: "scan", phoneDecided: false, status: "Offline" });
  read.mockResolvedValue({
    ...state,
    now: 8001,
    offer: undefined,
    phoneDecided: true,
    answer: { questionId: offer.id, choice: "notNow", shown: offer.shown, leg: 0 },
  });
  await vi.advanceTimersByTimeAsync(2200);
  expect(board?.receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
  expect(send).toHaveBeenCalledTimes(1);
});
it("a phone result wins even while a web receipt is in flight", async () => {
  await vi.advanceTimersByTimeAsync(1);
  let finish: (() => void) | undefined;
  send.mockReturnValue(
    new Promise((resolve) => {
      finish = () => resolve({ choice: "scan", phoneDecided: false });
    }),
  );
  board?.question?.answer("scan");
  read.mockResolvedValue({
    ...state,
    now: 1001,
    offer: { ...offer, choice: "notNow" },
    phoneDecided: true,
  });
  await vi.advanceTimersByTimeAsync(1050);
  expect(board?.receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
  finish?.();
  await vi.advanceTimersByTimeAsync(10);
  expect(board?.receipt).toMatchObject({ choice: "notNow", phoneDecided: true });
});
it("shows the outcome when a closed question's answer arrives separately", async () => {
  await vi.advanceTimersByTimeAsync(1);
  read.mockResolvedValueOnce({ ...state, now: 1001, offer: undefined });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.status).toBe("Closed");
  read.mockResolvedValueOnce({
    ...state,
    now: 2001,
    offer: undefined,
    phoneDecided: true,
    answer: { questionId: offer.id, choice: "scan", shown: offer.shown, leg: 0 },
  });
  await vi.advanceTimersByTimeAsync(1100);
  expect(board?.receipt).toMatchObject({ choice: "scan", phoneDecided: true });
});

it("never accepts a frame from another doorway and lists only outstanding yeses on landing", async () => {
  const drone = flight.latest!.drone;
  const door = { ...offer, opening: "door" as const, pictureMs: 900, id: "b" };
  flight.frames = [{ version: 1, deviceMs: 890, class: "keyframe", drone }] as Flight["frames"];
  const requested = {
    target: "a",
    opening: "door" as const,
    name: "Room 2",
    state: "waiting" as const,
  };
  try {
    read.mockResolvedValueOnce({ ...state, offer: door, now: 1100 });
    await vi.advanceTimersByTimeAsync(1150);
    expect(board?.question?.status).toBe("Picture unavailable");
    board?.question?.answer("scan");
    expect(send).not.toHaveBeenCalled();
    read.mockResolvedValueOnce({ ...state, offer: undefined, now: 2200, openings: [requested] });
    await vi.advanceTimersByTimeAsync(1100);
    expect(board?.passage).toEqual(requested);
    const refused = { ...requested, state: "cantFit" as const };
    read.mockResolvedValueOnce({
      ...state,
      offer: undefined,
      now: 3200,
      openings: [refused, { ...requested, target: "other", state: "entered" as const }],
    });
    await vi.advanceTimersByTimeAsync(1100);
    expect(board?.passage).toEqual(refused);
    expect(board?.leftOver).toBeUndefined();
    drone.flight = "grounded";
    await vi.advanceTimersByTimeAsync(260);
    expect(board?.leftOver).toEqual([refused]);
  } finally {
    drone.flight = "flying";
    flight.frames = [];
  }
});
