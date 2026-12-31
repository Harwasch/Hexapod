import test from "node:test";
import assert from "node:assert/strict";
import pg from "pg";
import { dispatch, security, handle, limits } from "../service.mjs";
import { options } from "../options.mjs";
import { makeSender } from "../mail.mjs";
import { singleAssertion } from "../saml.mjs";
const site = "https://app.example.com";
const org = crypto.randomUUID(),
  person = crypto.randomUUID();
const scoped = { "x-person": person, "x-organization": org };
function attempt(
  input,
  { path = "/security", headers = scoped, override = {}, user = {}, fresh = false, env = {} } = {},
) {
  const info = override === null ? null : { org, person, owner: true, ...override };
  const db = {
    query: async (q, params) => {
      if (q.includes("security_info")) return { rows: [{ info }] };
      if (q.includes("fresh(")) return { rows: [{ ok: fresh }] };
      if (q.includes("remove_key")) return { rows: [{ ok: false }] };
      if (q.includes("DELETE")) return { rowCount: params[1] === "my-session" ? 1 : 0 };
      return { rows: [] };
    },
  };
  const request = new Request(site, { headers, method: input ? "POST" : "GET" });
  return security(
    db,
    request,
    env,
    path,
    input,
    { session: { id: "sid" }, user: { id: "user", ...user } },
    async (route, body) => ({ route, body }),
  );
}
test("the security adapter rejects wrong scope, suspension and denied policy", async () => {
  for (const [opts, status] of [
    [{ headers: {} }, 404],
    [{ override: null }, 404],
    [{ headers: { ...scoped, "x-organization": "wrong" } }, 404],
    [{ override: { org: crypto.randomUUID() } }, 403],
    [{ override: { person: crypto.randomUUID() } }, 403],
    [{ override: { denied: true } }, 403],
    [{ override: { suspended: true } }, 403],
    [{ override: { conflict: true } }, 409],
  ])
    await assert.rejects(attempt({ type: "revokeSession", id: "my-session" }, opts), { status });
  await assert.rejects(attempt({ type: "revokeSession", id: "other" }), { status: 404 });
  await assert.rejects(attempt({ type: "unsupported" }), { status: 400 });
  assert.equal((await attempt({ type: "revokeSession", id: "my-session" })).status, 204);
});
test("every sensitive action uses the original session clock", async () => {
  for (const type of [
    "password",
    "disable",
    "email",
    "enable",
    "removePasskey",
    "requireCompany",
    "requireTwoStep",
  ]) {
    await assert.rejects(
      attempt({ type, enabled: true }, { env: { SSO: "true" } }),
      { status: 401, code: "FRESH_SIGN_IN" },
      type,
    );
  }
  for (const path of [
    "/security/two-step/enroll",
    "/passkey/generate-register-options",
    "/passkey/verify-registration",
  ]) {
    await assert.rejects(attempt({}, { path }), { status: 401, code: "FRESH_SIGN_IN" });
  }
  await assert.rejects(attempt({ type: "email" }, { fresh: true }), { status: 403 });
  await assert.rejects(attempt({ type: "removePasskey" }, { fresh: true }), { status: 409 });
  const { body } = await attempt({ type: "password", revokeOtherSessions: false }, { fresh: true });
  assert.equal(body.revokeOtherSessions, true);
  const registration = await attempt(
    { response: {}, createSession: true },
    { fresh: true, path: "/passkey/verify-registration" },
  );
  assert.deepEqual(registration.body, { response: {} });
  for (const path of ["/security", "/security/two-step/enroll"])
    await assert.rejects(
      attempt({ type: "enable" }, { path, fresh: true, user: { twoFactorEnabled: true } }),
      { status: 409 },
    );
});
test("policy changes are Owner-only and configuration follows the switches", async () => {
  const policy = { company: "example.com", directory: "office" };
  const result = await attempt(undefined, { override: { policy } });
  assert.deepEqual((await result.json()).policy, {});
  for (const enabled of [true, "false"]) {
    await assert.rejects(attempt({ type: "requireCompany", enabled }, { fresh: true }), {
      status: 403,
    });
    await assert.rejects(
      attempt({ type: "requireTwoStep", enabled }, { fresh: true, override: { owner: false } }),
      { status: 403 },
    );
  }
  await assert.rejects(attempt({ type: "requireTwoStep", enabled: "false" }, { fresh: true }), {
    status: 403,
  });
});
test("provider and challenge restrictions run before the library", async (t) => {
  t.mock.method(pg.Pool.prototype, "query", async (q) => ({
    rowCount: 1,
    rows: q.includes("RETURNING sid") ? [] : [{ ok: false }],
  }));
  t.mock.method(pg.Pool.prototype, "connect", async () => {
    throw Error("No database");
  });
  t.mock.method(globalThis, "fetch", async () => {
    throw Error("No provider");
  });
  const key = crypto.randomUUID(),
    env = {
      AUTH_SELF_HOSTED: "true",
      SSO: "true",
      SCIM: "true",
      AUTH_ORIGIN: site,
      AUTH_SECRET: key,
      AUTH_DATABASE_URL: "postgresql://invalid.example.com/unused",
      AUTH_DIRECTORY: JSON.stringify([{ id: "directory", token: key }]),
      AUTH_SSO: JSON.stringify([{ providerId: "office", domain: "example.com" }]),
    };
  function request(route, body = {}, headers = {}, cfg = env) {
    const req = new Request(site + "/auth/" + route, {
      method: body === null ? "GET" : "POST",
      headers: { origin: site, "content-type": "application/json", ...headers },
      body: body === null ? undefined : JSON.stringify(body),
    });
    return dispatch(req, cfg);
  }
  for (const [route, body, headers, status] of [
    ["sign-in/email", {}, { origin: "https://other.example.com" }, 403],
    ["callback/apple", {}, {}, 403],
    ["sign-in/email", {}, { "content-type": "text/plain" }, 415],
    ["sign-in/email", [], {}, 400],
    ["sign-in/email", false, {}, 400],
    ["sign-in/email", 1, {}, 400],
    ["sign-in/email", { callbackURL: 3 }, {}, 403],
    ["sign-in/email", { name: "x".repeat(350000) }, {}, 413],
    ["sign-in/social", { provider: "unknown" }, {}, 400],
    ["sign-in/social", { provider: "google", idToken: {} }, {}, 400],
    ["two-factor/verify-totp", { code: "x", trustDevice: true }, {}, 400],
    ["two-factor/verify-backup-code", { code: "x" }, {}, 401],
    ["email-otp/send-verification-otp", { type: "change-email" }, {}, 400],
    ["sign-in/sso", { providerId: "office" }, {}, 403],
    ["sign-in/sso", { providerId: "unknown" }, {}, 403],
    ["sso/callback/office", null, {}, 403],
    ["sso/saml2/sp/acs/office", {}, { "content-type": "application/x-www-form-urlencoded" }, 400],
    ["scim/v2/Users", null, {}, 401],
    ["scim/v2/Users", null, { authorization: "Bearer " + key }, 403],
    ["verify-email", null, {}, 400],
    ["verify-email?token=fixture", {}, {}, 401],
    ["verify-email?token=a&token=b", null, {}, 400],
  ])
    assert.equal((await request(route, body, headers)).status, status, route);
  for (const param of ["callbackURL", "errorCallbackURL", "newUserCallbackURL"]) {
    const target = "https://other.example.com/";
    assert.equal((await request("sign-in/social", { [param]: target })).status, 403);
    assert.equal((await request("get-session?" + param + "=" + target, null)).status, 403);
  }
  for (const [settings, status] of [
    [{ AUTH_ORIGIN: "https://other.example.com" }, 403],
    [{ AUTH_SECRET: "short" }, 503],
    [{ AUTH_SECRET: undefined }, 503],
    [{ AUTH_DATABASE_URL: "" }, 503],
  ])
    assert.equal((await request("challenge", null, {}, { ...env, ...settings })).status, status);
  const empty = await dispatch(
    new Request(site + "/auth/sign-in/email", {
      method: "POST",
      headers: { origin: site, "content-type": "application/json" },
      body: "null",
    }),
    env,
  );
  assert.equal(empty.status, 400);
  const wrongPath = await dispatch(new Request(site + "/away/challenge"), env);
  assert.equal(wrongPath.status, 404);
  const result = await request("challenge", null);
  assert.equal(result.status, 200);
  assert.equal(result.headers.get("cache-control"), "no-store");
  assert.equal(result.headers.get("referrer-policy"), "no-referrer");
  assert.equal(result.headers.get("x-content-type-options"), "nosniff");
  assert.match(result.headers.get("content-security-policy"), /sandbox/);
});
test("providers, passkeys, evidence and delivery defaults", async () => {
  const config = {
    AUTH_ORIGIN: site,
    SSO: "true",
    SCIM: "true",
    AUTH_DIRECTORY: JSON.stringify([{ id: "directory", token: crypto.randomUUID() }]),
  };
  const providers = [
    { providerId: "saml", domain: "example.com", samlConfig: {} },
    { providerId: "oidc", domain: "example.com", oidcConfig: {} },
  ];
  const build = (path, env = config) => options(env, {}, null, providers, path, {});
  const settings = build("/get-session");
  assert.equal(settings.advanced.useSecureCookies, true);
  assert.equal(settings.advanced.cookiePrefix, "teloverse");
  assert.equal(settings.advanced.database.generateId, "uuid");
  assert.equal(settings.logger.disabled, true);
  assert.equal(settings.telemetry.enabled, false);
  assert.equal(settings.session.freshAge, 300);
  assert.equal(settings.session.additionalFields.loginAt.input, false);
  assert.equal(settings.session.additionalFields.method.input, false);
  assert.equal(settings.emailAndPassword.requireEmailVerification, true);
  assert.equal(settings.emailAndPassword.revokeSessionsOnPasswordReset, true);
  assert.equal(settings.emailAndPassword.minPasswordLength, 12);
  assert.equal(settings.account.accountLinking.enabled, false);
  assert.equal(settings.account.encryptOAuthTokens, true);
  assert.equal(providers[0].samlConfig.wantAssertionsSigned, true);
  assert.equal(providers[1].oidcConfig.pkce, true);
  for (const path of [
    "/sign-in/email",
    "/sign-in/email-otp",
    "/callback/google",
    "/callback/apple",
    "/sso/callback/oidc",
    "/sso/saml2/sp/acs/saml",
  ]) {
    const factor = build(path).plugins.find((x) => x.id === "two-factor");
    assert.equal(factor.hooks.after[0].matcher({ path }), true, path);
    assert.equal(factor.options.twoFactorCookieMaxAge, 300);
  }
  const plugin = (id) => settings.plugins.find((x) => x.id === id)?.options;
  assert(settings.plugins.some((x) => x.id === "have-i-been-pwned"));
  assert.equal(plugin("email-otp").storeOTP, "hashed");
  assert.equal(plugin("passkey").authenticatorSelection.userVerification, "required");
  assert.equal(plugin("passkey").authenticatorSelection.residentKey, "required");
  assert.equal(plugin("passkey").origin, site);
  assert.equal(plugin("passkey").rpID, new URL(site).hostname);
  assert.equal(plugin("jwt").jwt.expirationTime, "15m");
  assert.equal(plugin("jwt").jwt.issuer, site);
  assert.equal(plugin("jwt").jwt.audience, site);
  assert.deepEqual(
    plugin("jwt").jwt.definePayload({
      user: { emailVerified: "true", email: "a@example.com" },
      session: { id: "s" },
    }),
    { sid: "s", emailVerified: false, email: "a@example.com" },
  );
  assert.deepEqual(plugin("sso").saml, {
    clockSkew: 10000,
    allowIdpInitiated: false,
    requireTimestamps: true,
    enableInResponseToValidation: true,
  });
  assert.equal(plugin("sso").providersLimit, 0);
  for (const [providerId, email] of [
    ["other", "user@example.com"],
    ["saml", "@example.com"],
    ["saml", "bad@example.com@other"],
  ])
    assert.equal(
      (
        await plugin("sso").resolveUser({
          providerId,
          providerUser: { email, emailVerified: true },
        })
      ).action,
      "reject",
    );
  const disabled = build("/get-session", { AUTH_ORIGIN: site });
  for (const id of ["sso", "scim"]) {
    assert(settings.plugins.some((x) => x.id === id));
    assert(!disabled.plugins.some((x) => x.id === id));
  }
  for (const [path, method] of [
    ["/sign-in/email", "primary"],
    ["/two-factor/verify-totp", "totp"],
    ["/two-factor/verify-backup-code", "backup"],
    ["/passkey/verify-authentication", "passkey"],
    ["/sso/callback/oidc", "sso:oidc"],
  ]) {
    const session = await build(path).databaseHooks.session.create.before({
      userId: "u",
      method: "untrusted",
      loginAt: new Date(0),
    });
    assert.equal(session.data.method, method);
    assert(+session.data.loginAt > 0);
  }
  for (const [url, secret] of [
    ["https://mail.example.com", ""],
    ["https://name@mail.example.com", "sample"],
    ["https://:fixture@mail.example.com", "sample"],
  ])
    assert.throws(() => makeSender({ AUTH_MAIL_URL: url, AUTH_MAIL_SECRET: secret }));
});
test("SAML structural validation precedes cryptographic verification", () => {
  const signature =
    '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#"><Reference URI="#a"/></Signature>';
  const assertion =
    '<Assertion xmlns="urn:oasis:names:tc:SAML:2.0:assertion" ID="a">' +
    signature +
    "<NameID>fixture</NameID></Assertion>";
  const envelope =
    '<Response xmlns="urn:oasis:names:tc:SAML:2.0:protocol" ID="r">' + assertion + "</Response>";
  const form = (value) =>
    new URLSearchParams({
      SAMLResponse: Buffer.from(value).toString("base64"),
      RelayState: "fixture",
    });
  assert(singleAssertion(form(envelope)));
  assert(
    !singleAssertion(
      form(envelope.replaceAll("Response", "Other").replace("</Other>", "<Response/></Other>")),
    ),
  );
  assert(!singleAssertion(form(envelope.replace('ID="a"', "").replace("#a", "#"))));
  assert(!singleAssertion(form(envelope.replace('ID="a"', "").replace("#a", "#null"))));
  assert(
    !singleAssertion(
      form(
        envelope.replace(
          "</Response>",
          '<Other ID="z">' + signature.replace("#a", "#z") + "</Other></Response>",
        ),
      ),
    ),
  );
  assert(
    !singleAssertion(
      form(
        envelope
          .replace("<Signature ", '<Signature xmlns:x="http://www.w3.org/2000/09/xmldsig#" ')
          .replace('www.w3.org/2000/09/xmldsig#"><Reference', 'example.com"><x:Reference'),
      ),
    ),
  );
  for (const [before, after] of [
    ["urn:oasis:names:tc:SAML:2.0:protocol", "other"],
    ["urn:oasis:names:tc:SAML:2.0:assertion", "other"],
    ['ID="r"', 'ID="a"'],
    ['ID="r"', ""],
    ['ID="a"', ""],
    ["#a", "#r"],
    [assertion, assertion + "<Assertion/>"],
    [assertion, "<Container>" + assertion + "</Container>"],
    [assertion, assertion + "<EncryptedAssertion/>"],
    [assertion, assertion + "<Object/>"],
    [assertion, assertion + "<Response/>"],
    [assertion, assertion + "<NameID/>"],
    [signature, ""],
    [signature, signature + signature],
    ["fixture", "f<!-- split -->ixture"],
    ["http://www.w3.org/2000/09/xmldsig#", "other"],
    ["</Signature>", '<Reference URI="#a"/></Signature>'],
  ])
    assert(!singleAssertion(form(envelope.replace(before, after))), before);
  for (const field of ["SAMLResponse", "RelayState"]) {
    const duplicate = form(envelope);
    duplicate.append(field, "duplicate");
    assert(!singleAssertion(duplicate));
  }
});
test("real origins require HTTPS and provider verification is boolean", async () => {
  const origin = "http://app.example.com";
  const res = await dispatch(new Request(origin + "/auth/challenge"), {
    AUTH_ORIGIN: origin,
    AUTH_SELF_HOSTED: "true",
  });
  assert.equal(res.status, 403);
  const resolve = options(
    { AUTH_ORIGIN: site, SSO: "true" },
    {},
    null,
    [{ providerId: "work", domain: "example.com" }],
    "/sign-in/sso",
    {},
  ).plugins.find((x) => x.id === "sso").options.resolveUser;
  assert.equal(
    resolve({
      providerId: "work",
      providerUser: { email: "user@example.com", emailVerified: "false" },
    }).action,
    "reject",
  );
});

