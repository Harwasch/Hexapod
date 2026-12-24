import { afterEach, expect, test, vi } from "vitest";
import { clock, kept, left, pairing, type Pairing } from "./pairing";

const value: Pairing = {
  placeId: "p1",
  name: "Kitchen",
  code: "ABCD-EFGH",
  link: "hex://pair?code=ABCDEFGH",
  expiresAt: "2026-12-22T12:10:00Z",
  qrSvg: "<svg></svg>",
};

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

test("a new place posts its name and keeps the code for the tab", async () => {
  const fetcher = vi.fn(() => Promise.resolve(Response.json(value, { status: 201 })));
  vi.stubGlobal("fetch", fetcher);
  expect(await pairing.create("Kitchen")).toEqual(value);
  const [path, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
  expect(path).toMatch(/\/api\/v1\/places\/pairing$/);
  expect(init.body).toBe(JSON.stringify({ name: "Kitchen" }));
  const now = Date.parse("2026-12-22T12:05:00Z");
  expect(kept("p1", now)).toEqual(value);
  expect(kept("p1", Date.parse(value.expiresAt))).toBeUndefined();
});

test("an operator place refuses a code", async () => {
  vi.stubGlobal("fetch", () => Promise.resolve(new Response(null, { status: 409 })));
  await expect(pairing.renew("p2")).rejects.toMatchObject({ status: 409 });
  expect(kept("p2")).toBeUndefined();
});

test("the countdown reads minutes and seconds", () => {
  expect(left(value, Date.parse("2026-12-22T12:08:55.5Z"))).toBe(64);
  expect(clock(64)).toBe("1:04");
  expect(clock(0)).toBe("0:00");
});

test("two views of one place share one code request", async () => {
  const fetcher = vi.fn(() => Promise.resolve(Response.json(value, { status: 201 })));
  vi.stubGlobal("fetch", fetcher);
  const seen: string[] = [];
  const listen = (event: Event) => seen.push((event as CustomEvent<Pairing>).detail.code);
  window.addEventListener("scene-paired", listen);
  const [a, b] = await Promise.all([pairing.renew("p1"), pairing.renew("p1")]);
  window.removeEventListener("scene-paired", listen);
  expect(a).toBe(b);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(seen).toEqual(["ABCD-EFGH"]);
});
