import { chromium } from "playwright";
import { randomBytes } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { randomUUID, createHash } from "node:crypto";
import { URI } from "otpauth";
import { samlResponse } from "./provider.mjs";
export async function tests({ origin, idp, mail, scim, restart, db, breached }) {
  const base = origin + "/auth",
    pw = randomBytes(18).toString("hex"),
    email = "local@example.com";
  let pass = 0,
    fail = 0;
  function ensure(x, msg) {
    if (!x) throw Object.assign(Error("assertion failed"), { safe: msg });
  }
  async function test(name, f) {
    try {
      await f();
      console.info("PASS", name);
      pass++;
    } catch (e) {
      console.info(
        "FAIL",
        name,
        e.safe ?? "test exception",
        e.stack
          .split("\n")
          .find((l) => l.includes("flows.mjs:"))
          ?.split("flows.mjs:")[1],
      );
      fail++;
    }
  }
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
    const otp = mail.get(otpEmail);
    ensure(otp, "mail missing");
    await codeUser.ok("/sign-in/email-otp", { email: otpEmail, otp });
    ensure(await codeUser.session(), "no session");
    let c = client(),
      r = await c.hit("/sign-in/email-otp", { email: otpEmail, otp });
    ensure(r.status >= 400 && r.status < 500 && !(await c.session()), r.why);
  });
  async function link(c, org = randomUUID()) {
    const user = (await c.ok("/get-session")).user;
    const principal = createHash("sha256")
        .update(origin + "\0" + user.id)
        .digest("hex"),
      person = randomUUID();
    await db.query(
      "INSERT INTO public.accounts(id,created_at) VALUES($1,now()) ON CONFLICT DO NOTHING",
      [org],
    );
    await db.query(
      "INSERT INTO public.people(id,principal_id,email,created_at,age_confirmed_at) VALUES($1,$2,$3,now(),now())",
      [person, principal, user.email],
    );
    await db.query("INSERT INTO public.signin_links VALUES($1,$2,$3,true,false)", [
      principal,
      person,
      user.id,
    ]);
    await db.query("INSERT INTO public.memberships VALUES($1,$2,$3,now())", [
      org,
      person,
      user.email === "directory@example.com" ? "viewer" : "owner",
    ]);
    c.scope["x-organization"] = org;
    c.scope["x-person"] = person;
    return org;
  }
  async function api(jwt, org, status) {
    const child = promisify(execFile)(
      "../api/.venv/bin/python",
      ["test/verify.py", origin, org, String(status)],
      { env: { ...process.env, PYTHONPATH: process.cwd() + "/../api" } },
    );
    child.child.stdin.end(jwt);
    await child;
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
    ensure(
      (await a.hit("/sign-in/email", { email, password: pw })).status === 403,
      "unverified password",
    );
    await a.ok("/email-otp/send-verification-otp", { email, type: "email-verification" });
    await a.ok("/email-otp/verify-email", { email, otp: mail.get(email) });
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
  await test("email code cannot skip second factor", async () => {
    const c = client();
    await c.ok("/email-otp/send-verification-otp", { email, type: "sign-in" });
    await c.hit("/sign-in/email-otp", { email, otp: mail.get(email) });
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
  await test("SCIM create and deactivate + single-source session ended", async () => {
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
      otp: mail.get(person.userName),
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
    await db.query(
      "UPDATE memberships SET role=CASE WHEN person_id=$1 THEN 'owner' ELSE 'viewer' END WHERE account_id=$2",
      [who, org],
    );
    const deactivate = {
      schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
      Operations: [{ op: "replace", path: "active", value: false }],
    };
    const blocked = await c.hit(p, deactivate, cred, "PATCH");
    ensure(
      blocked.status >= 400 &&
        (await c.ok(p, null, cred)).active === true &&
        (await signed.session()),
      "last owner",
    );
    await db.query(
      "UPDATE memberships SET role=CASE WHEN person_id=$1 THEN 'viewer' ELSE 'owner' END WHERE account_id=$2",
      [who, org],
    );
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
    ensure(!(await signed.session()), "active session after SCIM removal");
    await api(jwt, org, 401);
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
      otp: mail.get(person.userName),
    });
    ensure(!(await inactive.session()), "inactive directory");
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
      await c.hit(r.headers.get("location").slice(base.length));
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
    let next = "new@example.com",
      get = async () => (await codeUser.ok("/get-session")).user;
    mail.clear();
    await codeUser.ok("/security", { type: "email", email: next });
    ensure(mail.has(otpEmail) && !mail.has(next) && (await get()).email === otpEmail, "first mail");
    const first = mail.get(otpEmail).slice(base.length);
    await codeUser.hit(first);
    ensure((await codeUser.hit(first)).status === 401, "reused confirmation");
    ensure(mail.has(next) && (await get()).email === otpEmail, "second mail");
    await codeUser.hit(mail.get(next).slice(base.length));
    ensure((await get()).email === next && (await get()).emailVerified, "address change");
  });
  await test("an expired change cannot be completed by mail", async () => {
    const current = "new@example.com",
      dest = "expired@example.com";
    await codeUser.ok("/security", { type: "email", email: dest });
    const first = mail.get(current).slice(base.length);
    await db.query("UPDATE auth.email_change SET expires_at=now()-interval '1 minute'");
    ensure((await codeUser.hit(first)).status === 401 && !mail.has(dest), "expired confirmation");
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
    ensure((await codeUser.hit("/security")).status === 403, "policy not enforced");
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
    await a.ok("/security", { type: "disable", password: pw });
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
  console.info("TOTAL", pass, "passed", fail, "failed");
  if (fail) process.exitCode = 1;
}
