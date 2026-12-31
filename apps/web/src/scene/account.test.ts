import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = { token: "" };
let incomplete = false;
let empty = false;
const calls: string[] = [];
const callbacks: string[] = [];
const failures = new Map<string, { message: string; code: string; status?: number }>();
/** What @neon/auth 0.10 does with an HTTP failure: throws, under a code of its own, with the
 * service's answer as `error`. */
const fail = (error: object) =>
  Promise.reject(Object.assign(Error("failed"), { code: "bad_request", error }));
let reads = 0;

vi.mock("@neon/auth", () => ({
  createAuthClient: () => ({
    getSession: () => {
      reads++;
      if (empty) return Promise.resolve({ data: { session: null, user: null }, error: null });
      if (incomplete) return Promise.resolve({ data: {}, error: null });
      const error = failures.get("/get-session");
      if (error) return fail(error);
      const user = { email: "a@example.com" };
      return Promise.resolve({ data: session.token ? { session: { ...session }, user } : null });
    },
    $fetch: (path: string, init: { body: { callbackURL?: string } }) => {
      if (init.body.callbackURL) callbacks.push(init.body.callbackURL);
      calls.push(path);
      const error = failures.get(path);
      if (error) return fail(error);
      const data = path === "/sign-in/social" ? { url: "https://accounts.google.com/o" } : {};
      return Promise.resolve({ data, error: null });
    },
    signOut: () => {
      const error = failures.get("/sign-out");
      return error ? fail(error) : Promise.resolve({ data: { success: true }, error: null });
    },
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
    reads = 0;
    incomplete = empty = false;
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

  it("can still take over the places after a no", async () => {
    confirmed = true;
    const account = await withSavedKey("operator");
    await account.verifyCode("a@example.com", "123456");
    await account.answerLink(false);
    expect(account.linkPossible()).toBe(true);
    await account.linkExisting();
    expect(linked).toEqual([JSON.stringify({ operatorToken: "operator" })]);
    expect(account.linkPossible()).toBe(false);
    expect(account.ownsFounder()).toBe(true);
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

  it("names why a step failed, by the service's own code", async () => {
    failures.set("/sign-in/email-otp", {
      message: "Invalid OTP",
      code: "INVALID_OTP",
      status: 400,
    });
    const account = await load();
    await expect(account.verifyCode("a@example.com", "000000")).rejects.toMatchObject({
      code: "INVALID_OTP",
      status: 400,
    });
  });

  it("does not spend a code twice when the account couldn't be read", async () => {
    confirmed = true;
    const account = await load();
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError());
    await expect(account.verifyCode("a@example.com", "123456")).rejects.toThrow();
    await account.verifyCode("a@example.com", "123456");
    expect(calls).toEqual(["/sign-in/email-otp"]);
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
  });

  describe("renewal", () => {
    const jwt = (minutes: number, sig: string) => {
      const iat = Math.floor(Date.now() / 1000);
      return ["e30", btoa(JSON.stringify({ iat, exp: iat + minutes * 60 })), sig].join(".");
    };
    beforeEach(() => {
      vi.useFakeTimers();
      confirmed = true;
    });
    afterEach(() => vi.useRealTimers());

    it("swaps the bearer before it expires", async () => {
      const account = await load();
      session.token = jwt(15, "first");
      await account.restore();
      await vi.advanceTimersByTimeAsync(12 * 60_000);
      expect(reads).toBe(1);
      session.token = jwt(15, "second");
      await vi.advanceTimersByTimeAsync(2 * 60_000);
      expect(account.customerToken()).toBe(session.token);
      expect(reads).toBe(2);
    });

    it("renews an expired bearer before the next request, once", async () => {
      const account = await load();
      session.token = jwt(15, "first");
      await account.restore();
      // A phone's background tab: the clock moves and no timer runs.
      vi.setSystemTime(Date.now() + 60 * 60_000);
      session.token = jwt(15, "second");
      await Promise.all([account.accountReady(), account.accountReady()]);
      expect(account.customerToken()).toBe(session.token);
      expect(reads).toBe(2);
    });

    it.each(["offline", "incomplete", "unavailable", "ended", "empty", "unauthorized"])(
      "only a definite no-session answer clears the cards (%s)",
      async (kind) => {
        const drop = vi.fn(() => Promise.resolve(true));
        vi.stubGlobal("caches", { delete: drop });
        const account = await load();
        const first = (session.token = jwt(15, "first"));
        await account.restore();
        if (kind === "ended") session.token = "";
        else if (kind === "incomplete") incomplete = true;
        else if (kind === "empty") empty = true;
        else
          failures.set("/get-session", {
            message: "failed",
            code: "",
            status: kind === "offline" ? 0 : kind === "unauthorized" ? 401 : 503,
          });
        await vi.advanceTimersByTimeAsync(13 * 60_000);
        const ended = ["ended", "empty", "unauthorized"].includes(kind);
        expect(account.customerToken()).toBe(ended ? "" : first);
        expect(account.accountEmail()).toBe(ended ? "" : "a@example.com");
        expect(drop).toHaveBeenCalledTimes(ended ? 1 : 0);
      },
    );
    it("stays signed in through a failed renewal and tries again", async () => {
      const account = await load();
      const first = (session.token = jwt(15, "first"));
      await account.restore();
      failures.set("/get-session", { message: "down", code: "", status: 502 });
      await vi.advanceTimersByTimeAsync(13.1 * 60_000);
      expect(account.customerToken()).toBe(first);
      failures.clear();
      session.token = jwt(15, "second");
      await vi.advanceTimersByTimeAsync(31_000);
      expect(account.customerToken()).toBe(session.token);
    });
  });

  it("rejects, still signed in, when signing out didn't reach the service", async () => {
    confirmed = true;
    const account = await load();
    await account.restore();
    failures.set("/sign-out", { message: "down", code: "", status: 502 });
    await expect(account.signOut()).rejects.toMatchObject({ status: 502 });
    expect(account.customerToken()).toBe("eyJ.jwt.sig");
    failures.clear();
    await account.signOut();
    expect(account.customerToken()).toBe("");
    expect(account.accountEmail()).toBe("");
  });

  it("says the question can't be answered once the session has ended", async () => {
    const account = await load();
    await account.verifyCode("a@example.com", "123456");
    session.token = "";
    await account.restore();
    await expect(account.confirmAge(true)).rejects.toMatchObject({ status: 401 });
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

describe("Google return", () => {
  const original = location.href;
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    sessionStorage.clear();
    history.replaceState(null, "", original);
  });
  async function trip(selfHosted: boolean, fragment: string) {
    vi.stubEnv("VITE_ORGANIZATIONS", "true");
    vi.stubEnv("VITE_AUTH_SELF_HOSTED", String(selfHosted));
    history.replaceState(null, "", "/scene.html#" + fragment);
    const account = await load();
    const runtime = await import("../account/runtime");
    const assign = vi.fn();
    const url = new URL(location.href);
    callbacks.length = 0;
    vi.stubGlobal("location", { origin: url.origin, href: url.href, hash: url.hash, assign });
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        if (typeof init.body !== "string") throw Error();
        callbacks.push((JSON.parse(init.body) as { callbackURL: string }).callbackURL);
        return Promise.resolve(Response.json({ url: "https://accounts.google.com/" }));
      }),
    );
    await account.signInGoogle();
    vi.unstubAllGlobals();
    expect(assign).toHaveBeenCalledOnce();
    expect(callbacks).toHaveLength(1);
    expect(callbacks[0]).not.toContain(fragment.split("=").at(-1));
    history.replaceState(null, "", callbacks[0]);
    vi.resetModules();
    return runtime;
  }
  it.each([false, true])("restores a pending invitation once, self-hosted %s", async (hosted) => {
    const token = "z".repeat(43);
    await trip(hosted, "invite=" + token);
    const back = await import("../account/runtime");
    expect(back.current()).toMatchObject({ kind: "invite", token });
    expect(location.hash).toBe("");
    expect(sessionStorage.length).toBe(0);
    vi.resetModules();
    expect((await import("../account/runtime")).current()).toBeNull();
  });
  it.each([false, true])("opens the emailed place after return, self-hosted %s", async (hosted) => {
    const place = crypto.randomUUID();
    await trip(hosted, place);
    await import("../account/runtime");
    expect(location.hash).toBe("#" + place);
    expect(sessionStorage.length).toBe(0);
  });
  it("restores the invitation when the self-hosted service returns a challenge", async () => {
    const token = "z".repeat(43);
    await trip(true, "invite=" + token);
    history.replaceState(null, "", "/scene.html");
    const back = await import("../account/runtime");
    expect(back.current()).toBeNull();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ required: true })));
    expect(await back.runtime.services.security!.challenge()).toBe(true);
    expect(back.current()).toMatchObject({ kind: "invite", token });
    expect(sessionStorage.length).toBe(0);
  });
  it.each(["closed", "expired"])("discards the %s invitation", async (reason) => {
    const old = await trip(false, "invite=" + "z".repeat(43));
    expect(sessionStorage.length).toBe(1);
    if (reason === "closed") old.discard();
    else vi.spyOn(Date, "now").mockReturnValue(Date.now() + 15 * 60_000);
    expect((await import("../account/runtime")).current()).toBeNull();
    expect(sessionStorage.length).toBe(0);
  });
});
