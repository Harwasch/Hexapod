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
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});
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
  vi.stubEnv("VITE_SSO", "true");
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ url: "https://other.example.com/login" })),
  );
  await expect(adapter().company("work", "https://work.example.com")).rejects.toThrow();
});

it("pins identity and accepts only the expected session and response shapes", async () => {
  const state = { person, org, twoStep: true, sessions: [], passkeys: [] };
  for (const obj of [
    { ...state, person: "other" },
    { ...state, twoStep: "false" },
    { ...state, sessions: [{ id: "other", name: "other", current: false, token: "fixture" }] },
    { ...state, passkeys: [{ id: "", name: "key", removable: true }] },
    { ...state, passkeys: [{ id: "key", name: "key", removable: "true" }] },
    { ...state, policy: { requireTwoStep: false, requireCompany: false, recoveryReady: "true" } },
    { ...state, sessions: "invalid" },
  ]) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(obj)));
    await expect(adapter().security.read()).rejects.toThrow();
  }
  const restore = vi.fn().mockResolvedValue("other");
  const service = hostedSignIn({ person, org, restore, reauthenticate: vi.fn() }, true);
  for (const value of ["opaque", "one.two.three"]) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ session: { token: value } })));
    await expect(service.restore()).rejects.toThrow();
  }
  expect(restore).toHaveBeenCalledTimes(1);
});

it("sends one same-origin retry only for the scoped freshness challenge", async () => {
  for (const [status, code, expected] of [
    [401, "FRESH_SIGN_IN", 1],
    [403, "FRESH_SIGN_IN", 0],
    [401, "OTHER", 0],
  ] as const) {
    const reauthenticate = vi.fn().mockResolvedValue(person);
    const service = hostedSignIn({ person, org, restore: vi.fn(), reauthenticate }, true);
    let tries = 0;
    const fetch = vi.fn().mockImplementation(() => {
      if (++tries > 3) throw Error("retry");
      return Response.json({ code }, { status });
    });
    vi.stubGlobal("fetch", fetch);
    await expect(service.security.read()).rejects.toThrow();
    expect(reauthenticate).toHaveBeenCalledTimes(expected);
    expect(fetch).toHaveBeenCalledTimes(expected + 1);
    expect(fetch).toHaveBeenCalledWith(
      "/auth/security",
      expect.objectContaining({ credentials: "same-origin", cache: "no-store", redirect: "error" }),
    );
    await expect(service.challenge.required()).rejects.toThrow();
    expect(reauthenticate).toHaveBeenCalledTimes(expected);
  }
});

it("validates provider destinations before leaving the site", async () => {
  vi.stubEnv("VITE_SSO", "true");
  const assign = vi.fn();
  vi.stubGlobal("location", { origin: "https://app.example.com", assign });
  for (const [url, trusted] of [
    ["https://name@work.example.com", "https://work.example.com"],
    ["https://:example@work.example.com", "https://work.example.com"],
    ["http://work.example.com", "http://work.example.com"],
  ] as const) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ url })));
    await expect(adapter().company("work", trusted)).rejects.toThrow();
  }
  for (const [provider, url] of [
    ["apple", "https://accounts.google.com"],
    ["google", "https://appleid.apple.com"],
    ["google", "https://name@accounts.google.com"],
    ["apple", "https://:example@appleid.apple.com"],
  ] as const) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ url })));
    await expect(adapter().social(provider)).rejects.toThrow();
  }
  expect(assign).not.toHaveBeenCalled();
});

it("rejects incomplete enrollment, foreign credentials and unexpected write replies", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(() => Response.json({ secret: "fixture", backupCodes: [] })),
  );
  await expect(adapter().security.enroll()).rejects.toThrow();
  await expect(adapter().security.change({ type: "removePasskey", id: "key" })).rejects.toThrow();
  vi.stubGlobal(
    "PublicKeyCredential",
    class {
      readonly id = "fixture";
      static parseCreationOptionsFromJSON() {
        return {};
      }
    },
  );
  const create = vi.fn().mockResolvedValue({ toJSON: () => ({}) });
  vi.stubGlobal("navigator", { credentials: { create } });
  const fetch = vi.fn().mockImplementation(() => Response.json({}));
  vi.stubGlobal("fetch", fetch);
  await expect(adapter().security.addPasskey()).rejects.toThrow();
  expect(create).toHaveBeenCalledOnce();
  expect(fetch).toHaveBeenCalledOnce();
});

