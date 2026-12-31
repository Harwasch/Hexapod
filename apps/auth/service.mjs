import pg from "pg";
import { betterAuth } from "better-auth";
import { createHash } from "node:crypto";
import { makeSender } from "./mail.mjs";
import { options } from "./options.mjs";
import { singleAssertion } from "./saml.mjs";

const routes = new Map([
  ...[
    "/challenge",
    "/get-session",
    "/.well-known/jwks.json",
    "/verify-email",
    "/security",
    "/passkey/generate-register-options",
    "/passkey/generate-authenticate-options",
  ].map((p) => [p, "GET"]),
  ...[
    "/sign-up/email",
    "/sign-in/email",
    "/sign-in/social",
    "/sign-in/email-otp",
    "/sign-out",
    "/email-otp/send-verification-otp",
    "/email-otp/verify-email",
    "/email-otp/request-password-reset",
    "/email-otp/reset-password",
    "/two-factor/verify-totp",
    "/two-factor/verify-backup-code",
    "/security/two-step/enroll",
    "/passkey/verify-registration",
    "/passkey/verify-authentication",
  ].map((p) => [p, "POST"]),
]);
const protectedPaths = new Set([
  "/security",
  "/security/two-step/enroll",
  "/passkey/generate-register-options",
  "/passkey/verify-registration",
]);
const privacy = {
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "Content-Security-Policy": "default-src 'none'; sandbox",
};
class Failure extends Error {
  constructor(status, code) {
    super(code);
    this.status = status;
    this.code = code;
  }
}
function refuse(status, code = "REFUSED") {
  throw new Failure(status, code);
}
function json(body, status = 200, headers = privacy) {
  return status === 204
    ? new Response(null, { status, headers })
    : Response.json(body, { status, headers });
}
function eligible(path, env, method) {
  if (env.SSO === "true") {
    if (path === "/sign-in/sso" || /^\/sso\/saml2\/sp\/acs\/[\w-]+$/.test(path))
      return method === "POST";
    if (/^\/sso\/callback\/[\w-]+$/.test(path)) return method === "GET";
  }
  if (env.SCIM === "true" && /^\/scim\/v2\/Users(?:\/[\w-]+)?$/.test(path))
    return ["GET", "POST", "PATCH", "PUT", "DELETE"].includes(method);
  if (path === "/callback/apple") return ["GET", "POST"].includes(method);
  if (path === "/callback/google") return method === "GET";
  return routes.get(path) === method || (path === "/security" && method === "POST");
}
const digest = (value) => createHash("sha256").update(value).digest("hex");
function challenge(cookies) {
  const pair = cookies
    .map((c) => c.split(";")[0].trim())
    .find((c) => /^(?:__Secure-)?teloverse\.two_factor=.+/.test(c));
  return pair ? digest(pair) : null;
}
export async function limits(db, ip, email) {
  for (const [name, value, cap] of [
    ["ip", ip, 180],
    ["address", email?.trim().toLowerCase(), 20],
  ]) {
    if (!value) continue;
    const key = digest(name + ":" + value);
    const result = await db.query(
      `INSERT INTO budget(bucket,starts,hits) VALUES ($1,now(),1)
   ON CONFLICT(bucket) DO UPDATE SET
    starts=CASE WHEN budget.starts<=now()-interval '1 minute' THEN now() ELSE budget.starts END,
    hits=CASE WHEN budget.starts<=now()-interval '1 minute' THEN 1 ELSE budget.hits+1 END
   WHERE budget.starts<=now()-interval '1 minute' OR budget.hits<$2`,
      [key, cap],
    );
    if (!result.rowCount) refuse(429, "RATE_LIMIT");
  }
}
async function read(request) {
  const reader = request.body?.getReader();
  if (!reader) return "";
  let size = 0,
    body = "";
  const decoder = new TextDecoder();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return body + decoder.decode();
    size += value.length;
    if (size > 350000) {
      await reader.cancel();
      refuse(413);
    }
    body += decoder.decode(value, { stream: true });
  }
}
async function fresh(db, action, sid) {
  if (!(await db.query("SELECT fresh($1,$2) AS ok", [action, sid])).rows[0]?.ok)
    refuse(401, "FRESH_SIGN_IN");
}
export async function security(db, req, env, path, input, session, call) {
  const { session: s, user } = session;
  const org = req.headers.get("x-organization"),
    person = req.headers.get("x-person");
  if (!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(org)) refuse(404);
  async function context(change = null, enabled = null) {
    const {
      rows: [{ info }],
    } = await db.query("SELECT security_info($1,$2,$3,$4) AS info", [s.id, org, change, enabled]);
    if (!info) refuse(404);
    if (info.conflict) refuse(409);
    if (
      info.denied ||
      info.person !== person ||
      info.org !== org ||
      (info.suspended && req.method !== "GET")
    )
      refuse(403);
    return info;
  }
  const info = await context();
  if (path.startsWith("/passkey/")) {
    await fresh(db, "disable", s.id);
    return call(
      path,
      path === "/passkey/verify-registration" ? { response: input.response } : input,
    );
  }
  if (path === "/security/two-step/enroll") {
    if (user.twoFactorEnabled) refuse(409);
    await fresh(db, "disable", s.id);
    return call("/two-factor/enable", { password: input.password }, (data) => ({
      secret: new URL(data.totpURI).searchParams.get("secret"),
      backupCodes: data.backupCodes,
    }));
  }
  if (req.method === "GET") {
    const { rows: keys } = await db.query('SELECT id,name,tested FROM passkey WHERE "userId"=$1', [
      user.id,
    ]);
    const { rows: sessions } = await db.query(
      'SELECT id FROM "session" WHERE "userId"=$1 AND "expiresAt">now() ORDER BY "createdAt" DESC',
      [user.id],
    );
    if (info.policy) {
      if (env.SSO !== "true") delete info.policy.company;
      if (env.SCIM !== "true") delete info.policy.directory;
    }
    return json({
      person,
      org,
      twoStep: user.twoFactorEnabled === true,
      policy: info.policy,
      passkeys: keys.map((k) => ({
        id: k.id,
        name: k.name || "Passkey",
        removable: keys.some((other) => k.id !== other.id && (!k.tested || other.tested)),
      })),
      sessions: sessions.map((v, i) => ({
        id: v.id,
        current: v.id === s.id,
        name: v.id === s.id ? "This device" : "Session " + (i + 1),
      })),
    });
  }
  const action = input.type;
  if (["disable", "email", "password", "enable"].includes(action))
    await fresh(db, action === "enable" ? "disable" : action, s.id);
  switch (action) {
    case "enable":
      if (user.twoFactorEnabled) refuse(409);
      return call("/two-factor/verify-totp", { code: input.code }, null);
    case "disable":
      return call("/two-factor/disable", { password: input.password }, null);
    case "email":
      if (!user.emailVerified) refuse(403);
      return call("/change-email", { newEmail: input.email }, null);
    case "password":
      return call(
        "/change-password",
        { currentPassword: input.password, newPassword: input.next, revokeOtherSessions: true },
        null,
      );
    case "removePasskey": {
      await fresh(db, "disable", s.id);
      // Even a concurrently promoted Owner keeps an independent method.
      const result = await db.query("SELECT remove_key($1,$2) AS ok", [user.id, input.id]);
      if (!result.rows[0].ok) refuse(409);
      break;
    }
    case "revokeSession": {
      const result = await db.query('DELETE FROM "session" WHERE "userId"=$1 AND id=$2', [
        user.id,
        input.id,
      ]);
      if (!result.rowCount) refuse(404);
      break;
    }
    case "requireCompany":
    case "requireTwoStep":
      if (typeof input.enabled !== "boolean" || (action === "requireCompany" && env.SSO !== "true"))
        refuse(403);
      if (!info.owner) refuse(403);
      await fresh(db, "transfer", s.id);
      await context(action, input.enabled);
      break;
    default:
      refuse(400);
  }
  return json(null, 204);
}

