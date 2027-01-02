import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Schema } from "@/account/access";

vi.mock("./account", () => ({ customerToken: () => "member", accountReady: () => undefined }));
vi.mock("@/account/choices", () => ({ consent: () => undefined }));
vi.mock("./RoomView", () => ({}));

const calls: [string, string | null][] = [];
const signal = new AbortController().signal;

async function tab(team = "team") {
  vi.resetModules();
  const selection = await import("@/account/selection");
  selection.choose({
    id: "member",
    homeOrganizationId: "home",
    organization: { id: team },
  } as Schema["MyProfile"]);
  return {
    ...selection,
    ...(await import("./api")),
    ...(await import("./prefetch")),
    ...(await import("./pairing")),
    ...(await import("@/capture/access")),
  };
}

beforeEach(() => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  calls.length = 0;
  vi.stubGlobal("fetch", (url: string, init: RequestInit) => {
    const team = new Headers(init.headers).get("X-Organization");
    const path = url.split("/api/v1/")[1]!;
    calls.push([path, team]);
    if (path === "people/me")
      return Promise.resolve(Response.json({ id: "member", organization: { id: team } }));
    const id = path.split("/")[1] ?? "";
    if (id === "missing" || (team && ["home", "second", "email"].includes(id) && id !== team))
      return Promise.resolve(new Response(null, { status: 404 }));
    return Promise.resolve(Response.json({ placeId: id, scene: { id }, elements: [] }));
  });
});
afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

test.each(["email", "home", "second"])("open %s from a team and return to the team", async (id) => {
  const page = await tab();
  await page.openSnapshot(id, signal);
  page.prefetchLod(id);
  await page.takeLod(id);
  await page.read(page.sceneBase(id) + "/events", signal);
  await page.pairing.renew(id);
  expect(page.accessHeaders({ placeId: id, key: null })).toEqual({
    Authorization: "Bearer member",
  });
  expect(page.sceneHeaders()).toEqual({ Authorization: "Bearer member" });
  await page.read(page.apiBase + "/scenes", signal);
  expect(page.selected()).toBe("team");
  page.setPlaceKey("");
  await page.openSnapshot("team", signal);
  expect(page.sceneHeaders()["X-Organization"]).toBe("team");
  expect(calls).toEqual([
    [`scenes/${id}/snapshot`, "team"],
    [`scenes/${id}/snapshot`, null],
    [`scenes/${id}/lod`, null],
    [`scenes/${id}/events`, null],
    [`places/${id}/pairing`, null],
    ["scenes", "team"],
    ["scenes/team/snapshot", "team"],
  ]);
});
test("a missing notification ends with one missing result", async () => {
  const page = await tab();
  page.prefetchPlace("missing");
  page.prefetchPlace("missing");
  expect(await page.openSnapshot("missing", signal).catch(page.failure)).toBe("missing");
  expect(calls).toEqual([
    ["scenes/missing/snapshot", "team"],
    ["scenes/missing/snapshot", null],
  ]);
});
test("a prefetched link and a second tab have independent place and list headers", async () => {
  const page = await tab();
  const other = await tab("second");
  page.prefetchPlace("second");
  await other.openSnapshot("second", signal);
  await page.openSnapshot("second", signal);
  await page.takeLod("second");
  expect(page.sceneHeaders()["X-Organization"]).toBeUndefined();
  expect(other.sceneHeaders()["X-Organization"]).toBe("second");
  expect(page.accountHeaders()["X-Organization"]).toBe("team");
  expect(calls.filter(([path]) => path.endsWith("/lod"))).toEqual([["scenes/second/lod", null]]);
});
test("a preview keeps its own scope while the list stays in the team", async () => {
  const page = await tab();
  const base = page.sceneBase("email");
  await page.read(base + "/sensors", signal);
  await page.read(base + "/snapshot", signal);
  await page.read(page.apiBase + "/scenes/active", signal);
  expect(page.sceneHeaders()["X-Organization"]).toBe("team");
  expect(calls).toEqual([
    ["scenes/email/sensors", "team"],
    ["scenes/email/sensors", null],
    ["scenes/email/snapshot", null],
    ["scenes/active", "team"],
  ]);
});
test("a camera opened directly resolves the place before uploading", async () => {
  const page = await tab();
  const access = await page.knownPlace({ placeId: "second", key: null }, signal);
  expect(page.accessHeaders(access)).toEqual({ Authorization: "Bearer member" });
  expect(page.selected()).toBe("team");
});
