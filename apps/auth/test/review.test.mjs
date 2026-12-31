import assert from "node:assert/strict";
import test from "node:test";
import { deflateRawSync } from "node:zlib";
import { consume, remember, unlink, browserCookie } from "../provider.mjs";
import { directory, directoryIdentity } from "../directory.mjs";
import { handle, limits, security } from "../service.mjs";
import { carried, know, recognise } from "../browser.mjs";
import { singleAssertion } from "../saml.mjs";
import { options } from "../options.mjs";
const site = "https://app.example.com",
  org = crypto.randomUUID(),
  person = crypto.randomUUID();
const refuse = (status) => {
  throw Object.assign(Error("Refused"), { status });
};
test("provider consent is browser-bound, expires and is consumed once", async () => {
  const queries = [];
  const db = {
    query: async (q, values) => {
      queries.push([q, values]);
      return { rows: [] };
    },
  };
  const auth = new URL(site);
  auth.searchParams.set(
    "SAMLRequest",
    deflateRawSync('<AuthnRequest ID="fixture"/>').toString("base64"),
  );
  const headers = new Headers();
  const start = () => remember(db, auth, "work", undefined, true, headers, refuse);
  await assert.rejects(start(), { status: 403 });
  auth.searchParams.set("RelayState", "example");
  const noId = new URL(auth);
  noId.searchParams.set("SAMLRequest", deflateRawSync("<AuthnRequest/>").toString("base64"));
  await assert.rejects(remember(db, noId, "work", undefined, true, headers, refuse), {
    status: 403,
  });
  await start();
  const cookie = headers.get("set-cookie");
  assert.match(
    cookie,
    /^__Host-teloverse\.provider=[\w-]+; Path=\/; HttpOnly; Max-Age=300; SameSite=None; Secure$/,
  );
  assert.match(browserCookie("", true), /Max-Age=0;/);
  assert.match(queries[0][0], /5 minutes/);
  assert.equal(queries[0][1][2], "fixture");
  const finish = (cookie, state = "RelayState=example") =>
    consume(db, new Request(site, { headers: { cookie } }), auth, state, "work", true, refuse);
  for (const h of ["", cookie + "; " + cookie]) await assert.rejects(finish(h), { status: 403 });
  assert.equal(queries.length, 1);
  for (const state of ["", "RelayState=", "RelayState=example&RelayState=example"])
    await assert.rejects(finish(cookie, state), { status: 403 });
  assert.equal(queries.length, 1);
  await assert.rejects(finish(cookie), { status: 403 });
  assert.equal(queries[1][1][0], queries[0][1][0]);
  assert.match(
    queries[1][0],
    /DELETE FROM provider_intent WHERE digest=\$1 AND provider=\$2\s+AND expires_at>now\(\)/,
  );
  await assert.rejects(finish(cookie, "RelayState=another"), { status: 403 });
  assert.notEqual(queries[2][1][0], queries[0][1][0]);
  const other = browserCookie(crypto.randomUUID(), true);
  await assert.rejects(finish(other), { status: 403 });
  assert.notEqual(queries[3][1][0], queries[0][1][0]);
});
test("link callback checks the live user, original clock, provider and team again", async () => {
  const auth = new URL(site + "?state=example"),
    browser = new Request(auth, { headers: { cookie: browserCookie("test", true) } });
  const intent = { sid: "session", org };
  const info = { person, provider: "work" };
  let context = info;
  const db = {
    query: async (q, values) => {
      if (q.includes("DELETE")) return { rows: [intent] };
      assert.deepEqual(values, [intent.sid, org]);
      assert.match(q, /security_info\(s.id,\$2\)/);
      assert.match(q, /s.id=\$1 AND fresh\('disable',s.id\) AND u."emailVerified"/);
      return { rows: [{ info: context, id: "subject" }] };
    },
  };
  const finish = (provider = "work") => consume(db, browser, auth, "", provider, false, refuse);
  assert.equal((await finish()).user, "subject");
  for (const change of [
    { person: null },
    { suspended: true },
    { provider: "other" },
    { missing: "two_step_required" },
  ]) {
    context = { ...info, ...change };
    await assert.rejects(finish(), { status: 403 });
  }
  context = { ...info, missing: "company_login_required" };
  for (const social of ["google", "apple"]) await assert.rejects(finish(social), { status: 403 });
  context = info;
  for (const social of ["google", "apple"]) assert.equal((await finish(social)).user, "subject");
  context = { ...info, missing: "company_login_required" };
  assert.equal((await finish()).user, "subject");
});
test("unlink serializes alternatives, filters both user and provider and preserves the last method", async () => {
  const queries = [];
  let changed = 0,
    released = 0;
  const db = {
    connect: async () => ({
      release() {
        released++;
      },
      query: async (q, args) => {
        queries.push([q, args]);
        return { rowCount: changed };
      },
    }),
  };
  const run = () => unlink(db, { id: person }, "google", refuse);
  await assert.rejects(run(), { status: 409 });
  assert.equal(queries.at(-1)[0], "ROLLBACK");
  changed = 1;
  await run();
  assert.equal(released, 2);
  assert.match(queries[1][0], /id=\$1 FOR UPDATE/);
  assert.match(queries[2][0], /WHERE "userId"=\$1 AND "providerId"=\$2 AND/);
  assert.match(queries[2][0], /id=\$1 AND "emailVerified"/);
  assert.match(queries[2][0], /WHERE "userId"=\$1 AND tested/);
  assert.deepEqual(queries[2][1], [person, "google"]);
  assert.match(queries.at(-2)[0], /DELETE FROM "session" WHERE "userId"=\$1 AND/);
  assert.deepEqual(queries.at(-2)[1], [person, "google"]);
  assert.equal(queries.at(-1)[0], "COMMIT");
});
test("link and unlink require a fresh verified person and enabled provider in this organization", async () => {
  const env = {
    AUTH_ORIGIN: site,
    AUTH_SOCIAL: JSON.stringify({ google: {} }),
    SSO: "true",
    AUTH_SSO: JSON.stringify([
      { providerId: "work", domain: "example.com" },
      { providerId: "other", domain: "example.com" },
    ]),
  };
  const input = { type: "link", provider: "work" };
  const req = new Request(site, {
    method: "POST",
    headers: { "x-organization": org, "x-person": person },
  });
  const run = ({
    fresh = true,
    available = true,
    verified = true,
    config = env,
    body = input,
    passkey = false,
    missing,
  } = {}) =>
    security(
      {
        query: async (q) => ({
          rows: [
            {
              info: { org, person, provider: "work", missing },
              ok: q.includes("fresh") ? fresh : available,
            },
          ],
        }),
      },
      passkey ? new Request(site, { headers: req.headers }) : req,
      config,
      passkey ? "/passkey/generate-register-options" : "/security",
      body,
      { session: { id: "sid" }, user: { id: "u", emailVerified: verified } },
      async (route) => route,
    );
  assert.equal(await run(), "/sign-in/sso");
  assert.equal(await run({ body: { ...input, provider: "google" } }), "/link-social");
  assert.equal(
    await run({
      body: { ...input, provider: "apple" },
      config: { ...env, AUTH_SOCIAL: JSON.stringify({ apple: {} }) },
    }),
    "/link-social",
  );
  for (const type of ["link", "unlink"])
    await assert.rejects(run({ body: { ...input, type }, fresh: false }), { status: 401 });
  for (const changes of [
    { verified: false },
    { available: false },
    { config: { ...env, SSO: "false" } },
    { body: { ...input, provider: "other" } },
    { body: { ...input, provider: "google" }, config: {} },
    { body: { ...input, provider: "apple" } },
    { body: { ...input, provider: "google" }, missing: "company_login_required" },
    { missing: "two_step_required" },
    { passkey: true, missing: "company_login_required" },
  ])
    await assert.rejects(run(changes), { status: 403 });
});
test("a person can always disconnect their own connection, whatever the team or switch says", async () => {
  const run = (input, info, { fresh = true, env = {} } = {}) => {
    const removed = [];
    const query = async (q, args) => {
      if (q.startsWith("DELETE FROM account")) removed.push(args);
      return { rowCount: 1, rows: [{ info: { org, person, ...info }, ok: fresh }] };
    };
    return security(
      { query, connect: async () => ({ query, release: () => undefined }) },
      new Request(site, {
        method: "POST",
        headers: { "x-organization": org, "x-person": person },
      }),
      env,
      "/security",
      input,
      { session: { id: "sid" }, user: { id: "u" } },
      null,
    ).then((reply) => [reply.status, removed]);
  };
  const input = { type: "unlink", provider: "former" };
  for (const info of [
    {},
    { provider: "other" },
    { suspended: true },
    { missing: "company_login_required" },
    { missing: "two_step_required" },
  ])
    assert.deepEqual(await run(input, info), [204, [["u", "former"]]]);
  for (const provider of ["credential", "", undefined, {}])
    await assert.rejects(run({ ...input, provider }), { status: 400 });
  await assert.rejects(run(input, {}, { fresh: false }), { status: 401 });
  await assert.rejects(run({ type: "revokeSession" }, { suspended: true }), { status: 403 });
});
test("directory validation covers every address and only exempts actual removals", async () => {
  const token = crypto.randomUUID(),
    config = { AUTH_DIRECTORY: JSON.stringify([{ id: "d", token }]) },
    address = "one@example.com";
  let active = true;
  const db = {
    query: async (q, args) => {
      if (q.includes('SELECT u.id FROM "user"')) {
        assert.match(q, /"emailVerified"/);
        assert.match(q, /directory_scope\(\$2,u.id\)/);
        assert.match(q, /"emailVerified" AND \(\(scope->>'member'\)/);
        assert.deepEqual(args, [address, "d"]);
        return { rows: [{ id: "u" }] };
      }
      return { rows: [{ ok: active, email: address, info: { domain: "example.com" } }] };
    },
  };
  const validate = (input, method = "POST") =>
    directory(
      db,
      config,
      new Request(site, { method, headers: { authorization: "Bearer " + token } }),
      input,
      "/scim/v2/Users" + (method === "POST" ? "" : "/example"),
      refuse,
    );
  const profile = { userName: address };
  for (const value of [
    "missing",
    "a@b@example.com",
    "a@sub.example.com",
    "a@EXAMPLE.com.invalid",
    "name @example.com",
    null,
    "a".repeat(310) + "@example.com",
  ]) {
    await assert.rejects(validate({ userName: value }), { status: 403 });
    await assert.rejects(validate({ ...profile, emails: [{ value: address }, { value }] }), {
      status: 403,
    });
  }
  for (const body of [
    { userName: "other@example.com" },
    { ...profile, emails: [{ value: "other@example.com" }] },
  ])
    await assert.rejects(validate(body, "PUT"), { status: 409 });
  for (const input of [
    { Operations: [] },
    { Operations: [{ op: "replace", path: "eMails", value: [] }] },
    { Operations: [{ op: "remove", path: "active" }] },
    { Operations: [{ op: "add", value: { emails: [] } }] },
  ])
    await assert.rejects(validate(input, "PATCH"), { status: 400 });
  assert.deepEqual(
    await directoryIdentity(db, { connectionId: "d", resource: { primaryEmail: address } }),
    { action: "link", userId: "u", profile: "preserve" },
  );
  const urn = "urn:ietf:params:scim:schemas:core:2.0:User",
    applied = async (...ops) =>
      (await validate({ Operations: ops }, "PATCH")).input.Operations.map((o) => [
        o.op,
        o.path,
        o.value,
      ]);
  assert.deepEqual(
    (
      await validate({
        USERNAME: address,
        Active: "True",
        password: "x",
        groups: [],
        name: { GivenName: "One", middleName: "", other: "x" },
        nickName: "x",
        locale: null,
        externalId: null,
        [urn]: { title: "Lead" },
        eMails: { Value: address, primary: "true", display: "x" },
      })
    ).input,
    {
      schemas: [urn],
      userName: address,
      active: true,
      name: { givenName: "One" },
      title: "Lead",
      emails: [{ value: address, primary: true }],
    },
  );
  assert.deepEqual(
    await applied(
      { Op: "Add", Path: "manager", value: "x" },
      { op: "Replace", path: urn + ":name.FAMILYNAME", value: ["Two"] },
      { value: { title: "", "name.givenName": null, "roles.x": 1, displayName: "New" } },
      { op: "Remove", path: "locale" },
    ),
    [
      ["replace", "name.familyName", "Two"],
      ["remove", "title", undefined],
      ["remove", "name.givenName", undefined],
      ["replace", "displayName", "New"],
      ["remove", "locale", undefined],
    ],
  );
  assert.deepEqual(await applied({ op: "add", path: "groups", value: [] }), []);
  for (const [input, method] of [
    [{ ...profile, USERNAME: address }, "POST"],
    [{ ...profile, [urn + ":userName"]: address }, "PUT"],
    [{ ...profile, active: "no" }, "PUT"],
    [{ ...profile, emails: null }, "PUT"],
    [{ ...profile, 'emails[type eq "work"].value': address }, "PUT"],
    [{ Operations: [{ op: "add", path: "active", value: null }] }, "PATCH"],
    [{ Operations: [{ op: "remove", path: 'emails[type eq "work"]' }] }, "PATCH"],
    [{ Operations: [{ op: "remove", path: "externalId" }] }, "PATCH"],
    [{ Operations: [{ op: "remove" }] }, "PATCH"],
    [{ Operations: [{ op: "move", path: "title", value: "x" }] }, "PATCH"],
    [{ Operations: [{ op: "add", path: 5, value: "x" }] }, "PATCH"],
  ])
    await assert.rejects(validate(input, method), { status: 400 }, JSON.stringify(input));
  for (const [value, status] of [
    ["other@example.com", 409],
    ["one@elsewhere.example", 403],
  ])
    for (const path of ["userName", "emails", "emails.value", 'emails[type eq "work"].value'])
      await assert.rejects(
        applied({ op: "add", path, value: path === "emails" ? [{ value }] : value }),
        { status },
      );
  // Only a removal passes on a lapsed plan, and nothing else in its request does.
  active = false;
  const change = { op: "replace", path: "active", value: false },
    only = {
      deactivate: true,
      input: {
        schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        Operations: [change],
      },
    };
  await validate({}, "DELETE");
  for (const [input, method] of [
    [{ ...profile, active: false }, "PUT"],
    [{ userName: "other@example.com", active: " False " }, "PUT"],
    ...[
      [change],
      [{ op: "Replace", path: "ACTIVE", value: "False" }],
      [{ op: "add", value: { active: [false], name: "Name" } }],
      [
        { op: "add", path: urn + ":active", value: false },
        { op: "add", path: "x", value: 1 },
      ],
      [change, change],
      [change, { ...change, value: true }],
    ].map((Operations) => [{ Operations }, "PATCH"]),
  ])
    assert.deepEqual(await validate(input, method), only);
  for (const query of [{ ...profile, active: true }, profile])
    await assert.rejects(validate(query, "PUT"), { status: 403 });
  await assert.rejects(validate({ ...profile, active: false }), { status: 403 });
  for (const op of [
    { ...change, op: "remove" },
    { ...change, path: "other" },
    { ...change, value: true },
  ])
    await assert.rejects(validate({ Operations: [op] }, "PATCH"), { status: 403 });
});
test("per-address reservations count each code route separately from other ways in", async () => {
  const q = [];
  const db = {
    query: async (sql, values) => {
      q.push([sql, values]);
      return { rows: [{ starts: "window" }], rowCount: 1 };
    },
  };
  const run = (path) => limits(db, "127.0.0.1", "user@example.com", path);
  await run("/sign-in/email");
  const password = q[1][1][0];
  for (const path of [
    "/email-otp/send-verification-otp",
    "/email-otp/request-password-reset",
    "/sign-in/email-otp",
    "/email-otp/verify-email",
    "/email-otp/reset-password",
  ]) {
    q.length = 0;
    const send = path.includes("send") || path.includes("request");
    const refund = await run(path);
    assert.deepEqual(
      q.map(([, args]) => args.slice(1)),
      [
        [180, 60],
        [20, 60],
        [send ? 6 : 10, 3600],
        [send ? 20 : 30, 86400],
        [send ? 20 : 60, 3600],
        [send ? 60 : 200, 86400],
      ],
    );
    assert.notEqual(q[1][1][0], password);
    assert.equal(new Set(q.map(([, args]) => args[0])).size, 6);
    await refund();
    assert.equal(q.length, send ? 6 : 10);
    if (!send) assert.match(q[6][0], /starts=\$2 AND hits>0/);
  }
});
test("one network, one address and one known browser are counted apart", async () => {
  const windows = async (path, ip, email, known) => {
    const seen = new Map();
    await limits(
      {
        query: async (_, [key, cap, seconds]) => {
          seen.set(key, [cap, seconds]);
          return { rowCount: 1, rows: [{ starts: "now" }] };
        },
      },
      ip,
      email,
      path,
      known,
    );
    return seen;
  };
  const shared = (a, b) => [...a.keys()].filter((key) => b.has(key)).map((key) => a.get(key));
  for (const [path, near, total] of [
    ["/sign-in/email-otp", [20, 10, 30], [60, 200]],
    ["/email-otp/send-verification-otp", [20, 6, 20], [20, 60]],
    ["/sign-in/email", [20, 200], [60, 2000]],
  ]) {
    const caps = (list) => list.map(([cap]) => cap);
    const one = await windows(path, "192.0.2.1", "a@example.com");
    assert.deepEqual(caps(shared(one, await windows(path, "192.0.2.2", "a@example.com"))), total);
    assert.deepEqual(caps(shared(one, await windows(path, "192.0.2.1", "b@example.com"))), [180]);
    const known = await windows(path, "192.0.2.1", "a@example.com", "browser");
    assert.deepEqual(caps([...known.values()]), [180, ...near]);
    assert.deepEqual(caps(shared(one, known)), [180]);
    const other = await windows(path, "192.0.2.1", "a@example.com", "second");
    assert.deepEqual(caps(shared(known, other)), [180]);
    // Guessing codes at the highest allowance for a whole year stays under one in a thousand.
    if (path === "/sign-in/email-otp") {
      const daily = Math.max(...[...one.values()].filter(([, s]) => s === 86400).map(([c]) => c));
      const { otpLength } = options({ AUTH_ORIGIN: site }, {}, null, [], path, {}).plugins.find(
        (p) => p.id === "email-otp",
      ).options;
      assert((daily * 366) / 10 ** otpLength < 0.001);
    }
  }
});
test("every other address route keeps one limit a minute", async () => {
  const caps = [];
  const db = {
    query: async (_, params) => {
      caps.push(params.slice(1));
      return { rowCount: 1 };
    },
  };
  await limits(db, "192.0.2.1", "a@example.com", "/sign-up/email");
  assert.deepEqual(caps, [
    [180, 60],
    [20, 60],
  ]);
});
test("a known browser needs our own signature, its person and a live record", async () => {
  const env = { AUTH_SECRET: crypto.randomUUID() },
    headers = new Headers(),
    calls = [];
  let rowCount = 1;
  const db = {
    query: async (q, params) => {
      calls.push([q, params]);
      return { rowCount };
    },
  };
  await know(db, "sid", "previous", env, true, headers);
  const cookie = headers.get("set-cookie");
  assert.match(
    cookie,
    /^__Host-teloverse\.known=[\w-]{32}\.[\w-]{43}; Path=\/; HttpOnly; Max-Age=15552000; SameSite=Lax; Secure$/,
  );
  assert.deepEqual(calls[0][1].slice(1), ["sid", 180]);
  assert.deepEqual(calls[1][1], ["previous"]);
  const sent = cookie.split(";")[0];
  const read = (value, settings = env) =>
    carried(new Request(site, { headers: { cookie: value } }), settings, true);
  assert.equal(read(sent), calls[0][1][0]);
  assert(!sent.includes(calls[0][1][0]));
  for (const wrong of [
    "",
    sent + "; " + sent,
    sent.split(".").slice(0, -1).join("."),
    sent.replace("known=", "known=x"),
    sent.slice(0, -2),
  ])
    assert.equal(read(wrong), null);
  assert.equal(read(sent, { AUTH_SECRET: crypto.randomUUID() }), null);
  assert.equal(await recognise(db, "key", " A@Example.com "), "key");
  assert.match(calls.at(-1)[0], /b.digest=\$1 AND b.expires_at>now\(\) AND u.email=\$2/);
  assert.deepEqual(calls.at(-1)[1], ["key", "a@example.com"]);
  rowCount = 0;
  assert.equal(await recognise(db, "key", "a@example.com"), null);
  const none = new Headers();
  await know(db, "gone", null, env, true, none);
  assert.equal(none.get("set-cookie"), null);
});
test("code requests queue the lookup itself after replying and sweep expired counters", async (t) => {
  t.mock.method(Math, "random", () => 0);
  const events = [],
    queries = [],
    tasks = [];
  const db = {
    query: async (q) => {
      queries.push(q);
      return { rowCount: 1 };
    },
  };
  const path = "/email-otp/request-password-reset";
  const r = await handle(
    new Request(site + "/auth" + path, {
      method: "POST",
      headers: { origin: site, "content-type": "application/json" },
      body: JSON.stringify({ email: "hello@example.com" }),
    }),
    { AUTH_ORIGIN: site },
    db,
    path,
    { send: async () => events.push("mail"), after: (task) => tasks.push(task) },
    (settings) => ({
      handler: async () => {
        events.push("lookup");
        await settings.plugins
          .find((p) => p.id === "email-otp")
          .options.sendVerificationOTP({ email: "hello@example.com" });
        return Response.json({ success: true });
      },
    }),
  );
  events.push("reply");
  assert.equal(r.status, 200);
  assert.deepEqual(events, ["reply"]);
  await tasks[0]();
  assert.deepEqual(events, ["reply", "lookup", "mail"]);
  for (const name of [
    "budget",
    "email_change",
    "company_challenge",
    "provider_intent",
    "known_browser",
  ])
    assert(
      queries.some(
        (sql) => sql.startsWith("DELETE FROM " + name + " WHERE") && sql.includes("now()"),
      ),
    );
});
test("only an explicit Google intent enables linking and directory requests preserve other sessions", async () => {
  const config = (path, previous = {}) =>
    options({ AUTH_ORIGIN: site }, {}, null, [], path, previous);
  const auth = config("/callback/google", { google: true });
  assert.equal(auth.account.accountLinking.enabled, true);
  assert.equal(auth.account.accountLinking.disableImplicitLinking, true);
  assert.equal(config("/callback/apple", { apple: true }).account.accountLinking.enabled, true);
  assert.equal(config("/sign-in/social").account.accountLinking.enabled, false);
  assert.equal(await config("/scim/v2/Users/id").databaseHooks.session.delete.before(), false);
});

test("the response and its sole assertion confirm the same company login request", async () => {
  const subject = '<SubjectConfirmationData InResponseTo="request"/>';
  const response =
    '<Response xmlns="urn:oasis:names:tc:SAML:2.0:protocol" ID="r" InResponseTo="request">' +
    '<Assertion xmlns="urn:oasis:names:tc:SAML:2.0:assertion" ID="a">' +
    '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#"><Reference URI="#a"/></Signature>' +
    "<NameID>member@example.com</NameID>" +
    subject +
    "</Assertion></Response>";
  const form = (xml) =>
    new URLSearchParams({
      SAMLResponse: Buffer.from(xml).toString("base64"),
      RelayState: "fixture",
    });
  assert(singleAssertion(form(response), "request"));
  for (const invalid of [
    response.replace(subject, subject + subject),
    response.replace(subject, subject.replace("request", "other")),
    response.replace("request", "other"),
    response.replace(subject, "").replace("</Response>", subject + "</Response>"),
  ]) {
    assert(!singleAssertion(form(invalid), "request"));
  }
  const req = new Request(site, { headers: { cookie: browserCookie("sample", true) } });
  const finish = (id) =>
    consume(
      { query: async () => ({ rows: [{ request_id: id }] }) },
      req,
      new URL(site),
      form(response),
      "work",
      true,
      refuse,
    );
  await finish("request");
  for (const id of [null, "other"]) await assert.rejects(finish(id), { status: 403 });
});
