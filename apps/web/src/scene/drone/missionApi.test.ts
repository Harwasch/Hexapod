import { expect, it, vi, afterEach } from "vitest";
import { decode, sendAnswer } from "./missionApi";

const area = {
  id: "extra",
  source: "found" as const,
  name: "Barn",
  floor: 0.5,
  ceiling: 2,
  error: 0.25,
  outline: [
    [3, 3],
    [5, 3],
    [4, 4],
  ],
};
const now = Date.UTC(2026, 11, 30);
const question = {
  id: "q",
  target: "extra",
  batteryPercent: 3,
  expiresAt: new Date(now + 30_000).toISOString(),
};
const areas = {
  question,
  leg: 1,
  sequence: 34,
  mayFly: [{ ...area, id: "site" }],
  scan: [
    { ...area, id: "target" },
    { ...area, id: "complete" },
  ],
  done: ["complete"],
  avoid: [{ ...area, id: "road" }],
  found: [area],
};
const state = {
  now: new Date(now).toISOString(),
  areas,
  pictureVersion: 24,
  muted: false,
  phoneDecided: false,
};
const answer = { questionId: "q", shown: area, choice: "scan" as const, leg: 1 };
afterEach(() => {
  vi.unstubAllGlobals();
});
it("keeps all five roles and sends only the exact typed preview", async () => {
  const map = decode(state);
  expect(map.zones.map((z) => z.kind)).toEqual(["mayFly", "scan", "done", "found", "avoid"]);
  const fetch = vi
    .fn()
    .mockResolvedValue(Response.json({ won: true, phoneDecided: false, answer }));
  vi.stubGlobal("fetch", fetch);
  if (!map.offer) throw Error("Missing proposal");
  const receipt = await sendAnswer(
    "place",
    "scan",
    map.offer,
    "scan",
    new AbortController().signal,
  );
  expect(receipt).toEqual({ choice: "scan", phoneDecided: false });
  expect(fetch).toHaveBeenCalledWith(
    "/api/v1/scenes/place/mission/scan/answer",
    expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ leg: 1, questionId: "q", shown: area, choice: "scan" }),
    }),
  );
});
it("rejects an unbound target, mismatched receipt, invalid cost or untrusted time", () => {
  for (const bad of [
    { ...state, now: "?" },
    { ...state, pictureVersion: 0 },
    { ...state, answer: { ...answer, shown: { ...area, error: 0 } } },
    { ...state, areas: { ...areas, found: [] } },
    { ...state, areas: { ...areas, found: [area, area] } },
    { ...state, areas: { ...areas, question: { ...question, batteryPercent: NaN } } },
    { ...state, areas: { ...areas, question: { ...question, expiresAt: "never" } } },
  ])
    expect(() => decode(bad)).toThrow();
});
it("rejects a receipt for a different leg or outline", async () => {
  const { offer } = decode(state);
  if (!offer) throw Error("Missing proposal");
  for (const bad of [
    { ...answer, leg: 2 },
    { ...answer, shown: { ...area, error: 0.5 } },
  ]) {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(Response.json({ won: false, phoneDecided: false, answer: bad })),
    );
    await expect(
      sendAnswer("s", "d", offer, "scan", new AbortController().signal),
    ).rejects.toThrow();
  }
});
it.each([false, true])(
  "a losing tap uses the server's phoneDecided flag (%s)",
  async (phoneDecided) => {
    const { offer } = decode(state);
    if (!offer) throw Error("Missing proposal");
    const prior = { ...answer, choice: "notNow" };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(Response.json({ won: false, phoneDecided, answer: prior })),
    );
    expect(await sendAnswer("s", "d", offer, "scan", new AbortController().signal)).toEqual({
      choice: "notNow",
      phoneDecided,
    });
  },
);
