import { afterEach, expect, test, vi } from "vitest";

const ready = vi.hoisted(() => vi.fn<() => Promise<unknown> | undefined>());
vi.mock("./account", () => ({ accountReady: ready, customerToken: () => "account" }));

import { claimGuest, guestOf, guestUsable, keepGuest } from "./guest";

const guest = { placeId: "p1", key: "wo_pk_v", until: Date.now() + 1e6 };
afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("only a clear no from the server gives up the key", async () => {
  const fetch = vi.fn<(url: string, init: RequestInit) => Promise<Response>>();
  vi.stubGlobal("fetch", fetch);
  for (const [status, usable] of [
    [200, true],
    [500, true],
    [429, true],
    [401, false],
    [403, false],
    [404, false],
  ] as const) {
    fetch.mockResolvedValueOnce(new Response("{}", { status }));
    expect(await guestUsable(guest)).toBe(usable);
  }
  fetch.mockRejectedValueOnce(new TypeError("offline"));
  expect(await guestUsable(guest)).toBe(true);
  // Asked with the scan's own key, never the account's.
  expect(fetch.mock.calls[0]![0]).toContain("/scenes/p1/snapshot");
  expect(fetch.mock.calls[0]![1].headers).toEqual({ Authorization: "Bearer wo_pk_v" });
});

test("a refused claim leaves the key where it was, a taken one removes it", async () => {
  const fetch = vi.fn<() => Promise<Response>>();
  vi.stubGlobal("fetch", fetch);
  keepGuest(guest);
  fetch.mockResolvedValueOnce(new Response("{}", { status: 401 }));
  await expect(claimGuest(guest)).rejects.toMatchObject({ status: 401 });
  expect(guestOf("p1")).toEqual(guest);
  fetch.mockResolvedValueOnce(new Response("{}", { status: 200 }));
  await claimGuest(guest);
  expect(guestOf("p1")).toBeNull();
  // An expired sign-in is renewed before it is used.
  expect(ready).toHaveBeenCalledTimes(2);
});