test("the library sees only the cookies and inputs for its operation", async () => {
  const env = {
    AUTH_ORIGIN: site,
    SSO: "true",
    AUTH_SSO: JSON.stringify([{ providerId: "office", domain: "example.com" }]),
  };
  const calls = [];
  const db = {
    query: async (q, params) => {
      calls.push([q, params]);
      if (q.includes('FROM "session"')) return { rows: [] };
      if (q.includes("email_change") && params)
        return { rows: params[0] ? [{ sid: "original" }] : [] };
      return { rowCount: 1, rows: [{ ok: q.includes("provider_enabled") }] };
    },
  };
  let seen;
  const cookie = "neon.other=ignored; teloverse.session_token=first; teloverse.two_factor=second";
  const run = (path, body, reply, query = "", custom = {}) =>
    handle(
      new Request(site + "/auth" + path + query, {
        method: body ? "POST" : "GET",
        headers: { origin: site, "content-type": "application/json", cookie, ...custom },
        body: body ? JSON.stringify(body) : undefined,
      }),
      env,
      db,
      path,
      { send: async () => undefined },
      () => ({
        api: { getSession: async () => null },
        handler: async (req) => {
          seen = req;
          return reply ?? Response.json({});
        },
      }),
    );
  const clean = await run(
    "/sign-in/email",
    { email: "A@example.com" },
    Response.json({ token: "sample", session: {}, ok: true }),
  );
  assert.deepEqual(await clean.json(), { ok: true });
  assert.equal(
    seen.headers.get("cookie"),
    "teloverse.session_token=first; teloverse.two_factor=second",
  );
  assert.deepEqual(
    calls.filter(([q]) => q.includes("INSERT INTO budget")).map(([, params]) => params[1]),
    [180, 20, 200, 60, 2000],
  );
  await run("/two-factor/verify-totp", { code: "synthetic" });
  assert.equal(seen.headers.get("cookie"), "teloverse.two_factor=second");
  await run("/sign-in/sso", {
    providerId: "office",
    domain: "wrong.example.com",
    email: "other@example.com",
  });
  assert.deepEqual(await seen.json(), { providerId: "office" });
  for (const path of [
    "/security",
    "/passkey/generate-register-options",
    "/security/two-step/enroll",
    "/passkey/verify-registration",
  ])
    await assert.rejects(
      run(path, path.includes("enroll") || path.includes("verify") ? {} : null),
      { status: 401 },
    );
  await assert.rejects(run("/get-session", null, Response.json({ session: {} })), { status: 401 });
  // The request was timed when it was made. Confirming needs its login to be alive.
  assert.equal((await run("/verify-email", {}, null, "?token=sample")).status, 401);
  const [asked, args] = calls.find(([q]) => q.includes('FROM "session"'));
  assert.match(asked, /WHERE id=\$1 AND "expiresAt">now\(\)/);
  assert.deepEqual(args, ["original"]);
  await assert.rejects(
    run("/callback/google", null, Response.redirect("https://other.example.com/")),
    { status: 403 },
  );
  const bad = await run(
    "/sign-in/email",
    {},
    Response.json({ code: "private detail" }, { status: 400 }),
  );
  assert.deepEqual(await bad.json(), { code: "REFUSED" });
  assert.match(
    calls.find(([q]) => q.includes("RETURNING sid"))[0],
    /DELETE FROM email_change WHERE digest=\$1 AND expires_at>now\(\)/,
  );
  const queries = [];
  await limits(
    {
      query: async (q, values) => {
        queries.push([q, values]);
        return { rowCount: 1 };
      },
    },
    "127.0.0.1",
    "a@example.com",
  );
  for (const [q] of queries) assert.match(q, /budget.hits<\$2/);
});

