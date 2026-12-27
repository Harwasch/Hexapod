import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = { token: "" };
const calls: string[] = [];
const callbacks: string[] = [];
const failures = new Map<string, { message: string; code: string }>();

vi.mock("@neon/auth", () => ({
  createAuthClient: () => ({
    getSession: () => Promise.resolve({ data: { session: { token: session.token } } }),
    $fetch: (path: string, init: { body: { callbackURL?: string } }) => {
      if (init.body.callbackURL) callbacks.push(init.body.callbackURL);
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
  let founder = false;
  const linked: string[] = [];
  beforeEach(() => {
    session.token = "eyJ.jwt.sig";
    confirmed = false;
    founder = false;
    linked.length = 0;
    localStorage.clear();
    calls.length = callbacks.length = 0;
    failures.clear();
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (url.endsWith("/founder")) {
          linked.push(init?.body as string);
          founder = confirmed = true;
        } else if (init?.method === "POST") confirmed = true;
        return Promise.resolve(
          new Response(
            JSON.stringify({
              ageConfirmed: confirmed || url.endsWith("/age"),
              minAge: 18,
              founder,
            }),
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

  async function withSavedKey(key: string) {
    const account = await load();
    // The module graph was reset: this is the store account.ts reads.
    const { useSettings } = await import("@/state/settings");
    useSettings.getState().set({ writeToken: key });
    return account;
  }

  it("offers a browser's saved key's places to a sign-in once, and links on yes", async () => {
    const account = await withSavedKey("operator");
    await account.verifyCode("a@example.com", "123456");
    expect(account.customerToken()).toBe("");
    expect(account.linkOffered()).toBe(true);
    await account.answerLink(true);
    expect(linked).toEqual([JSON.stringify({ operatorToken: "operator" })]);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
    expect(account.ageNeeded()).toBe(0);
    expect(account.ownsFounder()).toBe(true);
  });

  it("keeps a sign-in separate on no, asks its age, and does not ask again", async () => {
    const account = await withSavedKey("operator");
    await account.verifyCode("a@example.com", "123456");
    await account.answerLink(false);
    expect(account.linkOffered()).toBe(false);
    expect(account.ageNeeded()).toBe(18);
    await account.confirmAge(true);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
    expect(linked).toEqual([]);
    await account.signOut();
    await account.restore();
    expect(account.linkOffered()).toBe(false);
  });

  it("never offers to link a paired browser's narrow session", async () => {
    const account = await withSavedKey("hex_browser_x");
    await account.verifyCode("a@example.com", "123456");
    expect(account.linkOffered()).toBe(false);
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

  it("keeps the bridge fragment in this tab across Google sign-in", async () => {
    const original = location.href;
    const secret = "#bridge/" + "a".repeat(43);
    const start = new URL("/scene.html" + secret, original);
    const account = await load();
    vi.stubGlobal("location", { href: start.href, assign: vi.fn() });
    await account.signInGoogle();
    vi.unstubAllGlobals();
    expect(callbacks).toEqual([start.origin + "/scene.html?bridge-return=1"]);
    history.replaceState(null, "", callbacks[0]);
    account.resumeBridge();
    expect(location.hash).toBe(secret);
    expect(sessionStorage.getItem("bridge-return")).toBeNull();
    history.replaceState(null, "", original);
  });

  it("sends Google sign-in away and back to this page", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { href: "https://x.test/scene.html", assign });
    const account = await load();
    await account.signInGoogle();
    expect(assign).toHaveBeenCalledWith("https://accounts.google.com/o");
  });
});
