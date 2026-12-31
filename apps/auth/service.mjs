import { remember, consume, browserCookie, unlink } from "./provider.mjs";
import { reserve, sends } from "./budgets.mjs";
import { carried, recognise, know, keep } from "./browser.mjs";
import { directory } from "./directory.mjs";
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
// The browser sends its origin with the button's form only when the page may
// name itself as the source. One short sentence answers, never raw data.
function page(content, status = 200) {
  return new Response(
    '<!doctype html><html lang="en"><meta name="viewport" content="width=device-width"><meta name="referrer" content="same-origin"><title>Confirm email</title>' +
      content,
    {
      status,
      headers: {
        ...privacy,
        "Referrer-Policy": "same-origin",
        "Content-Type": "text/html; charset=utf-8",
        "Content-Security-Policy":
          "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
      },
    },
  );
}
const expired = () => page("<p>This link has expired.</p>", 401);
function eligible(path, env, method) {
  if (env.SSO === "true") {
    if (path === "/sign-in/sso" || /^\/sso\/saml2\/sp\/acs\/[\w-]+$/.test(path))
      return method === "POST";
    if (/^\/sso\/callback\/[\w-]+$/.test(path)) return method === "GET";
  }
  if (env.SCIM === "true" && /^\/scim\/v2\/Users(?:\/[\w-]+)?$/.test(path))
    return (
      path === "/scim/v2/Users" ? ["GET", "POST"] : ["GET", "PATCH", "PUT", "DELETE"]
    ).includes(method);
  if (path === "/callback/apple") return ["GET", "POST"].includes(method);
  if (path === "/callback/google") return method === "GET";
  return (
    routes.get(path) === method ||
    (["/security", "/verify-email"].includes(path) && method === "POST")
  );
}
const digest = (value) => createHash("sha256").update(value).digest("hex");
function challenge(cookies) {
  const pair = cookies
    .map((c) => c.split(";")[0].trim())
    .find((c) => /^(?:__Secure-)?teloverse\.two_factor=.+/.test(c));
  return pair ? digest(pair) : null;
}
export async function limits(db, ip, email, path, known) {
  return reserve(db, ip, email, path, refuse, known);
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
      // A team's state never holds a person to their own connection.
      (info.suspended && req.method !== "GET" && input.type !== "unlink")
    )
      refuse(403);
    return info;
  }
  const info = await context();
  if (info.missing && (req.method !== "GET" || path !== "/security")) {
    const allowed =
      (input.type === "unlink" && path === "/security") ||
      (info.missing === "company_login_required"
        ? input.type === "link" && input.provider === info.provider && path === "/security"
        : info.missing === "two_step_required" &&
          (path === "/security/two-step/enroll" ||
            input.type === "enable" ||
            path.startsWith("/passkey/")));
    if (!allowed) refuse(403, info.missing);
  }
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
      uri: data.totpURI,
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
    const { rows: linked } = await db.query(
      `SELECT DISTINCT "providerId" AS name FROM account
       WHERE "userId"=$1 AND "providerId"<>'credential' ORDER BY 1`,
      [user.id],
    );
    if (info.policy) {
      if (env.SSO !== "true") {
        delete info.policy.company;
        delete info.policy.unlinkedMembers;
      }
      if (env.SCIM !== "true") delete info.policy.directory;
    }
    return json({
      person,
      org,
      missing: info.missing,
      provider: env.SSO === "true" ? info.provider : undefined,
      twoStep: user.twoFactorEnabled === true,
      policy: info.policy,
      connections: linked.map((entry) => entry.name),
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
    case "unlink":
      if (!input.provider || typeof input.provider !== "string" || input.provider === "credential")
        refuse(400);
      await fresh(db, "disable", s.id);
      await unlink(db, user, input.provider, refuse);
      break;
    case "link": {
      const provider = input.provider;
      if (!provider || typeof provider !== "string") refuse(400);
      const social = ["google", "apple"].includes(provider);
      if (social) {
        if (!JSON.parse(env.AUTH_SOCIAL ?? "{}")[provider]) refuse(403);
      } else {
        const entry =
          env.SSO === "true" &&
          JSON.parse(env.AUTH_SSO ?? "[]").find((x) => x.providerId === provider);
        if (
          !entry ||
          provider !== info.provider ||
          !(await db.query("SELECT provider_enabled($1,$2) AS ok", [provider, entry.domain]))
            .rows[0]?.ok
        )
          refuse(403);
      }
      await fresh(db, "disable", s.id);
      if (!user.emailVerified) refuse(403);
      const callbackURL = env.AUTH_ORIGIN + "/scene.html";
      return call(
        social ? "/link-social" : "/sign-in/sso",
        social
          ? { provider, callbackURL, disableRedirect: true }
          : { providerId: provider, callbackURL },
        undefined,
        { provider, sid: s.id, org },
      );
    }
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
      .filter((x) => /^(?:__Secure-)?teloverse\.(?!known=)/.test(x));
    headers.set("cookie", cookies.join("; "));
    if (req.headers.has("origin")) headers.set("origin", req.headers.get("origin"));
  } else headers.set("authorization", req.headers.get("authorization") ?? "");
  const raw = await read(req),
    confirm = path === "/verify-email",
    form = acs || apple;
  const type = req.headers.get("content-type")?.split(";")[0].trim().toLowerCase();
  if (
    req.method === "POST" &&
    !scim &&
    !(confirm && type === "application/x-www-form-urlencoded") &&
    type !== (form ? "application/x-www-form-urlencoded" : "application/json")
  )
    refuse(415);
  let input = {};
  if (raw && !form && !confirm) {
    try {
      input = JSON.parse(raw);
    } catch {
      refuse(400);
    }
    if (!input || Array.isArray(input) || typeof input !== "object") refuse(400);
  }
  const address = typeof input.email === "string" ? input.email : null;
  const browser = scim ? null : carried(req, env, url.protocol === "https:");
  const refund = await limits(
    db,
    transport.ip ?? "unknown",
    address,
    path,
    await recognise(db, browser, address),
  );
  if (Math.random() < 0.01) {
    await db.query("DELETE FROM budget WHERE starts<now()-interval '1 day'");
    await db.query("DELETE FROM company_challenge WHERE expires_at<now()");
    await db.query("DELETE FROM provider_intent WHERE expires_at<now()");
    await db.query("DELETE FROM email_change WHERE expires_at<now()");
    await db.query("DELETE FROM known_browser WHERE expires_at<now()");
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
  let deactivate = false;
  if (scim) ({ input, deactivate } = await directory(db, env, req, input, path, refuse));
  // Apple posts its answer. The library turns that into the GET that finishes it.
  const callback = path.startsWith("/sso/") || (path.startsWith("/callback/") && !apple);
  const providerId = path.split("/").pop();
  const intent = callback ? await consume(db, req, url, raw, providerId, acs, refuse) : null;
  const previous = {
    google: !!intent?.user && providerId === "google",
    apple: !!intent?.user && providerId === "apple",
    async resolve(provider, address) {
      if (intent?.user)
        return intent.email === address
          ? { action: "link", userId: intent.user, profile: "preserve" }
          : { action: "reject", code: "ADDRESS_MISMATCH" };
      const {
        rows: [{ uid, closed }],
      } = await db.query(
        `SELECT first_company($1,$2) AS uid,EXISTS(SELECT FROM "user" u JOIN account a ON a."userId"=u.id
           WHERE u.email=$1 AND a."providerId"=$2 AND NOT company_member(u.id,$2)) AS closed`,
        [address, provider],
      );
      if (closed) return { action: "reject", code: "NOT_A_MEMBER" };
      return uid ? { action: "link", userId: uid, profile: "preserve" } : { action: "continue" };
    },
  };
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
    if (tokens.length !== 1 || !tokens[0]) refuse(400);
    if (req.method === "GET")
      return page('<form method="post"><button>Confirm email</button></form>');
    url.search = "";
    url.searchParams.set("token", tokens[0]);
    const {
      rows: [entry],
    } = await db.query(
      "DELETE FROM email_change WHERE digest=$1 AND expires_at>now() RETURNING sid,expires_at",
      [digest(tokens[0])],
    );
    if (!entry) return expired();
    // The request itself needed a fresh login. Its five minutes cover both
    // mails, as long as the login that asked is still signed in.
    previous.confirming = entry.sid;
    previous.deadline = entry.expires_at;
    previous.current = (
      await db.query(
        'SELECT id,"userId","loginAt",method FROM "session" WHERE id=$1 AND "expiresAt">now()',
        [entry.sid],
      )
    ).rows[0];
    if (!previous.current) return expired();
    headers.delete("cookie");
  }
  const send = transport.send ?? makeSender(env);
  async function deliver(message) {
    if (message.url) {
      previous.forwarded = true;
      const sid = previous.confirming ?? previous.current?.id;
      if (!sid) refuse(403);
      const token = new URL(message.url).searchParams.get("token");
      await db.query(
        "INSERT INTO email_change VALUES($1,$2,coalesce($3,now()+interval '5 minutes'))",
        [digest(token), sid, previous.deadline],
      );
    }
    if (transport.after && !sends(path)) return transport.after(() => send(message));
    return send(message);
  }
  const auth = createAuth(options(env, db, deliver, providers, path, previous));
  async function call(route, body, project, link) {
    const target = new URL("/auth" + route, origin);
    if (route === path) target.search = url.search;
    headers.set("content-type", type ?? "application/json");
    const reply = await auth.handler(
      new Request(target, {
        method: confirm ? "GET" : deactivate ? "PATCH" : req.method,
        headers,
        body: confirm ? undefined : form ? raw : raw ? JSON.stringify(body) : undefined,
      }),
    );
    const out = new Headers(privacy);
    if (intent) out.append("set-cookie", browserCookie("", url.protocol === "https:"));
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
      if (
        callback &&
        !url.searchParams.has("error") &&
        /^(account_not_linked|account not linked)$/.test(dest.searchParams.get("error"))
      ) {
        out.set("location", origin + "/scene.html?connect=" + encodeURIComponent(providerId));
        return new Response(null, { status: 303, headers: out });
      }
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
    if (link || (route === "/sign-in/sso" && data?.url))
      await remember(
        db,
        data.url,
        link?.provider ?? input.providerId,
        link,
        url.protocol === "https:",
        out,
        refuse,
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
  async function known(reply) {
    if (previous.made)
      await know(db, previous.made, browser, env, url.protocol === "https:", reply.headers);
    return reply;
  }
  if (protectedPaths.has(path)) {
    const session = await auth.api.getSession({ headers });
    if (!session) refuse(401);
    previous.current = session.session;
    previous.lowered = path === "/security" && input.type === "disable";
    return known(await security(db, req, env, path, input, session, call));
  }
  if (sends(path) && transport.after) {
    if (
      typeof input.email !== "string" ||
      input.email.length > 320 ||
      !/^\S+@[^@\s]+$/.test(input.email)
    )
      refuse(400);
    // Queue the entire lookup, OTP creation and delivery for both outcomes.
    transport.after(() => call(path, input));
    return json({ success: true });
  }
  if (path === "/sign-out" && browser) await keep(db, browser);
  const result = await known(await call(path, input));
  if (confirm) {
    if (!result.ok) return expired();
    return page(previous.forwarded ? "<p>Check your new inbox.</p>" : "<p>Email changed.</p>");
  }
  if (result.ok) await refund();
  return result;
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
    ...(["test", "live"].includes(env.BILLING)
      ? { options: "-c teloverse.billing=" + env.BILLING }
      : {}),
    max: 2,
    connectionTimeoutMillis: 5000,
  });
  const tasks = [];
  const pending = transport.defer
    ? {
        ...transport,
        after: (task) => {
          tasks.push(task);
        },
      }
    : transport;
  try {
    return await handle(req, env, db, path, pending);
  } catch (e) {
    return e instanceof Failure
      ? json({ code: e.code }, e.status)
      : json({ code: "UNAVAILABLE" }, 503);
  } finally {
    if (tasks.length)
      transport.defer(async () => {
        try {
          for (const task of tasks) await task();
        } catch {
          console.error("Sign-in delivery unavailable");
        } finally {
          await db.end();
        }
      });
    else await db.end();
  }
}
