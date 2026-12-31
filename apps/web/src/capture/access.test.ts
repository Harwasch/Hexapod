import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { guestOf } from "@/scene/guest";
import { useSettings } from "@/state/settings";
import { handheld, knownPlace, openPlace, readAccess, withoutKey } from "./access";

const restore = vi.hoisted(() => vi.fn<() => Promise<boolean>>());
vi.mock("@/scene/account", async (original) => ({ ...(await original<object>()), restore }));
/** The bearer calls go out with, however this browser came by it. */
const signIn = () => useSettings.getState().set({ writeToken: "mine" });

function storage() {
  const kept = new Map<string, string>();
  return {
    getItem: (k: string) => kept.get(k) ?? null,
    setItem: (k: string, v: string) => void kept.set(k, v),
  };
}

const reply = (status: number, body: unknown = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const server = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
const never = new AbortController().signal;

beforeEach(() => {
  restore.mockResolvedValue(false);
  localStorage.clear();
  sessionStorage.clear();
  history.replaceState(null, "", "/scan");
  vi.stubGlobal("fetch", server);
});
afterEach(() => {
  server.mockReset();
  restore.mockReset();
  vi.unstubAllGlobals();
  useSettings.getState().set({ writeToken: "" });
});

it("keeps a scanned key for its own place, across a reload without it", () => {
  const s = storage();
  expect(readAccess("#place/wo_pk_abc", s)).toEqual({ placeId: "place", key: "wo_pk_abc" });
  expect(readAccess("#place", s)).toEqual({ placeId: "place", key: "wo_pk_abc" });
  expect(readAccess("#other", s)).toEqual({ placeId: "other", key: null });
});

it("reads the key and leaves the app its code", () => {
  const access = readAccess("#place/wo_pk_abc/ABCD2345", storage());
  expect(access).toEqual({ placeId: "place", key: "wo_pk_abc" });
});

it("makes a visitor a place, remembers it, and keeps the key out of the address", async () => {
  const expiresAt = new Date(Date.now() + 86_400_000).toISOString();
  server.mockResolvedValue(reply(201, { placeId: "p1", key: "wo_pk_v", expiresAt }));
  expect(await openPlace(never)).toEqual({ placeId: "p1", key: "wo_pk_v" });
  const [url, init] = server.mock.calls[0]!;
  expect(url).toMatch(/\/guest-scans$/);
  expect(init?.headers).not.toHaveProperty("Authorization");
  expect(location.hash).toBe("#p1");
  // A reload comes back to it.
  expect(readAccess(location.hash, sessionStorage).key).toBe("wo_pk_v");
  expect(guestOf("p1")?.key).toBe("wo_pk_v");
});

it("gives someone with an account a place of their own", async () => {
  useSettings.getState().set({ writeToken: "mine" });
  server.mockResolvedValue(reply(201, { placeId: "p2" }));
  expect(await openPlace(never)).toEqual({ placeId: "p2", key: null });
  const [url, init] = server.mock.calls[0]!;
  expect(url).toMatch(/\/places\/pairing$/);
  expect(init?.headers).toMatchObject({ Authorization: "Bearer mine" });
  expect(guestOf("p2")).toBeNull();
});

it("picks up the sign-in before it opens someone's own place", async () => {
  restore.mockImplementation(() => {
    signIn();
    return Promise.resolve(true);
  });
  expect(await knownPlace({ placeId: "mine", key: null }, never)).toEqual({
    placeId: "mine",
    key: null,
  });
  expect(restore).toHaveBeenCalledOnce();
});

it("asks to sign in when nobody is, and says offline when that can't be known", async () => {
  const mine = { placeId: "mine", key: null };
  await expect(knownPlace(mine, never)).rejects.toThrow("token");
  restore.mockRejectedValue(Error("no answer"));
  await expect(knownPlace(mine, never)).rejects.toThrow("offline");
});

it("a code's key needs no sign-in, until the server refuses it", async () => {
  const coded = readAccess("#place/wo_pk_old", sessionStorage);
  expect(await knownPlace(coded, never)).toBe(coded);
  expect(restore).not.toHaveBeenCalled();
  // Nobody signed in: the key stays, and the page asks for a new code.
  await expect(withoutKey(coded, never)).rejects.toThrow("token");
  expect(readAccess("#place", sessionStorage).key).toBe("wo_pk_old");
  signIn();
  expect(await withoutKey(coded, never)).toEqual({ placeId: "place", key: null });
  expect(readAccess("#place", sessionStorage).key).toBeNull();
});

it.each([
  [404, "token"],
  [429, "token"],
  [503, "offline"],
])("visitors refused with %i are asked for: %s", async (status, kind) => {
  server.mockResolvedValue(reply(status));
  await expect(openPlace(never)).rejects.toThrow(kind);
});

it("a phone scans, a computer shows the code, a touch laptop is a computer", () => {
  const pointer = (coarse: boolean) => () => ({ matches: coarse });
  expect(handheld(pointer(true), 5)).toBe(true);
  expect(handheld(pointer(false), 0)).toBe(false);
  expect(handheld(pointer(false), 10)).toBe(false);
});
