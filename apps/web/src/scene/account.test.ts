import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = { token: "" };
const calls: string[] = [];
const failures = new Map<string, { message: string; code: string }>();

vi.mock("@neon/auth", () => ({
  createAuthClient: () => ({
    getSession: () => Promise.resolve({ data: { session: { token: session.token } } }),
    $fetch: (path: string) => {
      calls.push(path);
      const error = failures.get(path) ?? null;
      const data = path === "/sign-in/social" ? { url: "https://accounts.google.com/o" } : {};
      return Promise.resolve({ data: error ? null : data, error });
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
    failures.clear();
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

  it("tells an unverified password sign-in apart, then verifies by code", async () => {
    confirmed = true;
    failures.set("/sign-in/email", { message: "Email not verified", code: "EMAIL_NOT_VERIFIED" });
    const account = await load();
    await expect(account.signInPassword("a@example.com", "hunter22")).rejects.toMatchObject({
      code: "EMAIL_NOT_VERIFIED",
    });
    failures.clear();
    await account.sendVerification("a@example.com");
    await account.verifyEmail("a@example.com", "123456", "hunter22");
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
    expect(calls).toEqual([
      "/sign-in/email",
      "/email-otp/send-verification-otp",
      "/email-otp/verify-email",
    ]);
  });

  it("resets a password by code and signs in with the new one", async () => {
    confirmed = true;
    const account = await load();
    await account.requestReset("a@example.com");
    await account.resetPassword("a@example.com", "123456", "newpass22");
    expect(calls).toEqual([
      "/email-otp/request-password-reset",
      "/email-otp/reset-password",
      "/sign-in/email",
    ]);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
  });

  it("sends Google sign-in away and back to this page", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { href: "https://x.test/scene.html", assign });
    const account = await load();
    await account.signInGoogle();
    expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o");
  });
});
