import { afterEach, expect, it, vi } from "vitest";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.resetModules();
});

function body(value: RequestInit["body"]): unknown {
  if (typeof value !== "string") throw Error("Missing request body");
  return JSON.parse(value);
}

function setup(deletion = false) {
  vi.stubEnv("VITE_ORGANIZATIONS", "true");
  vi.stubEnv("VITE_AUTH_SELF_HOSTED", "true");
  vi.stubEnv("VITE_LEGAL_LIVE", "true");
  vi.stubEnv("VITE_DATA_EXPORT", "true");
  const terms = [{ document: "Terms", version: "2", path: "/terms" }];
  const send = vi.fn((url: string, init: RequestInit) => {
    if (url.endsWith("/auth/get-session"))
      return Response.json({ session: { token: "test.session.proof" } });
    const headers = new Headers(init.headers);
    expect(headers.get("Authorization")).toBe("Bearer test.session.proof");
    if (url.endsWith("/privacy/pending"))
      return Response.json(
        deletion ? { terms: [], deletionAt: "2030-01-01T00:00:00Z" } : { terms },
      );
    if (url.endsWith("/privacy/agree") || url.endsWith("/privacy/cancel")) {
      if (deletion) deletion = false;
      else {
        expect(body(init.body)).toEqual({
          terms: [{ document: "Terms", version: "2" }],
          surface: "web",
        });
        terms.length = 0;
      }
      return new Response(null, { status: 204 });
    }
    if (url.endsWith("/people/me"))
      return terms.length
        ? new Response(null, { status: 403 })
        : Response.json({ id: "person", organization: { id: "org" } });
    if (url.endsWith("/me"))
      return deletion ? new Response(null, { status: 401 }) : Response.json({ ageConfirmed: true });
    expect(headers.get("X-Organization")).toBe("org");
    expect(init.redirect).toBe("error");
    if (init.method === "POST") return new Response(null, { status: 204 });
    return Response.json({
      retention: null,
      versions: { provider: "first", openai: "second", drawProvider: "third" },
      recording: false,
      openai: { name: "OpenAI", enabled: false },
    });
  });
  vi.stubGlobal("fetch", send);
  return send;
}

it("lets a newly signed in person reach pending deletion before opening the workspace", async () => {
  setup(true);
  const account = await import("../scene/account");
  const { runtime } = await import("./runtime");
  expect(await account.restore()).toBe(true);
  expect((await runtime.services.privacy!.pending()).deletionAt).toBeTruthy();
  await runtime.services.privacy!.cancel();
});

it("binds independent decisions to the current sign-in and organization after new terms", async () => {
  const calls = setup();
  const account = await import("../scene/account");
  const { runtime } = await import("./runtime");
  expect(await account.restore()).toBe(true);
  const privacy = runtime.services.privacy!;
  const pending = await privacy.pending();
  await privacy.agree(pending.terms);
  expect((await privacy.read("org")).openai?.name).toBe("OpenAI");
  for (const type of ["provider", "openai", "drawProvider"] as const) {
    const version = (await privacy.read("org")).versions?.[type];
    expect(version).toBeTruthy();
    await privacy.change("org", { type, version, enabled: true });
    expect(body(calls.mock.calls.at(-1)?.[1].body)).toEqual({ type, version, enabled: true });
  }
  const before = calls.mock.calls.length;
  await expect(privacy.read("")).rejects.toThrow();
  await expect(privacy.download("../bad")).rejects.toThrow();
  expect(calls).toHaveBeenCalledTimes(before);
});