test("key and session queries stay with the authenticated subject", async () => {
  const work = [];
  const db = {
    query: async (q, params) => {
      work.push([q, params]);
      if (q.includes("security_info")) return { rows: [{ info: { org, person, owner: true } }] };
      if (q.includes("fresh")) return { rows: [{ ok: true }] };
      if (q.includes("FROM passkey"))
        return {
          rows: [
            { id: "first", tested: true },
            { id: "second", tested: false },
          ],
        };
      if (q.startsWith("SELECT id FROM")) return { rows: [{ id: "own" }] };
      return { rows: [{ ok: true }], rowCount: 1 };
    },
  };
  const run = (body) =>
    security(
      db,
      new Request(site, { method: body ? "POST" : "GET", headers: scoped }),
      {},
      "/security",
      body,
      { session: { id: "own" }, user: { id: "subject" } },
      null,
    );
  const data = await (await run()).json();
  assert.deepEqual(
    data.passkeys.map((x) => x.removable),
    [false, true],
  );
  assert.equal(data.sessions[0].current, true);
  await run({ type: "removePasskey", id: "other-key" });
  await run({ type: "revokeSession", id: "other-session" });
  const scopedQueries = work.filter(([q]) => /passkey|FROM "session"|remove_key/.test(q));
  assert.equal(scopedQueries.length, 4);
  for (const [q, params] of scopedQueries) {
    assert.equal(params[0], "subject");
    if (!q.includes("remove_key")) assert.match(q, /"userId"=\$1/);
    if (q.startsWith("DELETE")) assert.match(q, /AND id=\$2/);
    if (q.startsWith("SELECT id FROM")) assert.match(q, /"expiresAt">now\(\)/);
  }
});

