/**
 * The Pages Function in `functions/neon-auth/` (customer sign-in on this origin), run as the
 * Worker it is, with `fetch` stubbed for Neon. Like r2Proxy.test.ts, mostly about what it
 * refuses: it shares an origin with the console's write token.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface ProxyModule {
  onRequest: (context: { request: Request; env?: { NEON_AUTH_URL?: string } }) => Promise<Response>;
}

const root = resolve(process.cwd(), "../..");
const modulePath = resolve(root, "functions/neon-auth/[[path]].js");
const { onRequest } = (await import(/* @vite-ignore */ modulePath)) as ProxyModule;

const SITE = "https://site.example";
/** What production uses: deploy.yml copies this line of fly.toml into the function. */
const NEON =
  /^ *CUSTOMER_AUTH_BASE_URL *= *"(.*)"/m.exec(
    readFileSync(resolve(root, "fly.toml"), "utf8"),
  )?.[1] ?? "";
const env = { NEON_AUTH_URL: NEON };

// A DOM Request drops the Cookie and Origin headers, which a Worker's keeps.
function ask(path: string, headers: Record<string, string> = {}, body?: string): Request {
  return {
    url: SITE + path,
    method: body === undefined ? "GET" : "POST",
    headers: new Map(Object.entries(headers)),
    text: () => Promise.resolve(body ?? ""),
  } as unknown as Request;
}
const post = (path: string, headers: Record<string, string> = {}) =>
  ask(path, { origin: SITE, "content-type": "application/json", ...headers }, "{}");

const SESSION = "__Secure-neon-auth.session_token=abc";
let cookies: string[] = [];
let upstream: { status: number; headers: Record<string, string> };

beforeEach(() => {
  cookies = [];
  upstream = { status: 200, headers: { "content-type": "application/json" } };
  vi.stubGlobal(
    "fetch",
    vi.fn(() => {
      const answer = new Response("{}", upstream);
      vi.spyOn(answer.headers, "getSetCookie").mockReturnValue(cookies);
      return Promise.resolve(answer);
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

function sent() {
  const [url, init] = vi.mocked(fetch).mock.calls[0]!;
  return { url: url as string, init: init!, headers: init!.headers as Headers };
}

describe("the sign-in proxy", () => {
  it("passes a session check to Neon with Neon's cookies and no others", async () => {
    upstream.headers["set-auth-jwt"] = "eyJ.jwt.sig";
    upstream.headers["x-powered-by"] = "neon";
    const answer = await onRequest({
      request: ask("/neon-auth/get-session?neon_auth_session_verifier=v", {
        cookie: `theme=dark; ${SESSION}`,
        authorization: "Bearer operator",
      }),
      env,
    });
    expect(sent().url).toBe(NEON + "/get-session?neon_auth_session_verifier=v");
    expect(sent().headers.get("cookie")).toBe(SESSION);
    expect(sent().headers.get("origin")).toBe(SITE);
    expect(sent().headers.get("authorization")).toBeNull();
    expect(answer.headers.get("set-auth-jwt")).toBe("eyJ.jwt.sig");
    expect(answer.headers.get("x-powered-by")).toBeNull();
    expect(answer.headers.get("cache-control")).toBe("no-store");
    expect(answer.headers.get("x-content-type-options")).toBe("nosniff");
  });

  it("makes Neon's cookies this site's own", async () => {
    cookies = [
      SESSION + "; Max-Age=604800; Path=/; HttpOnly; Secure; SameSite=None; Partitioned",
      "tracker=1; Path=/",
    ];
    const append = vi.spyOn(Headers.prototype, "append");
    await onRequest({ request: post("/neon-auth/sign-in/email-otp"), env });
    expect(append.mock.calls).toEqual([
      ["Set-Cookie", SESSION + "; Max-Age=604800; Path=/; HttpOnly; Secure; SameSite=Lax"],
    ]);
    append.mockRestore();
  });

  it.each([
    ["another site", { origin: "https://evil.example" }],
    ["no site", { origin: "" }],
  ])("refuses a POST from %s", async (_, headers) => {
    const answer = await onRequest({ request: post("/neon-auth/sign-out", headers), env });
    expect(answer.status).toBe(403);
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([
    "/neon-auth/admin/list-users",
    "/neon-auth/",
    "/neon-auth/get-session/../admin/list-users",
    "/neon-auth//evil.example/get-session",
  ])("serves only the routes the app calls: %s", async (path) => {
    expect((await onRequest({ request: ask(path), env })).status).toBe(404);
    expect(fetch).not.toHaveBeenCalled();
  });

  it.each([undefined, "", "https://evil.example/auth", "http://a.neonauth.b.neon.tech/x/auth"])(
    "is off without a Neon Auth address: %s",
    async (value) => {
      const request = ask("/neon-auth/get-session");
      expect((await onRequest({ request, env: { NEON_AUTH_URL: value } })).status).toBe(404);
      expect(fetch).not.toHaveBeenCalled();
    },
  );

  it("answers a wrong method, a redirect and an unreachable Neon itself", async () => {
    expect((await onRequest({ request: ask("/neon-auth/sign-out"), env })).status).toBe(405);
    upstream = { status: 302, headers: { location: "https://evil.example" } };
    const redirected = await onRequest({ request: ask("/neon-auth/get-session"), env });
    expect(redirected.status).toBe(502);
    expect(redirected.headers.get("location")).toBeNull();
    vi.mocked(fetch).mockRejectedValue(new TypeError());
    expect((await onRequest({ request: ask("/neon-auth/get-session"), env })).status).toBe(502);
  });

  it("covers every sign-in route the web app calls", () => {
    const app = readFileSync(resolve(root, "apps/web/src/scene/account.ts"), "utf8");
    const proxy = readFileSync(modulePath, "utf8");
    const routes = [...app.matchAll(/(?:post|useCode)\("\/([a-z/-]+)"/g)].map((match) => match[1]!);
    expect(routes.length).toBeGreaterThanOrEqual(8);
    for (const route of routes) expect(proxy).toContain(`["${route}", "POST"]`);
  });
});
