import { afterEach, describe, expect, it, vi } from "vitest";
import { hostedSignIn } from "./signIn";

const person = "person",
  org = "org";
function adapter() {
  return hostedSignIn(
    {
      person,
      org,
      restore: vi.fn().mockResolvedValue(person),
      reauthenticate: vi.fn().mockResolvedValue(person),
    },
    true,
  );
}
afterEach(() => vi.unstubAllGlobals());
describe("sign-in transport", () => {
  it("leaves the Neon client alone unless switched on", () => {
    const fetch = vi.fn();
    vi.stubGlobal("fetch", fetch);
    expect(
      hostedSignIn({ person, org, restore: vi.fn(), reauthenticate: vi.fn() }),
    ).toBeUndefined();
    expect(fetch).not.toHaveBeenCalled();
  });
  it("pins the person and tenant and refuses a malformed reply", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ person, org: "other", twoStep: false, passkeys: [], sessions: [] }),
      )
      .mockResolvedValueOnce(
        Response.json({
          person,
          org,
          twoStep: true,
          passkeys: [],
          sessions: [{ token: "invalid" }],
        }),
      );
    vi.stubGlobal("fetch", fetch);
    const service = adapter();
    await expect(service.security.read()).rejects.toThrow();
    await expect(service.security.read()).rejects.toThrow();
    expect(fetch).toHaveBeenCalledWith(
      "/auth/security",
      expect.objectContaining({
        headers: { "X-Person": person, "X-Organization": org, "Content-Type": "application/json" },
        redirect: "error",
      }),
    );
  });
  it("retries a challenge only for the same person", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ code: "FRESH_SIGN_IN" }, { status: 401 }));
    vi.stubGlobal("fetch", fetch);
    const service = hostedSignIn(
      { person, org, restore: vi.fn(), reauthenticate: () => Promise.resolve("other") },
      true,
    );
    await expect(service.security.change({ type: "disable" })).rejects.toThrow();
    expect(fetch).toHaveBeenCalledTimes(1);
  });
  it("checks age and restores the JWT after verification before resolving", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({}))
      .mockResolvedValueOnce(Response.json({ session: { token: "header.payload.signature" } }));
    const restore = vi.fn().mockResolvedValue(person);
    vi.stubGlobal("fetch", fetch);
    const service = hostedSignIn({ person, org, restore, reauthenticate: vi.fn() }, true);
    await service.challenge.verify("totp", "synthetic");
    expect(restore).toHaveBeenCalledWith("header.payload.signature");
  });
});

it("preserves the Neon client and route when the switch is absent or false", async () => {
  const post = vi.fn().mockResolvedValue({ data: {}, error: null });
  const create = vi.fn(() => ({ $fetch: post }));
  vi.doMock("@neon/auth", () => ({ createAuthClient: create }));
  vi.doMock("@neon/auth/vanilla/adapters", () => ({ BetterAuthVanillaAdapter: () => ({}) }));
  try {
    for (const flag of [undefined, "false"]) {
      vi.resetModules();
      vi.stubEnv("VITE_ORGANIZATIONS", "true");
      vi.stubEnv("VITE_AUTH_SELF_HOSTED", flag);
      vi.stubEnv("VITE_NEON_AUTH_URL", "/neon-auth");
      expect(
        hostedSignIn({ person, org, restore: vi.fn(), reauthenticate: vi.fn() }),
      ).toBeUndefined();
      const legacy = await import("../scene/account");
      await legacy.sendCode("login@example.com");
      expect(create).toHaveBeenLastCalledWith(location.origin + "/neon-auth", { adapter: {} });
      expect(post).toHaveBeenLastCalledWith("/email-otp/send-verification-otp", {
        method: "POST",
        body: { email: "login@example.com", type: "sign-in" },
      });
    }
    expect(post).toHaveBeenCalledTimes(2);
  } finally {
    vi.unstubAllEnvs();
    vi.doUnmock("@neon/auth");
    vi.doUnmock("@neon/auth/vanilla/adapters");
    vi.resetModules();
  }
});

it("requires both switches and withholds a session during the challenge", async () => {
  const restore = vi.fn();
  const context = { person, org, restore, reauthenticate: vi.fn() };
  try {
    vi.stubEnv("VITE_AUTH_SELF_HOSTED", "true");
    vi.stubEnv("VITE_ORGANIZATIONS", "false");
    expect(hostedSignIn(context)).toBeUndefined();
    vi.stubEnv("VITE_ORGANIZATIONS", "true");
    const auth = hostedSignIn(context);
    expect(auth).toBeDefined();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ twoFactorRedirect: true })));
    expect(await auth?.signIn("email-otp", { email: "test@example.com", otp: "fixture" })).toBe(
      "challenge",
    );
    expect(restore).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllEnvs();
  }
});

it("refuses an unexpected company redirect before navigation", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ url: "https://other.example.com/login" })),
  );
  await expect(adapter().company("work", "https://work.example.com")).rejects.toThrow();
});