test("company proof is consumed once, before its expiry and only with the second factor", async () => {
  const prior = { challenge: "fixture" };
  let hits = 0;
  const db = {
    query: async (q, params) => {
      assert.match(q, /DELETE FROM company_challenge WHERE digest=\$1 AND expires_at>now\(\)/);
      assert.deepEqual(params, ["fixture"]);
      return { rows: hits++ ? [] : [{ provider: "office" }] };
    },
  };
  const create = (path) =>
    options({ AUTH_ORIGIN: site }, db, null, [], path, prior).databaseHooks.session.create.before(
      {},
    );
  assert.equal((await create("/sign-in/email")).data.method, "primary");
  assert.equal(hits, 0);
  assert.equal((await create("/two-factor/verify-backup-code")).data.method, "backup:sso:office");
  assert.equal((await create("/two-factor/verify-backup-code")).data.method, "backup");
});

test("policy writes carry the actual person, org, action and boolean into the database", async () => {
  const calls = [];
  const db = {
    query: async (q, params) => {
      calls.push([q, params]);
      return { rows: [{ ok: true, info: { org, person, owner: true } }] };
    },
  };
  await security(
    db,
    new Request(site, { method: "POST", headers: scoped }),
    {},
    "/security",
    { type: "requireTwoStep", enabled: true },
    { session: { id: "mine" }, user: {} },
    null,
  );
  assert.deepEqual(
    calls.map(([, p]) => p),
    [
      ["mine", org, null, null],
      ["transfer", "mine"],
      ["mine", org, "requireTwoStep", true],
    ],
  );
});
test("confirming answers in one sentence and never extends the request", async () => {
  const deadline = new Date(Date.now() + 90000),
    path = "/verify-email";
  const run = async ({ entry = { sid: "sid", expires_at: deadline }, forward, ok = true } = {}) => {
    const added = [];
    const reply = await handle(
      new Request(site + "/auth" + path + "?token=sample", {
        method: "POST",
        headers: { origin: site, "content-type": "application/x-www-form-urlencoded" },
      }),
      { AUTH_ORIGIN: site },
      {
        query: async (q, params) => {
          if (q.startsWith("INSERT INTO email_change")) added.push(params);
          if (q.startsWith("DELETE FROM email_change")) return { rows: entry ? [entry] : [] };
          return { rowCount: 1, rows: [{ id: "sid", userId: "u" }] };
        },
      },
      path,
      { send: async () => undefined },
      (settings) => ({
        handler: async () => {
          if (forward)
            await settings.emailVerification.sendVerificationEmail({
              user: { email: "next@example.com" },
              url: site + "/auth/verify-email?token=next",
            });
          return Response.json({ status: ok, user: { id: "u" } }, { status: ok ? 200 : 400 });
        },
      }),
    );
    assert.equal(reply.headers.get("referrer-policy"), "same-origin");
    assert.match(reply.headers.get("content-security-policy"), /default-src 'none'/);
    const text = (await reply.text()).match(/<p>(.*)<\/p>/)[1];
    return [reply.status, text, added.map((params) => params[2])];
  };
  assert.deepEqual(await run({ forward: true }), [200, "Check your new inbox.", [deadline]]);
  assert.deepEqual(await run(), [200, "Email changed.", []]);
  for (const refused of [{ entry: null }, { ok: false }])
    assert.deepEqual(await run(refused), [401, "This link has expired.", []]);
});
test("email changes require a session before delivery", async () => {
  const request = new Request(site + "/auth/sign-in/email", {
    method: "POST",
    headers: { origin: site, "content-type": "application/json" },
    body: "{}",
  });
  const run = () =>
    handle(
      request,
      { AUTH_ORIGIN: site },
      { query: async () => ({ rowCount: 1 }) },
      "/sign-in/email",
      { send: async () => undefined },
      (settings) => ({
        handler: async () => {
          await settings.user.changeEmail.sendChangeEmailConfirmation({
            user: { email: "person@example.com" },
            url: site + "/auth/verify-email?token=fixture",
          });
          return Response.json({});
        },
      }),
    );
  await assert.rejects(run(), { status: 403 });
});

