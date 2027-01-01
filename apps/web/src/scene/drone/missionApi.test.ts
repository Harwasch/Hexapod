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

it("binds both directions to the opening's device timestamp", async () => {
  const opening = { ...question, opening: "door" as const, pictureMs: 555 };
  const board = { ...state, areas: { ...areas, question: opening } };
  const { offer } = decode(board);
  if (!offer) throw Error("Missing opening");
  for (const pictureMs of [undefined, -1, NaN]) {
    expect(() =>
      decode({ ...state, areas: { ...areas, question: { ...opening, pictureMs } } }),
    ).toThrow();
  }
  expect(() => decode({ ...board, answer })).toThrow();
  const post = vi
    .fn<typeof fetch>()
    .mockResolvedValue(
      Response.json({ answer: { ...answer, pictureMs: 556 }, won: true, phoneDecided: false }),
    );
  vi.stubGlobal("fetch", post);
  await expect(sendAnswer("a", "b", offer, "scan", new AbortController().signal)).rejects.toThrow();
  const body = post.mock.calls[0]![1]?.body;
  if (typeof body !== "string") throw Error("Missing JSON body");
  expect(JSON.parse(body)).toEqual({ ...answer, pictureMs: 555 });
});
