import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";
import { randomBytes } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { randomUUID, createHash } from "node:crypto";
import { URI } from "otpauth";
import { samlResponse } from "./provider.mjs";
import { independentTests } from "./independent.mjs";
export async function tests({ origin, idp, mail, scim, restart, db, breached, checks }) {
  const base = origin + "/auth",
    pw = randomBytes(18).toString("hex"),
    email = "local@example.com";
  let pass = 0,
    fail = 0;
  function ensure(x, msg) {
    if (!x) throw Object.assign(Error("assertion failed"), { safe: msg });
  }
  async function delivered(address) {
    for (let i = 0; i < 150 && !mail.has(address); i++) await sleep(20);
    const message = mail.get(address);
    mail.delete(address);
    ensure(message, "mail missing");
    return message;
  }
  async function byCode(email, c = client()) {
    await c.ok("/email-otp/send-verification-otp", { email, type: "sign-in" });
    await c.ok("/sign-in/email-otp", { email, otp: await delivered(email) });
    return c;
  }
  // Narrow a local run to the independent flows whose names match.
  const only = process.env.AUTH_FLOW && new RegExp(process.env.AUTH_FLOW);
  async function test(name, f) {
    if (only && !only.test(name)) return;
    try {
      await db.query("DELETE FROM auth.budget");
      await f();
      console.info("PASS", name);
      pass++;
    } catch (e) {
      console.info(
        "FAIL",
        name,
        e.safe ??
          (process.env.AUTH_FLOW
            ? e.message
            : ["test exception", e.name, e.cause?.code].filter(Boolean).join(" ")),
        e.stack
          .split("\n")
          .find((l) => l.includes("flows.mjs:"))
          ?.split("flows.mjs:")[1],
      );
      fail++;
    }
  }
  for (const [name, refused] of checks)
    await test(name, async () => ensure(!refused, String(refused).replaceAll("\n", "; ")));
  function client(init = {}) {
    const cookies = { ...init },
      scope = {};
    async function hit(path, body, custom = {}, method = body ? "POST" : "GET") {
      let headers = { origin, ...scope, cookie: Object.values(cookies).join("; "), ...custom };
      if (body && !(body instanceof URLSearchParams)) {
        headers["content-type"] ??= "application/json";
        body = JSON.stringify(body);
      }
      let r = await fetch(base + path, {
        method,
        headers,
        body,
        redirect: "manual",
        signal: AbortSignal.timeout(15000),
      });
      for (let s of r.headers.getSetCookie()) {
        let c = s.split(";")[0];
        cookies[c.split("=")[0]] = c;
      }
      let text = await r.text(),
        data;
      try {
        data = JSON.parse(text);
      } catch {
        data = null;
      }
      let loc = new URL(r.headers.get("location") || "/", origin);
      return {
        data,
        text,
        cookies: r.headers.getSetCookie(),
        status: r.status,
        loc,
        jwt: r.headers.get("set-auth-jwt"),
        why: [
          path.split("?")[0],
          r.status,
          data?.code,
          loc.searchParams.get("error"),
          loc.searchParams
            .get("error_description")
            ?.replace(/[^a-zA-Z_ -]/g, "")
            .slice(0, 65),
        ].join(" "),
      };
    }
    async function ok(...args) {
      let r = await hit(...args);
      ensure(r.status < 300, r.why);
      return r.data ?? true;
    }
    return {
      hit,
      ok,
      cookies,
      scope,
      session: async () => (await hit("/get-session")).data?.session,
    };
  }
  await test("provider routes closed with only hosted sign-in enabled", async () => {
    const c = client();
    const headers = { "x-test-switches": "hosted-only" };
    for (const [route, body] of [
      ["/sign-in/sso", { providerId: "oidc" }],
      ["/sso/callback/oidc", null],
      ["/sso/saml2/sp/acs/saml", {}],
      ["/scim/v2/Users", null],
      ["/scim/v2/Users", {}],
    ]) {
      ensure((await c.hit(route, body, headers)).status === 404, "switch " + route);
    }
    ensure((await c.hit("/callback/google", {})).status === 404, "Google POST");
    ensure((await c.hit("/scim/v2/Groups")).status === 404, "unavailable resource");
  });
  const sign = (c) => c.ok("/sign-in/email", { email, password: pw });
  let a = client(),
    b = client(),
    codeUser = client(),
    otpEmail = "otp@example.com";
  await test("origin refusal", async () => {
    let x = await a.hit(
      "/sign-up/email",
      { email, password: pw, name: "Local" },
      { origin: "https://other.example.com" },
    );
    ensure(x.status === 403, x.why);
  });
  await test("email OTP and replay refusal", async () => {
    await codeUser.ok("/email-otp/send-verification-otp", { email: otpEmail, type: "sign-in" });
    const otp = await delivered(otpEmail);
    ensure(otp, "mail missing");
    await codeUser.ok("/sign-in/email-otp", { email: otpEmail, otp });
    ensure(await codeUser.session(), "no session");
    let c = client(),
      r = await c.hit("/sign-in/email-otp", { email: otpEmail, otp });
    ensure(r.status >= 400 && r.status < 500 && !(await c.session()), r.why);
  });
  async function link(c, org, role) {
    const user = (await c.ok("/get-session")).user;
    const principal = createHash("sha256")
        .update(origin + "\0" + user.id)
        .digest("hex"),
      person = randomUUID(),
      home = randomUUID();
    await db.query("INSERT INTO public.accounts(id,created_at,principal_id) VALUES($1,now(),$2)", [
      home,
      principal,
    ]);
    org ??= home;
    await db.query(
      "INSERT INTO public.accounts(id,created_at) VALUES($1,now()) ON CONFLICT DO NOTHING",
      [org],
    );
    await db.query(
      "INSERT INTO public.people(id,principal_id,email,created_at,age_confirmed_at,legacy_account_id) VALUES($1,$2,$3,now(),now(),$4)",
      [person, principal, user.email, home],
    );
    await db.query("INSERT INTO public.signin_links VALUES($1,$2,$3,true,false)", [
      principal,
      person,
      user.id,
    ]);
    await db.query("INSERT INTO public.memberships VALUES($1,$2,$3,now())", [
      org,
      person,
      role ??
        (["directory", "first", "saml", "enroll"].includes(user.email.split("@")[0])
          ? "viewer"
          : "owner"),
    ]);
    if (org !== home)
      await db.query("INSERT INTO public.memberships VALUES($1,$2,'owner',now())", [home, person]);
    c.scope["x-organization"] = org;
    c.scope["x-person"] = person;
    return org;
  }
  async function api(jwt, org, status, route = "profile") {
    const child = promisify(execFile)(
      "../api/.venv/bin/python",
      ["test/verify.py", origin, org, String(status), route],
      {
        env: {
          ...process.env,
          PYTHONPATH: process.cwd() + "/../api:" + process.cwd() + "/../../scripts/test_loopback",
        },
      },
    );
    child.child.stdin.end(jwt);
    try {
      await child;
    } catch (e) {
      // Only the kind of failure: the output may hold more.
      const got =
        /AssertionError: (\d+)/.exec(e.stderr)?.[1] ??
        /permission denied for (?:table|sequence) ([a-z_]+)/.exec(e.stderr)?.[1] ??
        /^(?:[a-zA-Z_.]+\.)?([a-zA-Z]+Error):/m.exec(e.stderr)?.[1] ??
        /^(\w+(?:\.\w+)*)(?::|$)/m.exec(e.stderr?.trim().split("\n").at(-1) ?? "")?.[1];
      ensure(false, "API answered " + got + " instead of " + status);
    }
  }
  let org;
  await test("JWT and organization boundary", async () => {
    org = await link(codeUser);
    const r = await codeUser.hit("/get-session");
    ensure(r.jwt && r.jwt === r.data.session.token, "missing JWT");
    const claims = JSON.parse(Buffer.from(r.jwt.split(".")[1], "base64url"));
    ensure(
      claims.emailVerified === true &&
        claims.email === otpEmail &&
        claims.sub === r.data.user.id &&
        claims.exp - claims.iat === 900,
      "claims",
    );
    await api(r.jwt, org, 200);
    ensure(
      (await codeUser.hit("/security", null, { "x-organization": randomUUID() })).status === 404,
      "wrong org",
    );
    ensure(
      (await codeUser.hit("/security", null, { "x-person": randomUUID() })).status === 403,
      "wrong person",
    );
  });
  await test("breached signup blocked by HIBP range fixture", async () => {
    let r = await client().hit("/sign-up/email", {
      email: "blocked@example.com",
      password: breached,
      name: "Mock",
    });
    ensure(r.status === 400 && r.data?.code === "PASSWORD_COMPROMISED", r.why);
  });
  await test("password signup and login", async () => {
    await a.ok("/sign-up/email", { email, password: pw, name: "Local" });
    ensure(!mail.has(email), "unexpected link");
    ensure(
      (await a.hit("/sign-in/email", { email, password: pw })).status === 403,
      "unverified password",
    );
    await a.ok("/email-otp/send-verification-otp", { email, type: "email-verification" });
    await a.ok("/email-otp/verify-email", { email, otp: await delivered(email) });
    await sign(a);
    await link(a);
    ensure((await sign(b)).user.email === email && (await b.session()), "password session");
  });
  await test("session list + revoke", async () => {
    const { sessions } = await a.ok("/security");
    ensure(sessions.length === 2 && sessions.every((x) => !x.token), "list");
    await a.ok("/security", { type: "revokeSession", id: sessions.find((x) => !x.current).id });
    ensure(!(await b.session()) && (await a.session()), "revocation");
  });
  let totp, backup, second;
  await test("TOTP enrollment + challenge", async () => {
    let en = await a.ok("/security/two-step/enroll", { password: pw });
    totp = URI.parse("otpauth://totp/Test?secret=" + en.secret);
    backup = en.backupCodes[0];
    second = en.backupCodes[1];
    await a.ok("/security", { type: "enable", code: totp.generate() });
    let c = client();
    ensure((await sign(c)).twoFactorRedirect && !(await c.session()), "challenge");
    let bad = await c.hit("/two-factor/verify-totp", { code: "wrong" });
    ensure(bad.status >= 400 && bad.status < 500 && !(await c.session()), bad.why);
    await c.ok("/two-factor/verify-totp", {
      code: totp.generate({ timestamp: Date.now() + 30000 }),
    });
    ensure(await c.session(), "totp session");
  });
  await test("enrolment URI represents the same local authenticator", async () => {
    const c = await byCode("authenticator@example.com");
    await link(c);
    const en = await c.ok("/security/two-step/enroll", {});
    ensure(
      en.uri &&
        new URL(en.uri).protocol === "otpauth:" &&
        new URL(en.uri).searchParams.get("secret") === en.secret,
      "local QR",
    );
  });
  await test("email code cannot skip second factor", async () => {
    const c = client();
    await c.ok("/email-otp/send-verification-otp", { email, type: "sign-in" });
    await c.hit("/sign-in/email-otp", { email, otp: await delivered(email) });
    ensure(!(await c.session()) && (await c.ok("/challenge")).required, "missing second factor");
  });
  await test("backup login + reuse refusal", async () => {
    let c = client(),
      d = client();
    ensure((await sign(c)).twoFactorRedirect && !(await c.session()), "challenge");
    await c.ok("/two-factor/verify-backup-code", { code: backup });
    ensure(await c.session(), "backup session");
    ensure((await sign(d)).twoFactorRedirect, "challenge");
    let r = await d.hit("/two-factor/verify-backup-code", { code: backup });
    ensure(r.status >= 400 && r.status < 500 && !(await d.session()), r.why);
  });
  const path = "/scim/v2/Users",
    cred = { authorization: "Bearer " + scim, "content-type": "application/scim+json" },
    person = {
      schemas: ["urn:ietf:params:scim:schemas:core:2.0:User"],
      externalId: "entry",
      userName: "directory@example.com",
      active: true,
    };
  if (!org) {
    org = randomUUID();
    await db.query("INSERT INTO public.accounts(id,created_at) VALUES($1,now())", [org]);
  }
  await db.query(
    "insert into signin_policy(account_id,entitled_plan,verified_domain,provider,directory) values($1,'default','example.com','saml','directory')",
    [org],
  );
  const alt = randomUUID();
  await db.query("INSERT INTO public.accounts(id,created_at) VALUES($1,now())", [alt]);
  await db.query(
    "insert into signin_policy(account_id,entitled_plan,verified_domain,provider) values($1,'default','example.com','oidc')",
    [alt],
  );
  await test("SCIM missing bearer refused", async () => {
    let x = await client().hit(path, person, { "content-type": cred["content-type"] });
    ensure(x.status === 401, x.why);
  });
  await test("SCIM create and deactivate + personal access retained", async () => {
    let c = client(),
      r = await c.hit(path, person, cred);
    ensure(r.status === 201 && r.data.active, r.why);
    let p = path + "/" + r.data.id;
    let signed = client();
    await signed.ok("/email-otp/send-verification-otp", {
      email: person.userName,
      type: "sign-in",
    });
    await signed.ok("/sign-in/email-otp", {
      email: person.userName,
      otp: await delivered(person.userName),
    });
    ensure(await signed.session(), "SCIM session missing");
    await link(signed, org);
    const jwt = (await signed.hit("/get-session")).jwt;
    await api(jwt, org, 200);
    const who = signed.scope["x-person"],
      place = randomUUID();
    await db.query(
      "INSERT INTO scenes(id,name,created_at,version,phone_owned,keep_improving,owner_id) VALUES($1,'Shared',now(),0,false,false,$2)",
      [place, org],
    );
    const home = (await db.query("SELECT legacy_account_id FROM people WHERE id=$1", [who])).rows[0]
      .legacy_account_id;
    await c.ok(
      p,
      {
        schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        Operations: [{ op: "replace", path: "active", value: false }],
      },
      cred,
      "PATCH",
    );
    ensure((await c.ok(p, null, cred)).active === false, "active");
    ensure(await signed.session(), "personal session lost");
    await api(jwt, org, 404);
    await api(jwt, home, 200);
    ensure(
      (await db.query("SELECT FROM scenes WHERE id=$1 AND owner_id=$2", [place, org])).rowCount ===
        1,
      "place lost",
    );
    const inactive = client();
    await inactive.ok("/email-otp/send-verification-otp", {
      email: person.userName,
      type: "sign-in",
    });
    await inactive.hit("/sign-in/email-otp", {
      email: person.userName,
      otp: await delivered(person.userName),
    });
    ensure(await inactive.session(), "personal sign-in unavailable");
    ensure(
      !(
        await db.query("select from memberships where account_id=$1 and person_id=$2", [
          org,
          signed.scope["x-person"],
        ])
      ).rowCount,
      "membership remained",
    );
  });
  async function start(c, providerId) {
    let s = await c.ok("/sign-in/sso", { providerId, callbackURL: origin + "/success" });
    let u = new URL(s.url);
    ensure(u.origin === idp, "mock location");
    return u;
  }
  await test("OIDC code PKCE signed ID token", async () => {
    let c = client(),
      u = await start(c, "oidc"),
      red = await fetch(u, { redirect: "manual" }),
      next = new URL(red.headers.get("location"));
    ensure(next.origin === origin, "callback origin");
    let r = await c.hit(next.href.slice(base.length));
    ensure(
      r.loc.pathname === "/success" &&
        (await c.ok("/get-session")).user.email === "oidc@example.com",
      r.why,
    );
  });
  await test("OIDC challenge preserves company and second factor", async () => {
    async function login() {
      const c = client(),
        url = await start(c, "oidc"),
        r = await fetch(url, { redirect: "manual" });
      const callback = await c.hit(r.headers.get("location").slice(base.length));
      if ((await c.ok("/challenge")).required)
        ensure(
          callback.status === 303 && callback.loc.pathname === "/scene.html",
          "second step redirect",
        );
      return c;
    }
    const c = await login();
    await link(c, alt);
    const en = await c.ok("/security/two-step/enroll", {});
    const gen = URI.parse("otpauth://totp/Test?secret=" + en.secret);
    await c.ok("/security", { type: "enable", code: gen.generate() });
    const d = await login();
    ensure(!(await d.session()) && (await d.ok("/challenge")).required, "challenge missing");
    await d.ok("/two-factor/verify-backup-code", { code: en.backupCodes[0] });
    const token = (await d.hit("/get-session")).jwt;
    ensure(token, "login missing");
    const sid = JSON.parse(Buffer.from(token.split(".")[1], "base64url")).sid;
    ensure(
      (await db.query("SELECT method FROM signin_sessions WHERE sid=$1", [sid])).rows[0]?.method ===
        "backup:sso:oidc",
      "provider missing",
    );
  });
  for (const provider of ["google", "apple"])
    await test(provider + " local callback", async () => {
      const c = client(),
        result = await c.ok("/sign-in/social", {
          provider,
          callbackURL: origin + "/success",
          disableRedirect: true,
        });
      let u = new URL(result.url);
      let params = new URLSearchParams({ state: u.searchParams.get("state"), code: randomUUID() });
      let r =
        provider === "apple"
          ? await c.hit("/callback/apple", params, { origin: "https://appleid.apple.com" })
          : await c.hit("/callback/google?" + params);
      if (provider === "apple" && r.loc.pathname === "/auth/callback/apple")
        r = await c.hit("/callback/apple" + r.loc.search);
      ensure(
        r.loc.pathname === "/success" &&
          (await c.ok("/get-session")).user.email === provider + "@example.com",
        r.why,
      );
    });
  let acs = "/sso/saml2/sp/acs/saml";
  async function fixture(kind) {
    let c = client(),
      url = await start(c, "saml");
    return { c, form: samlResponse(url, kind, base + acs) };
  }
  async function count() {
    return +(await db.query('SELECT count(*) FROM auth."session"')).rows[0].count;
  }
  async function reject(c, form) {
    let n = await count(),
      r = await c.hit(acs, form);
    ensure(
      (r.status === 400 ||
        r.status === 401 ||
        r.status === 403 ||
        (r.status === 302 && r.loc.searchParams.has("error"))) &&
        !(await c.session()) &&
        n === (await count()),
      r.why,
    );
    console.info("refusal", r.why);
  }
  for (let k of [
    "tamper",
    "audience",
    "expired",
    "comment",
    "response-only",
    ...Array.from({ length: 8 }, (_, i) => "XSW" + (i + 1)),
  ])
    await test("SAML " + k, async () => {
      let { c, form } = await fixture(k);
      await reject(c, form);
    });
  await test("SAML must stay on the verified domain", async () => {
    const { c, form } = await fixture("domain"),
      n = await count();
    await c.hit(acs, form);
    ensure(!(await c.session()) && (await count()) === n, "out of domain");
  });
  await test("SAML unsigned response with signed assertion and replay refusal", async () => {
    let { c, form } = await fixture("valid"),
      copy = client(c.cookies);
    let r = await c.hit(acs, form);
    ensure(
      r.loc.pathname === "/success" &&
        (await c.ok("/get-session")).user.email === "saml@example.com",
      r.why,
    );
    ensure((await c.ok("/get-session")).user.emailVerified, "missing signed verification");
    await restart();
    await reject(copy, form);
  });
  await test("SAML concurrent duplicate", async () => {
    let { c, form } = await fixture("valid"),
      d = client(c.cookies),
      n = await count();
    let rs = await Promise.all([c, d].map((x) => x.hit(acs, form)));
    ensure(
      rs.filter((x) => x.loc.pathname === "/success" && !x.loc.searchParams.has("error")).length ===
        1 && (await count()) === n + 1,
      "winners",
    );
  });
  await test("unverified Google profile never selects an existing or new login", async () => {
    const replies = [];
    try {
      for (const address of ["google@example.com", "unseen@example.com"]) {
        mail.unverified = address;
        const c = client();
        const login = await c.ok("/sign-in/social", {
          provider: "google",
          callbackURL: origin + "/success",
        });
        const params = new URLSearchParams({
          state: new URL(login.url).searchParams.get("state"),
          code: randomUUID(),
        });
        const r = await c.hit("/callback/google?" + params);
        ensure(
          !(await c.session()) &&
            !r.loc.searchParams.has("connect") &&
            r.loc.pathname !== "/success",
          "unverified",
        );
        replies.push([r.status, r.loc.pathname, r.loc.search]);
      }
      ensure(JSON.stringify(replies[0]) === JSON.stringify(replies[1]), "different refusal");
    } finally {
      delete mail.unverified;
    }
  });
  await test("directory address scope on create, replace and patch", async () => {
    const c = client();
    const entry = { ...person, userName: "Team@EXAMPLE.COM", externalId: randomUUID() };
    const created = await c.hit(path, entry, cred);
    ensure(created.status === 201, created.why);
    const url = path + "/" + created.data.id;
    const addresses = ["sub.example.com", "example.com.invalid", "examplecom", "exаmple.com"];
    for (const domain of addresses) {
      const address = "team@" + domain;
      const emails = [{ value: entry.userName, primary: true }, { value: address }];
      for (const [target, method, body] of [
        [path, "POST", { ...entry, externalId: randomUUID(), userName: address }],
        [
          path,
          "POST",
          { ...entry, userName: "second@example.com", externalId: randomUUID(), emails },
        ],
        [url, "PUT", { ...entry, emails }],
        [url, "PATCH", { Operations: [{ op: "replace", path: "emails", value: emails }] }],
      ]) {
        const r = await c.hit(target, body, cred, method);
        ensure([400, 403].includes(r.status), method + " domain " + r.status);
      }
    }
    const updated = await c.hit(
      url,
      { ...entry, userName: "team@example.com", displayName: "Team" },
      cred,
      "PUT",
    );
    ensure(updated.status === 200, updated.why);
  });
  await test("directory profile cannot change a login or its personal authority", async () => {
    const address = "fixed@example.com",
      c = client(),
      entry = { ...person, userName: address, externalId: randomUUID() };
    const created = await c.ok(path, entry, cred);
    const login = await byCode(address);
    const home = await link(login);
    const uid = (await login.ok("/get-session")).user.id;
    for (const other of ["other@example.com", "other@sub.example.com"]) {
      for (const [method, body] of [
        ["PUT", { ...entry, userName: other, emails: [{ value: other }] }],
        [
          "PATCH",
          {
            schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
            Operations: [{ op: "replace", path: "emails", value: [{ value: other }] }],
          },
        ],
      ]) {
        const r = await c.hit(path + "/" + created.id, body, cred, method);
        ensure([400, 403, 409].includes(r.status), "immutable " + method + " " + r.status);
        ensure((await login.ok("/get-session")).user.email === address, "address changed");
      }
      const separate = await byCode(other);
      ensure((await separate.ok("/get-session")).user.id !== uid, "distinct identities");
      ensure((await link(separate)) !== home, "distinct homes");
    }
  });
  await test("directory attaches only a verified current member and removes while frozen", async () => {
    const c = client(),
      address = "joined@example.com",
      entry = { ...person, userName: address, externalId: randomUUID() };
    const member = await byCode(address),
      home = await link(member),
      who = member.scope["x-person"];
    ensure((await c.hit(path, entry, cred)).status === 409, "nonmember attached");
    await db.query("INSERT INTO memberships VALUES($1,$2,'viewer',now())", [org, who]);
    const created = await c.hit(path, entry, cred);
    ensure(created.status === 201, created.why);
    try {
      await db.query("UPDATE accounts SET suspended_at=now(),plan='lapsed' WHERE id=$1", [org]);
      ensure(
        (await c.hit(path, { ...entry, externalId: randomUUID() }, cred)).status === 403,
        "lapsed creates",
      );
      const r = await c.hit(path + "/" + created.data.id, null, cred, "DELETE");
      ensure(r.status === 204, r.why);
      ensure(
        !(
          await db.query("SELECT FROM memberships WHERE account_id=$1 AND person_id=$2", [org, who])
        ).rowCount,
        "membership",
      );
      ensure(
        (
          await db.query("SELECT FROM memberships WHERE account_id=$1 AND person_id=$2", [
            home,
            who,
          ])
        ).rowCount === 1 && (await member.session()),
        "personal access",
      );
    } finally {
      await db.query("UPDATE accounts SET suspended_at=NULL,plan='default' WHERE id=$1", [org]);
    }
  });
  await test("directory accepts replacement deactivation after a lapse", async () => {
    const c = client(),
      entry = { ...person, userName: "replaced@example.com", externalId: randomUUID() };
    const created = await c.ok(path, entry, cred);
    try {
      await db.query("UPDATE accounts SET plan='lapsed' WHERE id=$1", [org]);
      const r = await c.hit(path + "/" + created.id, { ...entry, active: false }, cred, "PUT");
      ensure(r.status === 200 && r.data.active === false, r.why);
    } finally {
      await db.query("UPDATE accounts SET plan='default' WHERE id=$1", [org]);
    }
  });
  await test("directory first company login has a single identity", async () => {
    const address = "first@example.com",
      c = client();
    const entry = await c.ok(
      path,
      { ...person, userName: address, externalId: randomUUID() },
      cred,
    );
    const uid = (await db.query('select id from auth."user" where email=$1', [address])).rows[0].id;
    const url = await start(c, "saml");
    const callback = await c.hit(acs, samlResponse(url, "first", base + acs));
    ensure(
      callback.loc.pathname === "/success" && (await c.ok("/get-session")).user.id === uid,
      callback.why,
    );
    await link(c, org);
    ensure((await c.ok("/get-session")).user.emailVerified, "verified first company sign-in");
    const jwt = (await c.hit("/get-session")).jwt;
    await db.query("UPDATE accounts SET plan='lapsed' WHERE id=$1", [org]);
    try {
      const r = await client().hit(
        path + "/" + entry.id,
        {
          schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
          Operations: [{ op: "replace", path: "active", value: false }],
        },
        cred,
        "PATCH",
      );
      ensure(r.status === 200, r.why);
      ensure(!(await c.session()), "company session");
      await api(jwt, org, 401);
    } finally {
      await db.query("UPDATE accounts SET plan='default' WHERE id=$1", [org]);
    }
  });
  await test("SAML completion requires the initiating browser", async () => {
    const { c, form } = await fixture("valid");
    await reject(client(), form);
    const other = await fixture("valid");
    await reject(other.c, form);
    ensure((await c.hit(acs, form)).loc.pathname === "/success", "original browser");
  });
  await test("require two step still allows enrolment only", async () => {
    const c = await byCode("enroll@example.com");
    await link(c, org);
    try {
      await db.query("UPDATE signin_policy SET require_two=true WHERE account_id=$1", [org]);
      ensure((await c.ok("/security")).missing === "two_step_required", "missing step");
      ensure(
        (await c.hit("/security", { type: "removePasskey", id: "missing" })).data?.code ===
          "two_step_required",
        "restricted",
      );
      const challenge = await c.ok("/security/two-step/enroll", {});
      ensure(challenge.secret, "enrolment");
    } finally {
      await db.query("UPDATE signin_policy SET require_two=false WHERE account_id=$1", [org]);
      await db.query("DELETE FROM memberships WHERE account_id=$1 AND person_id=$2", [
        org,
        c.scope["x-person"],
      ]);
    }
  });
  await test("Google and company proof require explicit fresh linking", async () => {
    for (const provider of ["google", "saml"]) {
      const c = await byCode(provider + "@example.com");
      await link(c, provider === "saml" ? org : undefined);
      const uid = (await c.ok("/get-session")).user.id;
      const action = (type) => c.hit("/security", { type, provider });
      try {
        const unlinked = await action("unlink");
        ensure(unlinked.status === 204, unlinked.why);
        async function finish(browser, url) {
          if (provider === "saml") return browser.hit(acs, samlResponse(url, "valid", base + acs));
          const params = new URLSearchParams({
            state: url.searchParams.get("state"),
            code: randomUUID(),
          });
          return browser.hit("/callback/google?" + params);
        }
        const another = client();
        const url =
          provider === "saml"
            ? await start(another, provider)
            : new URL(
                (
                  await another.ok("/sign-in/social", {
                    provider,
                    callbackURL: origin + "/success",
                  })
                ).url,
              );
        const collision = await finish(another, url);
        ensure(
          !(await another.session()) && collision.loc.searchParams.get("connect") === provider,
          collision.why,
        );
        if (provider === "saml") {
          await db.query("UPDATE signin_policy SET require_company=true WHERE account_id=$1", [
            org,
          ]);
          const mismatch = await action("link");
          ensure(mismatch.status === 200, mismatch.why);
          await c.hit(acs, samlResponse(new URL(mismatch.data.url), "independent", base + acs));
          ensure(
            !(
              await db.query('SELECT FROM auth.account WHERE "userId"=$1 AND "providerId"=$2', [
                uid,
                provider,
              ])
            ).rowCount,
            "mismatched profile",
          );
          ensure((await c.ok("/security")).missing === "company_login_required", "missing link");
          ensure((await c.hit("/security/two-step/enroll", {})).status === 403, "only link");
        }
        const expired = await action("link");
        ensure(expired.status === 200, expired.why);
        await db.query(
          "UPDATE signin_sessions SET login_at=now()-interval '6 minutes' WHERE subject=$1",
          [uid],
        );
        ensure((await finish(c, new URL(expired.data.url))).status === 403, "expired callback");
        await db.query("UPDATE signin_sessions SET login_at=now() WHERE subject=$1", [uid]);
        const attempt = await action("link");
        ensure(attempt.status === 200, attempt.why);
        const callback = await finish(c, new URL(attempt.data.url));
        ensure(callback.loc.pathname === "/scene.html", callback.why);
        ensure(
          (
            await db.query('SELECT FROM auth.account WHERE "userId"=$1 AND "providerId"=$2', [
              uid,
              provider,
            ])
          ).rowCount === 1,
          "linked identity",
        );
        if (provider === "google") {
          await db.query(
            "UPDATE signin_sessions SET login_at=now()-interval '6 minutes' WHERE subject=$1",
            [uid],
          );
          for (const verb of ["link", "unlink"])
            ensure((await action(verb)).status === 401, "stale " + verb);
        }
      } finally {
        await db.query("UPDATE signin_policy SET require_company=false WHERE account_id=$1", [org]);
        await db.query("DELETE FROM memberships WHERE account_id=$1 AND person_id=$2", [
          org,
          c.scope["x-person"],
        ]);
      }
    }
  });
  await test("mail and wrong code budgets survive minute and hour rollover", async () => {
    const c = client();
    for (const [route, body, hour, day] of [
      ["/email-otp/send-verification-otp", { email, type: "sign-in" }, 6, 20],
      ["/sign-in/email-otp", { email, otp: "invalid" }, 10, 30],
    ]) {
      await db.query("DELETE FROM auth.budget");
      for (let n = 0; n < day; n++) {
        const res = await c.hit(route, body);
        ensure(res.status !== 429 && res.status < 500, "early budget " + n);
        await db.query("UPDATE auth.budget SET starts=starts-interval '1 minute'");
        if (n + 1 === hour) {
          ensure((await c.hit(route, body)).status === 429, "hourly limit");
          ensure((await sign(client())).twoFactorRedirect, "password blocked");
        }
        if ((n + 1) % hour === 0 && n + 1 < day)
          await db.query("UPDATE auth.budget SET starts=starts-interval '1 hour'");
      }
      await db.query("UPDATE auth.budget SET starts=starts-interval '1 hour'");
      ensure((await c.hit(route, body)).status === 429, "daily limit");
      await db.query("UPDATE auth.budget SET starts=starts-interval '1 day'");
      ensure((await c.hit(route, body)).status !== 429, "expiry");
    }
    await db.query("DELETE FROM auth.budget");
  });
  await test("reset and verification reply independently of mail delivery", async () => {
    for (const route of ["/email-otp/request-password-reset", "/email-otp/send-verification-otp"]) {
      const unknown = { email: "absent@example.com", type: "email-verification" };
      const baseline = await client().hit(route, unknown);
      let release;
      mail.hold = new Promise((resolve) => {
        release = resolve;
      });
      mail.delete(email);
      try {
        const reply = await client().hit(route, { ...unknown, email });
        ensure(
          reply.status === baseline.status && reply.text === baseline.text,
          "identical replies",
        );
        if (route.includes("reset")) await delivered(email);
      } finally {
        release();
        delete mail.hold;
      }
    }
  });

  await test("Chromium CDP passkey registration + login", async () => {
    const browser = await chromium.launch({ args: ["--disable-background-networking"] });
    try {
      let page = await browser.newPage(),
        cdp = await page.context().newCDPSession(page);
      await cdp.send("WebAuthn.enable");
      await cdp.send("WebAuthn.addVirtualAuthenticator", {
        options: {
          protocol: "ctap2",
          transport: "internal",
          hasResidentKey: true,
          hasUserVerification: true,
          isUserVerified: true,
          automaticPresenceSimulation: true,
        },
      });
      await page.route(origin + "/login", (route) =>
        route.fulfill({ contentType: "text/html", body: "<title>Teloverse</title>" }),
      );
      await page.goto(origin + "/login");
      await page.context().addCookies(
        Object.values(codeUser.cookies).map((k) => ({
          name: k.split("=")[0],
          value: k.slice(k.indexOf("=") + 1),
          url: origin,
        })),
      );
      for (let register of [true, false]) {
        if (!register) {
          const security = await codeUser.ok("/security");
          ensure(!security.policy.recoveryReady, "untried key");
          ensure(
            (await codeUser.hit("/security", { type: "requireCompany", enabled: true })).status ===
              409,
            "untested recovery",
          );
          await page.context().clearCookies();
        }
        let status = await page.evaluate(
          async ({ base, register, scope }) => {
            let r = await fetch(
              base + "/passkey/generate-" + (register ? "register" : "authenticate") + "-options",
              { headers: scope },
            );
            if (!r.ok) return "options " + r.status;
            let o = await r.json(),
              publicKey = register
                ? PublicKeyCredential.parseCreationOptionsFromJSON(o)
                : PublicKeyCredential.parseRequestOptionsFromJSON(o);
            let response = await navigator.credentials[register ? "create" : "get"]({
              publicKey,
              signal: AbortSignal.timeout(8000),
            });
            let v = await fetch(
              base + "/passkey/verify-" + (register ? "registration" : "authentication"),
              {
                method: "POST",
                headers: { ...scope, "Content-Type": "application/json" },
                body: JSON.stringify({ response: response.toJSON() }),
              },
            );
            return v.ok
              ? (await (await fetch(base + "/get-session")).json())?.user.email
              : "verify " + v.status + " " + (await v.json()).code;
          },
          { base, register, scope: codeUser.scope },
        );
        ensure(status === otpEmail, String(status));
      }
    } finally {
      await browser.close();
    }
  });
  await test("email change both inboxes", async () => {
    const other = await byCode(otpEmail);
    let next = "new@example.com",
      get = async () => (await codeUser.ok("/get-session")).user;
    mail.clear();
    await codeUser.ok("/security", { type: "email", email: next });
    const lifetime = (
      await db.query(
        "SELECT extract(epoch FROM expires_at-now()) AS seconds FROM auth.email_change ORDER BY expires_at DESC LIMIT 1",
      )
    ).rows[0].seconds;
    ensure(lifetime > 0 && lifetime <= 300, "confirmation lifetime");
    const first = (await delivered(otpEmail)).slice(base.length);
    ensure(!mail.has(next) && (await get()).email === otpEmail, "first mail");
    const preview = await client().hit(first);
    ensure(
      preview.status === 200 && /method="post"/i.test(preview.text) && !mail.has(next),
      "confirmation page",
    );
    ensure((await codeUser.hit(first, new URLSearchParams())).status < 400, "first confirmation");
    ensure(
      (await codeUser.hit(first, new URLSearchParams())).status === 401,
      "reused confirmation",
    );
    const second = (await delivered(next)).slice(base.length);
    await client().hit(second);
    ensure((await get()).email === otpEmail && (await other.session()), "second mail");
    await codeUser.hit(second, new URLSearchParams());
    ensure(!(await other.session()), "other session retained");
    ensure((await get()).email === next && (await get()).emailVerified, "address change");
  });
  await test("an expired change cannot be completed by mail", async () => {
    const current = "new@example.com",
      dest = "expired@example.com";
    await codeUser.ok("/security", { type: "email", email: dest });
    const first = (await delivered(current)).slice(base.length);
    await db.query("UPDATE auth.email_change SET expires_at=now()-interval '1 minute'");
    ensure(
      (await codeUser.hit(first, new URLSearchParams())).status === 401 && !mail.has(dest),
      "expired confirmation",
    );
  });
  await test("Owner recovery policy and last passkey", async () => {
    let info = await codeUser.ok("/security");
    ensure(info.policy.recoveryReady && info.passkeys.length === 1, "recovery");
    ensure(
      (await codeUser.hit("/security", { type: "removePasskey", id: info.passkeys[0].id }))
        .status === 409,
      "last key",
    );
    await codeUser.ok("/security", { type: "requireCompany", enabled: true });
    ensure(info.policy.unlinkedMembers === 1, "unlinked count");
    ensure(
      (await codeUser.hit("/security")).data?.missing === "company_login_required",
      "policy not reported",
    );
    ensure(
      (await codeUser.hit("/security", { type: "email", email: "denied@example.com" })).status ===
        403,
      "policy not enforced",
    );
  });
  await test("stale login cannot change account, even with a refreshed JWT", async () => {
    const { user } = await a.ok("/get-session");
    await db.query(
      "UPDATE signin_sessions SET login_at=now()-interval '6 minutes' WHERE subject=$1",
      [user.id],
    );
    ensure((await a.hit("/get-session")).jwt, "jwt refresh");
    for (const type of ["password", "disable", "email"]) {
      const r = await a.hit("/security", { type });
      ensure(r.status === 401 && r.data.code === "FRESH_SIGN_IN", r.why);
    }
    const c = client();
    await sign(c);
    await c.ok("/two-factor/verify-backup-code", { code: second });
    Object.assign(c.scope, a.scope);
    a = c;
  });
  await test("password writes reject breached passwords", async () => {
    const r = await a.hit("/security", { type: "password", password: pw, next: breached });
    ensure(r.status === 400 && r.data.code === "PASSWORD_COMPROMISED", r.why);
  });
  await test("password change ends other sessions", async () => {
    const sibling = client();
    const user = (await a.ok("/get-session")).user.id;
    const clock = async () =>
      +(
        await db.query(
          "select extract(epoch from login_at) as original from signin_sessions where subject=$1 order by login_at desc limit 1",
          [user],
        )
      ).rows[0].original;
    const before = await clock();
    await db.query("INSERT INTO public.staff(person_id,role) VALUES($1,'support')", [
      a.scope["x-person"],
    ]);
    await api((await a.hit("/get-session")).jwt, a.scope["x-organization"], 200, "staff");
    await a.ok("/security", { type: "disable", password: pw });
    await api((await a.hit("/get-session")).jwt, a.scope["x-organization"], 403, "staff");
    await db.query("DELETE FROM public.staff WHERE person_id=$1", [a.scope["x-person"]]);
    await sign(sibling);
    ensure(await sibling.session(), "second session");
    await a.ok("/security", {
      type: "password",
      password: pw,
      next: randomBytes(24).toString("hex"),
    });
    ensure(!(await sibling.session()) && (await a.session()), "revocation");
    ensure((await clock()) === before, "rotated login clock");
  });
  await test("reject external callback", async () => {
    let r = await client().hit("/sign-in/sso", {
      providerId: "saml",
      callbackURL: "https://other.example.com",
    });
    ensure(r.status === 403, r.why);
  });
  await test("rate budget cannot be split over clients", async () => {
    await db.query("UPDATE auth.budget SET starts=now()-interval '2 minutes'");
    const attempt = () => client().hit("/sign-in/email", { email: "rate@example.com" });
    for (let i = 0; i < 19; i++) ensure((await attempt()).status === 400, "rate setup");
    const attempts = await Promise.all([attempt(), attempt()]);
    ensure(attempts.filter((r) => r.status === 429).length === 1, "rate race");
  });
  await test("erasure clears the address from every text column", async () => {
    const address = "purge@example.com",
      c = await byCode(address);
    await link(c);
    await c.ok("/email-otp/send-verification-otp", { email: address, type: "sign-in" });
    await delivered(address);
    const who = c.scope["x-person"];
    await db.query("UPDATE people SET deleted_at=now()-interval '8 days' WHERE id=$1", [who]);
    await db.query("SELECT auth.erase_user($1)", [who]);
    const columns = await db.query(
      "SELECT format('%I.%I',table_schema,table_name) AS relation,quote_ident(column_name) AS field FROM information_schema.columns WHERE table_schema='auth' AND data_type IN ('text','character varying','json','jsonb')",
    );
    for (const { relation, field } of columns.rows) {
      const left = await db.query(
        "SELECT FROM " + relation + " WHERE strpos(lower(" + field + "::text),$1)>0",
        [address],
      );
      ensure(!left.rowCount, "retained in " + relation + "." + field);
    }
  });
  await test("IP budget covers different addresses in parallel", async () => {
    await db.query("DELETE FROM auth.budget");
    await client().ok("/challenge");
    const result = await db.query("UPDATE auth.budget SET hits=179");
    ensure(result.rowCount === 1, "missing IP budget");
    const replies = await Promise.all(
      ["one", "two"].map((name) =>
        client().hit("/sign-in/email", { email: name + "@example.com" }),
      ),
    );
    ensure(
      replies.filter((r) => r.status === 429).length === 1 &&
        replies.filter((r) => r.status === 400).length === 1,
      "IP race",
    );
  });
  await db.query("UPDATE signin_policy SET require_company=false,require_two=false");
  await independentTests({
    test,
    client,
    ensure,
    byCode,
    link,
    start,
    db,
    mail,
    delivered,
    org,
    base,
    origin,
    directory: { path, cred, entry: person },
  });
  console.info("TOTAL", pass, "passed", fail, "failed");
  if (fail) process.exitCode = 1;
}
