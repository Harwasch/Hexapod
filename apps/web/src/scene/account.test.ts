import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = { token: "" };
const calls: string[] = [];

vi.mock("@neon/auth", () => ({
  createAuthClient: () => ({
    getSession: () => Promise.resolve({ data: { session: { token: session.token } } }),
    $fetch: (path: string) => {
      calls.push(path);
      return Promise.resolve({ error: null });
    },
    signOut: () => Promise.resolve(),
  }),
}));
vi.mock("@neon/auth/vanilla/adapters", () => ({ BetterAuthVanillaAdapter: () => ({}) }));

async function load() {
  vi.resetModules();
  vi.stubEnv("VITE_NEON_AUTH_URL", "https://auth.example/neondb/auth");
  return import("./account");
}

describe("customer sign-in", () => {
  let confirmed = false;
  beforeEach(() => {
    session.token = "eyJ.jwt.sig";
    confirmed = false;
    calls.length = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (init?.method === "POST") confirmed = true;
        return Promise.resolve(
          new Response(
            JSON.stringify({ ageConfirmed: confirmed || url.endsWith("/age"), minAge: 18 }),
          ),
        );
      }),
    );
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("holds a new account's session back until it confirms its age", async () => {
    const account = await load();
    await account.verifyCode("a@example.com", "123456");
    expect(calls).toEqual(["/sign-in/email-otp"]);
    expect(account.customerToken()).toBe("");
    expect(account.ageNeeded()).toBe(18);
    await account.confirmAge(true);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
    expect(account.ageNeeded()).toBe(0);
  });

  it("signs out a customer who says they are under age", async () => {
    const account = await load();
    await account.verifyCode("a@example.com", "123456");
    await account.confirmAge(false);
    expect(account.customerToken()).toBe("");
    expect(account.ageNeeded()).toBe(0);
  });

  it("restores a confirmed account straight to its token", async () => {
    confirmed = true;
    const account = await load();
    expect(await account.restore()).toBe(true);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
  });
});