export async function handle(req, env, db, path, transport, createAuth = betterAuth) {
  const origin = env.AUTH_ORIGIN,
    url = new URL(req.url);
  const scim = path.startsWith("/scim/"),
    acs = path.startsWith("/sso/saml2/");
  const apple = path === "/callback/apple" && req.method === "POST";
  const headers = new Headers();
  if (!scim) {
    if (
      req.method === "POST" &&
      !acs &&
      req.headers.get("origin") !== (apple ? "https://appleid.apple.com" : origin)
    )
      refuse(403);
    const cookies = (req.headers.get("cookie") ?? "")
      .split(";")
      .map((x) => x.trim())
      .filter((x) => /^(?:__Secure-)?teloverse\./.test(x));
    headers.set("cookie", cookies.join("; "));
    if (req.headers.has("origin")) headers.set("origin", req.headers.get("origin"));
  } else headers.set("authorization", req.headers.get("authorization") ?? "");
  const raw = await read(req),
    form = acs || apple;
  const type = req.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (
    req.method === "POST" &&
    !scim &&
    type !== (form ? "application/x-www-form-urlencoded" : "application/json")
  )
    refuse(415);
  let input = {};
  if (raw && !form) {
    try {
      input = JSON.parse(raw);
    } catch {
      refuse(400);
    }
    if (!input || Array.isArray(input) || typeof input !== "object") refuse(400);
  }
  await limits(
    db,
    transport.ip ?? req.headers.get("cf-connecting-ip") ?? "unknown",
    typeof input.email === "string" ? input.email : null,
  );
  if (Math.random() < 0.01) {
    await db.query("DELETE FROM budget WHERE starts<now()-interval '1 day'");
    await db.query("DELETE FROM company_challenge WHERE expires_at<now()");
    await db.query("DELETE FROM email_change WHERE expires_at<now()");
  }
  if (path === "/challenge")
    return json({
      required: /(?:^|; )(?:__Secure-)?teloverse\.two_factor=.+/.test(headers.get("cookie")),
    });
  if (acs && !singleAssertion(raw)) refuse(400);
  for (const key of ["callbackURL", "errorCallbackURL", "newUserCallbackURL"]) {
    const values = [input[key], ...url.searchParams.getAll(key)].filter((x) => x != null);
    for (const value of values)
      if (typeof value !== "string" || new URL(value, origin).origin !== origin) refuse(403);
  }
  if (
    path === "/sign-in/social" &&
    (!["apple", "google"].includes(input.provider) || input.idToken)
  )
    refuse(400);
  if (path.startsWith("/two-factor/") && Object.keys(input).some((k) => k !== "code")) refuse(400);
  if (
    path === "/email-otp/send-verification-otp" &&
    !["sign-in", "email-verification", "forget-password"].includes(input.type)
  )
    refuse(400);
  const providers = env.SSO === "true" ? JSON.parse(env.AUTH_SSO ?? "[]") : [];
  if (path === "/sign-in/sso" || path.startsWith("/sso/")) {
    const provider = path === "/sign-in/sso" ? input.providerId : path.split("/").pop();
    const p = providers.find((x) => x.providerId === provider);
    if (
      !p ||
      !(await db.query("SELECT provider_enabled($1,$2) AS ok", [provider, p.domain])).rows[0].ok
    )
      refuse(403);
    if (path === "/sign-in/sso") input = { providerId: provider, callbackURL: input.callbackURL };
  }
  if (scim) {
    const source = JSON.parse(env.AUTH_DIRECTORY ?? "[]").find(
      (c) => c.token && "Bearer " + c.token === headers.get("authorization"),
    );
    if (!source) refuse(401);
    if (!(await db.query("SELECT directory_enabled($1) AS ok", [source.id])).rows[0].ok)
      refuse(403);
  }
  const previous = {};
  if (path.startsWith("/two-factor/")) {
    const cookies = headers.get("cookie").split("; ");
    previous.challenge = challenge(cookies);
    if (!previous.challenge) refuse(401);
    headers.set(
      "cookie",
      cookies
        .filter((c) => /^(?:__Secure-)?teloverse\.(two_factor|dont_remember)=/.test(c))
        .join("; "),
    );
  }
  if (path === "/verify-email") {
    const tokens = url.searchParams.getAll("token");
    if (tokens.length !== 1) refuse(400);
    const {
      rows: [entry],
    } = await db.query(
      "DELETE FROM email_change WHERE digest=$1 AND expires_at>now() RETURNING sid",
      [digest(tokens[0])],
    );
    if (!entry) refuse(401);
    await fresh(db, "email", entry.sid);
    previous.confirming = entry.sid;
  }
  const send = transport.send ?? makeSender(env);
  async function deliver(message) {
    if (message.url) {
      const sid = previous.confirming ?? previous.current?.id;
      if (!sid) refuse(403);
      const token = new URL(message.url).searchParams.get("token");
      await db.query("INSERT INTO email_change VALUES($1,$2,now()+interval '5 minutes')", [
        digest(token),
        sid,
      ]);
    }
    return send(message);
  }
  const auth = createAuth(options(env, db, deliver, providers, path, previous));
  async function call(route, body, project) {
    const target = new URL("/auth" + route, origin);
    if (route === path) target.search = url.search;
    headers.set("content-type", type ?? "application/json");
    const reply = await auth.handler(
      new Request(target, {
        method: req.method,
        headers,
        body: form ? raw : raw ? JSON.stringify(body) : undefined,
      }),
    );
    const out = new Headers(privacy);
    for (const cookie of reply.headers.getSetCookie()) out.append("set-cookie", cookie);
    if (path.startsWith("/sso/") || path.startsWith("/callback/")) {
      const key = challenge(reply.headers.getSetCookie());
      if (key && path.startsWith("/sso/"))
        await db.query("INSERT INTO company_challenge VALUES($1,$2,now()+interval '5 minutes')", [
          key,
          path.split("/").pop(),
        ]);
      if (key) {
        out.set("location", origin + "/scene.html");
        return new Response(null, { status: 303, headers: out });
      }
    }
    if (scim) {
      for (const h of ["content-type", "location", "etag"])
        if (reply.headers.has(h)) out.set(h, reply.headers.get(h));
      return new Response(reply.body, { status: reply.status, headers: out });
    }
    if (reply.status >= 300 && reply.status < 400) {
      const dest = new URL(reply.headers.get("location"), origin);
      if (dest.origin !== origin) refuse(403);
      out.set("location", dest.href);
      return new Response(null, { status: reply.status, headers: out });
    }
    const data = await reply.json().catch(() => null);
    if (!reply.ok)
      return json(
        { code: /^[A-Z_]+$/.test(data?.code) ? data.code : "REFUSED" },
        reply.status,
        out,
      );
    if (project === null) return json(null, 204, out);
    if (project) return json(project(data), 200, out);
    if (route === "/get-session" && data) {
      const jwt = reply.headers.get("set-auth-jwt");
      if (!jwt) refuse(401);
      out.set("set-auth-jwt", jwt);
      return json({ session: { token: jwt }, user: data.user }, 200, out);
    }
    if (data && typeof data === "object") {
      delete data.token;
      delete data.session;
    }
    return json(data, 200, out);
  }
  if (protectedPaths.has(path)) {
    const session = await auth.api.getSession({ headers });
    if (!session) refuse(401);
    previous.current = session.session;
    return security(db, req, env, path, input, session, call);
  }
  return call(path, input);
}

export async function dispatch(req, env, transport = {}) {
  if (env.AUTH_SELF_HOSTED !== "true") return json(null, 404);
  const url = new URL(req.url),
    path = url.pathname.slice("/auth".length);
  if (!url.pathname.startsWith("/auth/") || !eligible(path, env, req.method))
    return json(null, 404);
  if (
    url.origin !== env.AUTH_ORIGIN ||
    (url.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(url.hostname))
  )
    return json(null, 403);
  if (
    !env.AUTH_SECRET ||
    env.AUTH_SECRET.length < 32 ||
    !(env.AUTH_DB?.connectionString || env.AUTH_DATABASE_URL)
  )
    return json(null, 503);
  const db = new pg.Pool({
    connectionString: env.AUTH_DB?.connectionString ?? env.AUTH_DATABASE_URL,
    max: 2,
    connectionTimeoutMillis: 5000,
  });
  try {
    return await handle(req, env, db, path, transport);
  } catch (e) {
    return e instanceof Failure
      ? json({ code: e.code }, e.status)
      : json({ code: "UNAVAILABLE" }, 503);
  } finally {
    await db.end();
  }
}
