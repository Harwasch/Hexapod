/**
 * Cloudflare Pages Function: customer sign-in (Neon Auth) on the web app's own origin.
 *
 * `/neon-auth/<route>` answers with `<NEON_AUTH_URL>/<route>`. Why not Neon's host itself: the
 * session lives in a cookie of whoever answers, and every iPhone browser (all are WebKit)
 * refuses cookies from another site, so a reload there signed the person out. Through here the
 * cookie is this site's own. Neon ships the same proxy for Next.js (`@neon/auth/next/server`);
 * this follows it: which headers go up, which come back, and how the cookie is rewritten.
 *
 * What is served here shares an origin with the console's write token, so, as in
 * functions/r2/:
 *
 * - One upstream, from `NEON_AUTH_URL` (wrangler.toml's `[vars]`, which deploy.yml fills in
 *   from fly.toml's CUSTOMER_AUTH_BASE_URL). Unset, or not a Neon Auth URL, every path is a 404.
 * - Only the routes the web app calls (apps/web/src/scene/account.ts), so nothing Neon adds
 *   (admin routes, HTML pages) appears on this origin by itself.
 * - A POST must come from a page of this site. The cookie is `SameSite=Lax` as well.
 * - Only Neon Auth's cookies go up. This site has no others, and must not start leaking them.
 * - Nothing here is a document: `nosniff` and a `sandbox` policy, and nothing is cached.
 *
 * Neon checks the Origin against its trusted domains, so a preview deployment's sign-in is
 * refused by Neon until its address is added there.
 */

const UPSTREAM = /^https:\/\/[a-z0-9-]+\.neonauth\.[a-z0-9.-]+\.neon\.tech\/[a-z0-9_/-]+$/;
const COOKIE = /^__Secure-neon-auth\./;

/** @type {ReadonlyMap<string, string>} */
const ROUTES = new Map([
  ["get-session", "GET"],
  ["sign-in/email-otp", "POST"],
  ["sign-in/email", "POST"],
  ["sign-in/social", "POST"],
  ["sign-up/email", "POST"],
  ["sign-out", "POST"],
  ["email-otp/send-verification-otp", "POST"],
  ["email-otp/verify-email", "POST"],
  ["email-otp/request-password-reset", "POST"],
  ["email-otp/reset-password", "POST"],
]);

const REQUEST_HEADERS = ["user-agent", "content-type", "x-neon-client-info"];
const RESPONSE_HEADERS = ["content-type", "set-auth-jwt", "x-neon-ret-request-id", "retry-after"];

/**
 * @param {number} status
 * @param {string} code
 */
function refuse(status, code) {
  return Response.json({ code }, { status, headers: { "Cache-Control": "no-store" } });
}

/**
 * A cookie from Neon's host, as this site's own: no `Partitioned` or `Domain`, and Lax.
 *
 * @param {string} cookie
 */
function ours(cookie) {
  const kept = cookie
    .split(";")
    .map((part) => part.trim())
    .filter((part) => part && !/^(partitioned$|samesite=|domain=|secure$)/i.test(part));
  return [...kept, "Secure", "SameSite=Lax"].join("; ");
}

/** @param {{ request: Request, env?: { NEON_AUTH_URL?: string } }} context */
export async function onRequest({ request, env }) {
  const base = (env?.NEON_AUTH_URL ?? "").trim().replace(/\/+$/, "");
  const url = new URL(request.url);
  const route = url.pathname.replace(/^\/neon-auth\//, "");
  const method = ROUTES.get(route);
  if (!UPSTREAM.test(base) || !method) return refuse(404, "NOT_FOUND");
  if (request.method !== method) return refuse(405, "METHOD_NOT_ALLOWED");
  if (method === "POST" && request.headers.get("origin") !== url.origin)
    return refuse(403, "INVALID_ORIGIN");

  const headers = new Headers();
  for (const name of REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("Origin", url.origin);
  headers.set("x-neon-auth-middleware", "true");
  const cookies = (request.headers.get("cookie") ?? "")
    .split(";")
    .map((part) => part.trim())
    .filter((part) => COOKIE.test(part));
  if (cookies.length) headers.set("Cookie", cookies.join("; "));

  let answer;
  try {
    answer = await fetch(`${base}/${route}${url.search}`, {
      method,
      headers,
      body: method === "POST" ? await request.text() : undefined,
      redirect: "manual",
    });
  } catch {
    return refuse(502, "UNREACHABLE");
  }
  // None of these routes redirects, and following or passing one on is not this one's to do.
  if (answer.status >= 300 && answer.status < 400) return refuse(502, "UNEXPECTED_REDIRECT");

  const out = new Headers({
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'",
  });
  for (const name of RESPONSE_HEADERS) {
    const value = answer.headers.get(name);
    if (value) out.set(name, value);
  }
  for (const cookie of answer.headers.getSetCookie())
    if (COOKIE.test(cookie)) out.append("Set-Cookie", ours(cookie));
  return new Response(answer.body, { status: answer.status, headers: out });
}
