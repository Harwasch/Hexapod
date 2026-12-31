import { afterEach, expect, it, vi } from "vitest";

vi.mock("@neon/auth", () => ({
  createAuthClient: () => ({
    getSession: () => Promise.resolve({ data: { session: { token: "current" }, user: {} } }),
    signOut: () => Promise.resolve({ data: { success: true } }),
  }),
}));
vi.mock("@neon/auth/vanilla/adapters", () => ({ BetterAuthVanillaAdapter: () => ({}) }));
afterEach(() => {
  sessionStorage.clear();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

it("restores a tab's membership only for its person and clears it on sign-out or departure", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_NEON_AUTH_URL", "/auth");
  let member = true;
  let person = "one";
  const save = () =>
    sessionStorage.setItem("organization", JSON.stringify({ person: "one", id: "team" }));
  const load = async () => {
    vi.resetModules();
    const account = await import("./account");
    const api = await import("./api");
    await account.restore();
    return { ...account, ...api };
  };
  vi.stubGlobal("fetch", (path: string, init?: RequestInit) => {
    const selected = new Headers(init?.headers).get("X-Organization");
    if (path.endsWith("/me") && !path.endsWith("/people/me"))
      return Response.json({ ageConfirmed: true });
    if (selected && !member) return new Response(null, { status: 404 });
    return Response.json({
      id: person,
      homeOrganizationId: "home",
      organization: { id: selected ?? "home" },
    });
  });
  save();
  const first = await load();
  expect(first.accountHeaders()["X-Organization"]).toBe("team");
  person = "two";
  const second = await load();
  expect(second.accountHeaders()["X-Organization"]).toBeUndefined();
  expect(first.accountHeaders()["X-Organization"]).toBe("team");
  person = "one";
  save();
  const again = await load();
  await again.signOut();
  expect(sessionStorage.getItem("organization")).toBeNull();
  save();
  member = false;
  expect((await load()).accountHeaders()["X-Organization"]).toBeUndefined();
  expect(sessionStorage.getItem("organization")).toBeNull();
});

it("keeps a pending membership check from restoring a signed-out session", async () => {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_NEON_AUTH_URL", "/auth");
  vi.resetModules();
  const account = await import("./account");
  const api = await import("./api");
  sessionStorage.setItem("organization", JSON.stringify({ person: "one", id: "team" }));
  let release: () => void = () => undefined;
  const pause = new Promise<void>((resolve) => {
    release = resolve;
  });
  let checking = false;
  vi.stubGlobal("fetch", async (path: string, init?: RequestInit) => {
    if (!path.endsWith("/people/me")) return Response.json({ ageConfirmed: true });
    const selected = new Headers(init?.headers).get("X-Organization");
    if (selected) {
      checking = true;
      await pause;
    }
    return Response.json({
      id: "one",
      homeOrganizationId: "home",
      organization: { id: selected ?? "home" },
    });
  });
  const pending = account.restore();
  await vi.waitFor(() => expect(checking).toBe(true));
  await account.signOut();
  release();
  await pending;
  expect(api.accountHeaders()).toEqual({});
});
