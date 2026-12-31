import { afterEach, expect, it, vi } from "vitest";
import { client, shared, receive } from "./api";
const session = vi.hoisted(() => ({ current: "first" }));
vi.mock("../scene/account", () => ({
  customerToken: () => session.current,
  accountReady: () => undefined,
}));
const send = vi.fn<typeof fetch>();
afterEach(() => {
  session.current = "first";
  vi.unstubAllGlobals();
  send.mockReset();
  history.replaceState(null, "", "/");
});
it.each(["invite", "link", "share"])("removes %s on receipt, even when invalid", (kind) => {
  const value = "a".repeat(43);
  history.replaceState(null, "", "/#" + kind + "/" + value);
  expect(receive()).toEqual({ kind, token: value });
  expect(location.hash).toBe("");
  expect(receive()).toBeNull();
  history.replaceState(null, "", "/#" + kind + "/bad");
  expect(receive()?.token).toBe("");
  expect(location.hash).toBe("");
});
it("leaves unrelated routes alone", () => {
  location.hash = "bridge/abc";
  expect(receive()).toBeNull();
  expect(location.hash).toBe("#bridge/abc");
});
it("pins organizations and refuses a changed session before sending", async () => {
  vi.stubGlobal("fetch", send.mockResolvedValue(Response.json([])));
  const api = client("first", "team");
  await api.members();
  expect(send).toHaveBeenCalledWith(
    "/api/v1/memberships",
    expect.objectContaining({
      headers: { "X-Organization": "team", Authorization: "Bearer first" },
      redirect: "error",
      cache: "no-store",
    }),
  );
  session.current = "second";
  await expect(api.remove("another")).rejects.toThrow();
  expect(send).toHaveBeenCalledTimes(1);
});
it("does not deliver a late response after sign-out", async () => {
  vi.stubGlobal(
    "fetch",
    send.mockImplementation(() => {
      session.current = "";
      return Promise.resolve(Response.json([]));
    }),
  );
  await expect(client("first", "team").members()).rejects.toThrow();
});
it("rejects mismatched organizations and stale activity rows", async () => {
  vi.stubGlobal(
    "fetch",
    send
      .mockResolvedValueOnce(Response.json({ organization: { id: "other" } }))
      .mockResolvedValueOnce(Response.json([{ accountId: "other" }])),
  );
  const api = client("first", "team");
  await expect(api.profile()).rejects.toThrow();
  await expect(api.activity("")).rejects.toThrow();
});
it("redeems once without cookies, then reads only the returned scene", async () => {
  const token = "x".repeat(43),
    sceneId = crypto.randomUUID();
  vi.stubGlobal(
    "fetch",
    send
      .mockResolvedValueOnce(Response.json({ bearer: "view", sceneId, expiresAt: "2099-01-01" }))
      .mockResolvedValueOnce(Response.json({ id: sceneId })),
  );
  const view = await shared(token);
  await view.scene();
  expect(send).toHaveBeenNthCalledWith(
    1,
    "/api/v1/shares/open",
    expect.objectContaining({
      headers: { "Content-Type": "application/json" },
      credentials: "omit",
      referrerPolicy: "no-referrer",
      redirect: "error",
      body: JSON.stringify({ token }),
    }),
  );
  expect(send).toHaveBeenNthCalledWith(
    2,
    "/api/v1/scenes/" + sceneId,
    expect.objectContaining({ headers: { Authorization: "Bearer view" }, credentials: "omit" }),
  );
});
it.each(["2000-01-01", "bad"])("does not use an expired grant %s", async (expiresAt) => {
  vi.stubGlobal(
    "fetch",
    send.mockResolvedValueOnce(
      Response.json({ sceneId: crypto.randomUUID(), bearer: "view", expiresAt }),
    ),
  );
  await expect(shared("x".repeat(43))).rejects.toThrow();
  expect(send).toHaveBeenCalledTimes(1);
});
it("clears the emailed invitation fragment before routing", () => {
  const value = "b".repeat(43);
  history.replaceState(null, "", "/#invite=" + value);
  expect(receive()).toEqual({ kind: "invite", token: value });
  expect(location.hash).toBe("");
});
it("rejects pending teams even if returned as the current profile", async () => {
  vi.stubGlobal(
    "fetch",
    send.mockResolvedValue(
      Response.json({ organization: { id: "lake", purgeAfter: "2099-01-01" } }),
    ),
  );
  await expect(client("first").profile()).rejects.toThrow();
});
it("opens a reusable link with a separate session on each visit", async () => {
  vi.stubGlobal(
    "fetch",
    send.mockImplementation(() =>
      Promise.resolve(
        Response.json({ sceneId: "garden", expiresAt: "2099-01-01", bearer: "session" }),
      ),
    ),
  );
  const token = "b".repeat(43);
  await shared(token);
  await shared(token);
  expect(send).toHaveBeenCalledTimes(2);
});