test("a replacement during a verification callback preserves the original evidence", async () => {
  const prior = { current: { userId: "same", loginAt: new Date(0), method: "primary" } };
  const settings = options({ AUTH_ORIGIN: site }, null, null, [], "/two-factor/verify-totp", prior);
  const result = await settings.databaseHooks.session.create.before({ userId: "same" });
  assert.equal(result.data.method, "primary");
  assert.equal(+result.data.loginAt, 0);
});

test("a login that gave up its second step keeps only its first proof and its clock", async () => {
  for (const [method, left] of [
    ["totp", "primary"],
    ["backup", "primary"],
    ["passkey", "primary"],
    ["totp:sso:work", "sso:work"],
    ["social:google", "social:google"],
  ]) {
    const current = { userId: "same", loginAt: new Date(0), method };
    const create = (lowered) =>
      options({ AUTH_ORIGIN: site }, null, null, [], "/security", {
        current,
        lowered,
      }).databaseHooks.session.create.before({ userId: "same" });
    assert.equal((await create(true)).data.method, left);
    assert.equal((await create(true)).data.loginAt, current.loginAt);
    assert.equal((await create(false)).data.method, method);
  }
});

test("organization headers must be canonical UUIDs", async () => {
  for (const id of ["-".repeat(36), "a".repeat(36)]) {
    await assert.rejects(
      attempt(undefined, { headers: { ...scoped, "x-organization": id }, override: { org: id } }),
      { status: 404 },
    );
  }
});

