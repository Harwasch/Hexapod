import { afterEach, expect, it, vi } from "vitest";
import type { Organization } from "./access";
type RequestCall = (
  url: string,
  init: { headers: Record<string, string>; body: string },
) => Promise<Response>;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.resetModules();
});
function enable() {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_AUTH_SELF_HOSTED", "true");
  vi.stubEnv("VITE_BILLING", "test");
}
it("leaves production adapters absent with switches off", async () => {
  const send = vi.fn<RequestCall>();
  vi.stubGlobal("fetch", send);
  const { runtime } = await import("./runtime");
  expect(runtime.services).toEqual({});
  expect(send).not.toHaveBeenCalled();
});
it("holds the hosted bearer until the age and person checks pass, including two-step", async () => {
  enable();
  let who = "me";
  let confirmed = false;
  let challenge = true;
  const send = vi.fn((url: string, init: RequestInit) => {
    if (url.endsWith("/auth/sign-in/email-otp")) return Response.json({ twoFactorRedirect: true });
    if (url.endsWith("/auth/challenge")) return Response.json({ required: challenge });
    if (url.endsWith("/auth/two-factor/verify-backup-code")) {
      challenge = false;
      return Response.json({});
    }
    if (url.endsWith("/auth/get-session"))
      return Response.json({ session: { token: "example.session.proof" } });
    if (url.endsWith("/auth/security")) {
      expect(new Headers(init.headers).get("X-Person")).toBe("me");
      expect(new Headers(init.headers).get("X-Organization")).toBe("org");
      return Response.json({ person: who, org: "org", sessions: [], passkeys: [], twoStep: true });
    }
    expect(new Headers(init.headers).get("Authorization")).toBe("Bearer example.session.proof");
    if (url.endsWith("/me/age")) confirmed = true;
    if (url.endsWith("/people/me")) return Response.json({ id: who, organization: { id: "org" } });
    return Response.json({ ageConfirmed: confirmed, minAge: 18, email: "reader@example.com" });
  });
  vi.stubGlobal("fetch", send);
  const account = await import("../scene/account");
  const { runtime } = await import("./runtime");
  await account.verifyCode("reader@example.com", "123456");
  expect(account.customerToken()).toBe("");
  expect(await runtime.services.security?.challenge()).toBe(true);
  await runtime.services.security!.verify("test", true);
  expect(account.ageNeeded()).toBe(18);
  expect(account.customerToken()).toBe("");
  await account.confirmAge(true);
  expect(account.customerToken()).toBe("example.session.proof");
  expect((await runtime.services.security!.read("org")).twoStep).toBe(true);
  who = "other";
  await expect(account.restore()).rejects.toThrow();
  expect(account.customerToken()).toBe("");
});
it("pins plan requests and refuses malformed data or another checkout origin", async () => {
  enable();
  vi.doMock("../scene/account", () => ({
    customerToken: () => "jwt",
    accountReady: () => undefined,
  }));
  const send = vi.fn<RequestCall>();
  vi.stubGlobal("fetch", send);
  const { runtime } = await import("./runtime");
  const plan = runtime.services.plan!;
  const data = {
    status: "Active",
    usage: { storageBytes: 0, dailyBuilds: 0, dailyScans: 0, seats: 1, places: 1 },
    offers: [],
    invoices: [],
    portal: false,
  };
  send.mockResolvedValueOnce(Response.json(data));
  expect(await plan.read("org")).toMatchObject(data);
  expect(send.mock.calls[0]?.[1].headers["X-Organization"]).toBe("org");
  send.mockResolvedValueOnce(Response.json({ ...data, usage: {} }));
  await expect(plan.read("org")).rejects.toThrow();
  for (const url of [
    "https://billing.stripe.com/x",
    "https://checkout.stripe.com.example.com/x",
    "https://u@checkout.stripe.com/",
    "https://checkout.stripe.com\\@example.com/",
  ]) {
    send.mockResolvedValueOnce(Response.json({ url }));
    await expect(plan.open("org", { type: "checkout", id: "pro" })).rejects.toThrow();
  }
  vi.doUnmock("../scene/account");
});
it("sends deletion decisions only to the personal home", async () => {
  const send = vi
    .fn<RequestCall>()
    .mockResolvedValueOnce(
      Response.json(
        {
          code: "ownership_required",
          teams: [{ organizationId: "team", name: "Team", members: [] }],
        },
        { status: 409 },
      ),
    )
    .mockResolvedValueOnce(Response.json({ purgeAfter: "2030-01-01T00:00:00Z" }, { status: 202 }));
  vi.stubGlobal("fetch", send);
  vi.doMock("../scene/account", () => ({
    customerToken: () => "jwt",
    accountReady: () => undefined,
  }));
  const api = (await import("./api")).client("jwt", "team");
  expect(await api.deletePerson("home")).toHaveLength(1);
  const teams = [{ organizationId: "team", action: "delete" as const }];
  expect(await api.deletePerson("home", teams)).toBeNull();
  for (const [, init] of send.mock.calls) expect(init.headers["X-Organization"]).toBe("home");
  expect(JSON.parse(send.mock.calls[1]![1].body)).toEqual({ teams });
  vi.doUnmock("../scene/account");
});
it("keeps plan recovery available without offering paid-team writes in read-only", async () => {
  const { access } = await import("./access");
  const org = {
    role: "owner",
    suspended: false,
    readOnly: true,
    linksAllowed: true,
  } as Organization;
  expect(access(org, { activityLog: true, sso: true })).toMatchObject({
    plan: true,
    write: false,
    share: false,
    configure: false,
    roles: [],
  });
});
it.each([
  ["false", "true", "test", false, false],
  ["true", "false", "live", false, true],
  ["true", "true", "off", true, false],
  ["true", "true", "unknown", true, false],
] as const)(
  "isolates the %s/%s/%s switches",
  async (organizations, auth, billing, security, plan) => {
    vi.stubEnv("VITE_ORGANIZATIONS", organizations);
    vi.stubEnv("VITE_AUTH_SELF_HOSTED", auth);
    vi.stubEnv("VITE_BILLING", billing);
    const { runtime } = await import("./runtime");
    expect(!!runtime.services.security).toBe(security);
    expect(!!runtime.services.plan).toBe(plan);
    expect((await import("./hosted")).hosted).toBe(organizations === "true" && auth === "true");
  },
);
it("requires configured HTTPS company origins and the SSO switch", async () => {
  enable();
  vi.stubEnv(
    "VITE_COMPANY_LOGINS",
    JSON.stringify([
      { id: "ok", origin: "https://sso.example.com", name: "Company" },
      { id: "no", origin: "http://sso.example.com", name: "Other" },
      { id: "user", origin: "https://a@sso.example.com", name: "Other" },
      { id: "a/b", origin: "https://sso.example.com", name: "Other" },
    ]),
  );
  const { companyProviders } = await import("./hosted");
  expect(companyProviders()).toEqual([]);
  vi.stubEnv("VITE_SSO", "true");
  expect(companyProviders().map((p) => p.id)).toEqual(["ok"]);
});
it("does not accept incomplete ownership decisions or send a deletion without a home", async () => {
  const send = vi.fn<RequestCall>();
  vi.stubGlobal("fetch", send);
  vi.doMock("../scene/account", () => ({
    customerToken: () => "jwt",
    accountReady: () => undefined,
  }));
  const api = (await import("./api")).client("jwt", "org");
  await expect(api.deletePerson("")).rejects.toThrow();
  expect(send).not.toHaveBeenCalled();
  for (const value of [
    { code: "ownership_required", teams: [] },
    { code: "ownership_required", teams: [{ organizationId: "t", name: "A", members: [{}] }] },
    { purgeAfter: "never" },
  ]) {
    send.mockResolvedValueOnce(Response.json(value, { status: 409 }));
    await expect(api.deletePerson("home")).rejects.toThrow();
  }
  vi.doUnmock("../scene/account");
});