it("refuses failed writes even if the body looks like a successful reply", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({}, { status: 403 })));
  await expect(adapter().signOut()).rejects.toThrow("Sign-in unavailable");
});

it("never requests a bearer between the primary and second factor", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ twoFactorRedirect: true }))
    .mockResolvedValueOnce(Response.json({ session: { token: "one.two.three" } }));
  vi.stubGlobal("fetch", fetch);
  expect(
    await adapter().signIn("email", { email: "sample@example.com", password: "fixture" }),
  ).toBe("challenge");
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("keeps company and directory operations behind their own switches", async () => {
  const policy = {
    requireTwoStep: false,
    requireCompany: false,
    recoveryReady: false,
    company: "example.com",
    directory: "team",
  };
  const fetch = vi
    .fn()
    .mockImplementation(() =>
      Response.json({ person, org, policy, twoStep: false, sessions: [], passkeys: [] }),
    );
  vi.stubGlobal("fetch", fetch);
  try {
    for (const sso of ["false", "true"])
      for (const scim of ["false", "true"]) {
        vi.stubEnv("VITE_SSO", sso);
        vi.stubEnv("VITE_SCIM", scim);
        const client = adapter();
        const data = await client.security.read();
        expect(data.policy?.company).toBe(sso === "true" ? "example.com" : undefined);
        expect(data.policy?.directory).toBe(scim === "true" ? "team" : undefined);
        if (sso !== "true") {
          fetch.mockClear();
          await expect(client.company("office", "https://work.example.com")).rejects.toThrow();
          await expect(
            client.security.change({ type: "requireCompany", enabled: true }),
          ).rejects.toThrow();
          expect(fetch).not.toHaveBeenCalled();
        }
      }
  } finally {
    vi.unstubAllEnvs();
  }
});