test("independent provider switches and exact method and resource allowlists", async () => {
  const cfg = { AUTH_SELF_HOSTED: "true", AUTH_ORIGIN: site };
  const run = (path, method, extra) =>
    dispatch(new Request(site + "/auth/" + path, { method }), { ...cfg, ...extra });
  for (const [path, method] of [
    ["sign-in/sso", "POST"],
    ["sso/saml2/sp/acs/work", "POST"],
    ["sso/callback/work", "GET"],
    ["scim/v2/Users", "GET"],
    ["scim/v2/Users/user", "PATCH"],
  ])
    assert.equal((await run(path, method)).status, 404);
  for (const [path, method] of [
    ["callback/google", "POST"],
    ["scim/v2/Groups", "GET"],
    ["scim/v2/Users/id/more", "GET"],
    ["scim/v2/Users", "DELETE"],
    ["scim/v2/Users/id", "POST"],
  ])
    assert.equal((await run(path, method, { SSO: "true", SCIM: "true" })).status, 404);
});
test("a routed IPv6 prefix has a single minute allowance", async () => {
  const groups = [];
  const db = {
    query: async (_, args) => {
      groups.push(args[0]);
      return { rowCount: 1 };
    },
  };
  for (const ip of ["2001:db8::1", "2001:0db8:0:0:1::3", "2001:db8:0:1::1"]) await limits(db, ip);
  assert.equal(groups[0], groups[1]);
  assert.notEqual(groups[0], groups[2]);
});
test("only local fixtures trust the mock issuer and signup sends no link", () => {
  for (const origin of [site, "http://localhost:5000"]) {
    const issuer = "https://identity.example.com";
    const config = options(
      { AUTH_ORIGIN: origin, SSO: "true" },
      {},
      null,
      [{ oidcConfig: { issuer } }],
      "/sign-up/email",
      {},
    );
    assert.equal(config.trustedOrigins.includes(issuer), origin.includes("localhost"));
    assert.equal(config.emailVerification.sendOnSignUp, false);
  }
});
test("Node defaults to loopback and limits by its socket peer", async (t) => {
  const { start } = await import("../node.mjs");
  const { once } = await import("node:events");
  process.env.PORT = "0";
  t.after(() => {
    delete process.env.PORT;
  });
  let peer;
  const env = { AUTH_ORIGIN: site, AUTH_PROXY_SECRET: "0".repeat(32) };
  const server = start(env, async (_, ip) => {
    peer = ip;
    return new Response("ok");
  });
  try {
    await once(server, "listening");
    const { address, port } = server.address();
    assert.equal(address, "127.0.0.1");
    await fetch("http://127.0.0.1:" + port, { headers: { "cf-connecting-ip": "192.0.2.1" } });
    assert.equal(peer, "127.0.0.1");
    const headers = {
      "x-teloverse-client": "192.0.2.1",
      "x-teloverse-proxy": env.AUTH_PROXY_SECRET,
    };
    await fetch("http://127.0.0.1:" + port, { headers });
    assert.equal(peer, "192.0.2.1");
  } finally {
    server.close();
  }
});
test("limits follow the real visitor only through our own function", async () => {
  const { visitor, through } = await import("../visitor.mjs");
  const secret = crypto.randomUUID() + crypto.randomUUID(),
    env = { AUTH_PROXY_SECRET: secret };
  const seen = (ip) =>
    new Request(site, {
      headers: {
        "cf-connecting-ip": ip,
        "x-teloverse-client": "203.0.113.9",
        "x-teloverse-proxy": "forged",
      },
    });
  // Two people behind the same function are two visitors.
  for (const ip of ["192.0.2.1", "2001:db8::7"]) {
    const headers = through(seen(ip), env);
    assert.equal(visitor(headers, env, "10.0.0.1"), ip);
    // No secret, a short one or another one opens nothing.
    for (const other of [undefined, "", "short", secret + "x", secret.toUpperCase() + "-"])
      assert.equal(visitor(headers, { AUTH_PROXY_SECRET: other }, "10.0.0.1"), "10.0.0.1");
    headers.set("x-teloverse-client", "not an address");
    assert.equal(visitor(headers, env, "10.0.0.1"), "10.0.0.1");
  }
  const weak = new Headers({ "x-teloverse-client": "192.0.2.1", "x-teloverse-proxy": "short" });
  assert.equal(visitor(weak, { AUTH_PROXY_SECRET: "short" }, "10.0.0.1"), "10.0.0.1");
  // Without a secret the function sends nothing that could be believed.
  const bare = through(seen("192.0.2.1"), {});
  assert.equal(bare.get("x-teloverse-client"), null);
  assert.equal(bare.get("x-teloverse-proxy"), null);
  // From outside, a claimed address never replaces the peer.
  assert.equal(visitor(seen("192.0.2.1").headers, env, "10.0.0.1"), "10.0.0.1");
  assert.equal(visitor(new Headers(), env), "unknown");
});
test("each site visitor has their own limits, and a claimed address changes nothing", async (t) => {
  const { onRequest } = await import("../pages.mjs");
  const buckets = [];
  t.mock.method(pg.Pool.prototype, "query", async (q, params) => {
    if (q.includes("INSERT INTO budget")) buckets.push(params[0]);
    return { rowCount: 1, rows: [{}] };
  });
  const env = {
    AUTH_SELF_HOSTED: "true",
    AUTH_ORIGIN: site,
    AUTH_SECRET: crypto.randomUUID(),
    AUTH_DATABASE_URL: "postgresql://invalid.example.com/unused",
  };
  const visit = async (headers, run) => {
    buckets.length = 0;
    assert.equal((await run(new Request(site + "/auth/challenge", { headers }))).status, 200);
    return buckets[0];
  };
  const page = (request) => onRequest({ request, env, waitUntil: () => undefined });
  const direct = (request) => dispatch(request, env, { ip: "10.0.0.1" });
  const one = await visit({ "cf-connecting-ip": "192.0.2.1" }, page);
  assert.notEqual(one, await visit({ "cf-connecting-ip": "192.0.2.2" }, page));
  assert.equal(
    one,
    await visit({ "cf-connecting-ip": "192.0.2.1", "x-teloverse-client": "192.0.2.2" }, page),
  );
  const peer = await visit({}, direct);
  assert.equal(peer, await visit({ "cf-connecting-ip": "192.0.2.1" }, direct));
  // Nothing known about the peer never turns a header into an address.
  const blank = (request) => dispatch(request, env);
  assert.equal(await visit({}, blank), await visit({ "cf-connecting-ip": "192.0.2.1" }, blank));
  // A dual-stack socket names an IPv4 visitor inside IPv6.
  const mapped = (last) => (request) => dispatch(request, env, { ip: "::ffff:192.0.2." + last });
  assert.equal(one, await visit({}, mapped(1)));
  assert.notEqual(one, await visit({}, mapped(2)));
});
test("directory credentials have only user read and write scopes", () => {
  const config = options(
    {
      AUTH_ORIGIN: site,
      SCIM: "true",
      AUTH_DIRECTORY: JSON.stringify([{ id: "company", token: crypto.randomUUID() }]),
    },
    {},
    null,
    [],
    "/scim/v2/Users",
    {},
  );
  const [{ credentials }] = config.plugins.find((p) => p.id === "scim").options.connections;
  assert.equal(credentials.length, 1);
  assert.deepEqual(credentials[0].scopes, ["scim.users.read", "scim.users.write"]);
});