it.each([
  ["google", "https://accounts.google.com"],
  ["apple", "https://appleid.apple.com"],
])(
  "offers email proof then a fresh %s connection without losing the person",
  async (name, provider) => {
    const assign = vi.fn(),
      origin = "https://app.example.com";
    vi.stubGlobal("location", { origin, search: "?connect=" + name, assign });
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ success: true }))
      .mockResolvedValueOnce(Response.json({ user: {} }))
      .mockResolvedValueOnce(Response.json({ session: { token: "x.y.z" } }))
      .mockResolvedValueOnce(Response.json({ url: provider + "/authorize" }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetch);
    const client = adapter();
    const journey = client.connection();
    expect(journey?.provider).toBe(name);
    await journey?.send("sample@example.com");
    expect(await client.signIn("email-otp", { email: "sample@example.com", otp: "fixture" })).toBe(
      "signed-in",
    );
    await journey?.finish();
    expect(assign).toHaveBeenCalledWith(provider + "/authorize");
    await client.security.unlink(name);
    for (const [n, type] of [
      [3, "link"],
      [4, "unlink"],
    ] as const) {
      expect(fetch).toHaveBeenNthCalledWith(
        n + 1,
        "/auth/security",
        expect.objectContaining({ body: JSON.stringify({ type, provider: name }) }),
      );
    }
  },
);
it("lists the connections a person can disconnect", async () => {
  const read = (connections: unknown) => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          Response.json({ person, org, twoStep: false, sessions: [], passkeys: [], connections }),
        ),
    );
    return adapter().security.read();
  };
  vi.stubEnv("VITE_SSO", "true");
  expect((await read(["google", "work"])).connections).toEqual(["google", "work"]);
  for (const wrong of ["google", [1], [""]]) await expect(read(wrong)).rejects.toThrow();
  vi.stubEnv("VITE_SSO", "false");
  expect((await read(["google", "work"])).connections).toEqual(["google"]);
});
it("limits connection hints to enabled providers and exact trusted origins", async () => {
  const assign = vi.fn(),
    origin = "https://app.example.com";
  vi.stubGlobal("location", { origin, search: "?connect=work", assign });
  vi.stubEnv("VITE_SSO", "false");
  expect(adapter().connection()).toBeUndefined();
  const closed = vi.fn();
  vi.stubGlobal("fetch", closed);
  await expect(adapter().security.link("work", "https://work.example.com")).rejects.toThrow();
  await expect(adapter().security.unlink("work")).rejects.toThrow();
  expect(closed).not.toHaveBeenCalled();
  vi.stubEnv("VITE_SSO", "true");
  for (const search of ["?connect=a&connect=b", "?connect=bad%2Fname", "?connect=", ""]) {
    vi.stubGlobal("location", { origin, search, assign });
    expect(adapter().connection()).toBeUndefined();
  }
  for (const url of [
    "https://other.example.com",
    "http://work.example.com",
    "https://a@work.example.com",
    "https://:example@work.example.com",
  ]) {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ url })));
    await expect(
      adapter().security.link(
        "work",
        url.startsWith("http:") ? "http://work.example.com" : "https://work.example.com",
      ),
    ).rejects.toThrow();
  }
  expect(assign).not.toHaveBeenCalled();
});
it("surfaces the required step and counts members before company policy changes", async () => {
  vi.stubEnv("VITE_SSO", "true");
  vi.stubGlobal(
    "fetch",
    vi.fn().mockImplementation(() =>
      Response.json({
        person,
        org,
        twoStep: false,
        sessions: [],
        passkeys: [],
        provider: "work",
        missing: "company_login_required",
        policy: {
          requireTwoStep: false,
          requireCompany: false,
          recoveryReady: true,
          unlinkedMembers: 3,
        },
      }),
    ),
  );
  expect(await adapter().security.read()).toMatchObject({
    provider: "work",
    missing: "company_login_required",
    policy: { unlinkedMembers: 3 },
  });
  vi.stubEnv("VITE_SSO", "false");
  const hidden = await adapter().security.read();
  expect(hidden.provider).toBeUndefined();
  expect(hidden.policy?.unlinkedMembers).toBeUndefined();
});

it("enrolment shares only a matching local TOTP URI with the account screen", async () => {
  const secret = "sample";
  for (const uri of [
    "",
    "https://totp/sample?secret=sample",
    "otpauth://totp/sample?secret=other",
    "otpauth://hotp/sample?secret=sample",
    "otpauth://totp/sample?secret=sample&secret=other",
  ]) {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(Response.json({ secret, uri, backupCodes: ["one"] })),
    );
    await expect(adapter().security.enroll()).rejects.toThrow();
  }
  const uri = "otpauth://totp/sample?secret=sample";
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue(Response.json({ secret, uri, backupCodes: ["one"] })),
  );
  expect(await adapter().security.enroll()).toMatchObject({ secret, uri });
});
it("a temporary key outage retries the same identity check once", async () => {
  vi.useFakeTimers();
  try {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(() => Response.json({ session: { token: "x.y.z" } })),
    );
    for (const status of [401, 503]) {
      const restore = vi.fn().mockRejectedValueOnce({ status }).mockResolvedValue(person);
      const client = hostedSignIn({ restore, person, org, reauthenticate: vi.fn() }, true);
      const call = client.restore().then(
        () => "ready",
        (error: unknown) =>
          error instanceof Object && "status" in error ? error.status : undefined,
      );
      await vi.advanceTimersByTimeAsync(14999);
      expect(restore).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(1);
      expect(restore).toHaveBeenCalledTimes(status === 401 ? 1 : 2);
      expect(await call).toBe(status === 401 ? 401 : "ready");
      if (status === 503) expect(restore.mock.calls[0]).toEqual(restore.mock.calls[1]);
    }
  } finally {
    vi.useRealTimers();
  }
});
