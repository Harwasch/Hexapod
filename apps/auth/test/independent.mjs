// Independent flows: AUTH_FLOW runs any of them alone.
import { randomUUID } from "node:crypto";
import { chromium, webkit } from "playwright";
import { URI } from "otpauth";
import { samlResponse } from "./provider.mjs";

export async function independentTests(kit) {
  const { test, client, ensure, byCode, link, start, db, org, base, directory, delivered, mail } =
    kit;
  const acs = "/sso/saml2/sp/acs/saml";
  const patch = (value) => ({
    schemas: ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
    Operations: [{ op: "replace", path: "active", value }],
  });
  const create = (address, extra = {}) =>
    client().ok(
      directory.path,
      { ...directory.entry, userName: address, externalId: randomUUID(), ...extra },
      directory.cred,
    );
  async function company(address, c = client()) {
    const url = await start(c, "saml");
    const reply = await c.hit(acs, samlResponse(url, "as:" + address, base + acs));
    return { c, reply };
  }
  const connections = async (address) =>
    (
      await db.query(
        `SELECT a."providerId" AS name FROM auth.account a JOIN auth."user" u ON u.id=a."userId"
         WHERE u.email=$1 AND a."providerId"<>'credential'`,
        [address],
      )
    ).rows.map((r) => r.name);
  // Joined through the directory and the company, then opened the app.
  async function employee(name) {
    const address = name + "@example.com",
      entry = await create(address);
    const { c, reply } = await company(address);
    ensure(reply.loc.pathname === "/success", reply.why);
    await link(c, org, "viewer");
    return { address, entry, c, who: c.scope["x-person"] };
  }

  await test("a company connection ends with membership on every path", async () => {
    const endings = {
      directory: ({ entry }) =>
        client().ok(directory.path + "/" + entry.id, patch(false), directory.cred, "PATCH"),
      leaving: ({ who }) =>
        db.query("DELETE FROM memberships WHERE account_id=$1 AND person_id=$2", [org, who]),
      team: async () => {
        await db.query("UPDATE accounts SET kind='team' WHERE id=$1", [org]);
        await db.query(
          "UPDATE accounts SET deleted_at=now() WHERE id=set_config('teloverse.owner_deletions',$1,true)::uuid",
          [org],
        );
      },
    };
    for (const [name, end] of Object.entries(endings)) {
      const person = await employee("former-" + name);
      ensure((await connections(person.address)).length === 1, "connection missing");
      const again = await company(person.address);
      ensure(await again.c.session(), "member login");
      try {
        await end(person);
        ensure(!(await connections(person.address)).length, name + " left a connection");
        ensure(!(await person.c.session()) && !(await again.c.session()), name + " session");
      } finally {
        if (name === "team")
          await db.query("UPDATE accounts SET deleted_at=NULL, kind='personal' WHERE id=$1", [org]);
      }
      // Even a connection written by an unfinished login opens nothing.
      if (name !== "team") {
        const late = await company(person.address);
        ensure(!(await late.c.session()), name + " kept the way in");
      }
      ensure(await (await byCode(person.address)).session(), "own way in");
    }
  });
  await test("a connection to a team the person is not in opens nothing", async () => {
    const person = await employee("reassigned"),
      other = randomUUID();
    await db.query("INSERT INTO accounts(id,created_at) VALUES($1,now())", [other]);
    // The provider now serves another team. The person's connection stays behind.
    await db.query("UPDATE signin_policy SET provider=NULL WHERE account_id=$1", [org]);
    try {
      await db.query(
        "INSERT INTO signin_policy(account_id,entitled_plan,verified_domain,provider) VALUES($1,'default','example.com','saml')",
        [other],
      );
      const { c, reply } = await company(person.address);
      ensure(!(await c.session()), "opened by an old connection");
      ensure(reply.status < 500 && reply.loc.pathname !== "/success", reply.why);
    } finally {
      await db.query("DELETE FROM signin_policy WHERE account_id=$1", [other]);
      await db.query("UPDATE signin_policy SET provider='saml' WHERE account_id=$1", [org]);
    }
  });
  await test("a person disconnects their own company login without the team", async () => {
    const person = await employee("disconnect");
    const c = await byCode(person.address);
    const home = (
      await db.query("SELECT legacy_account_id AS id FROM people WHERE id=$1", [person.who])
    ).rows[0].id;
    Object.assign(c.scope, { "x-person": person.who, "x-organization": home });
    ensure((await c.ok("/security")).connections?.join() === "saml", "connection not listed");
    await db.query("UPDATE accounts SET suspended_at=now() WHERE id=$1", [home]);
    try {
      const r = await c.hit("/security", { type: "unlink", provider: "saml" });
      ensure(r.status === 204, r.why);
    } finally {
      await db.query("UPDATE accounts SET suspended_at=NULL WHERE id=$1", [home]);
    }
    ensure(!(await connections(person.address)).length, "still connected");
    ensure(!(await person.c.session()) && (await c.session()), "sessions");
  });
  await test("turning two-step off takes its proof away everywhere", async () => {
    for (const factor of ["totp", "backup-code"]) {
      const address = "lowered-" + factor + "@example.com",
        first = await byCode(address);
      await link(first, org, "viewer");
      const { secret, backupCodes } = await first.ok("/security/two-step/enroll", {});
      const totp = URI.parse("otpauth://totp/Test?secret=" + secret);
      // Each login spends its own code.
      let step = -1;
      const next = () => totp.generate({ timestamp: Date.now() + 30000 * step++ });
      await first.ok("/security", { type: "enable", code: next() });
      async function strong() {
        const c = client();
        await byCode(address, c);
        await c.ok("/two-factor/verify-" + factor, {
          code: factor === "totp" ? next() : backupCodes.pop(),
        });
        Object.assign(c.scope, first.scope);
        return c;
      }
      const other = await strong(),
        c = await strong();
      await db.query("UPDATE signin_policy SET require_two=true WHERE account_id=$1", [org]);
      try {
        ensure(!(await c.ok("/security")).missing, "two-step login");
        await c.ok("/security", { type: "disable" });
        ensure((await c.ok("/security")).missing === "two_step_required", "kept its proof");
        ensure(!(await other.session()) && !(await first.session()), "other sessions");
      } finally {
        await db.query("UPDATE signin_policy SET require_two=false WHERE account_id=$1", [org]);
      }
      const { rows } = await db.query(
        'SELECT method FROM signin_sessions WHERE subject=(SELECT id FROM auth."user" WHERE email=$1)',
        [address],
      );
      ensure(rows.length === 1 && rows[0].method === "primary", "method");
    }
  });
  await test("the confirmation button works in Chromium and WebKit and answers in a sentence", async () => {
    for (const engine of [chromium, webkit]) {
      const address = engine.name() + "@example.com",
        next = "next-" + address,
        c = await byCode(address);
      await link(c);
      await c.ok("/security", { type: "email", email: next });
      const browser = await engine.launch(
        engine === chromium ? { args: ["--disable-background-networking"] } : {},
      );
      try {
        const page = await browser.newPage();
        async function press(url) {
          await page.goto(url);
          const [reply] = await Promise.all([
            page.waitForResponse((r) => r.request().method() === "POST"),
            page.getByRole("button").click(),
          ]);
          await page.waitForLoadState();
          return [reply.status(), (await page.locator("body").innerText()).trim()].join(" ");
        }
        const first = await delivered(address);
        let said = await press(first);
        ensure(said === "200 Check your new inbox.", engine.name() + " first " + said);
        said = await press(first);
        ensure(said === "401 This link has expired.", engine.name() + " used " + said);
        said = await press(await delivered(next));
        ensure(said === "200 Email changed.", engine.name() + " second " + said);
        ensure((await c.ok("/get-session")).user.email === next, "address");
      } finally {
        await browser.close();
      }
    }
  });
  await test("an address change is timed from its request", async () => {
    const address = "timed@example.com",
      c = await byCode(address);
    await link(c);
    const uid = (await c.ok("/get-session")).user.id;
    const aged = (minutes) =>
      db.query(
        "UPDATE signin_sessions SET login_at=now()-make_interval(mins=>$2) WHERE subject=$1",
        [uid, minutes],
      );
    const left = async () =>
      +(
        await db.query(
          'SELECT extract(epoch FROM e.expires_at-now()) AS s FROM auth.email_change e JOIN auth."session" s ON s.id=e.sid WHERE s."userId"=$1',
          [uid],
        )
      ).rows[0].s;
    const press = async (box) =>
      c.hit((await delivered(box)).slice(base.length), new URLSearchParams());
    // Asked for in the last seconds of a fresh login, confirmed after it aged.
    await aged(4);
    await c.ok("/security", { type: "email", email: "late@example.com" });
    await db.query("UPDATE auth.email_change SET expires_at=expires_at-interval '2 minutes'");
    await aged(6);
    ensure((await press(address)).status === 200, "first step");
    ensure((await left()) < 181, "second step got new time");
    ensure((await press("late@example.com")).status === 200, "second step");
    ensure((await c.ok("/get-session")).user.email === "late@example.com", "address");
    // Signing out withdraws the request.
    await aged(0);
    await c.ok("/security", { type: "email", email: "gone@example.com" });
    await c.ok("/sign-out", {});
    ensure((await press("late@example.com")).status === 401, "ended login");
    mail.clear();
  });
  await test("every new person can go back to a service keyed by uuid", async () => {
    await byCode("by-code@example.com");
    await create("by-directory@example.com");
    ensure((await company("by-company@example.com")).c, "company");
    await client().ok("/sign-up/email", {
      email: "by-password@example.com",
      password: randomUUID(),
      name: "By",
    });
    const { rows } = await db.query(`SELECT id FROM auth."user" WHERE email LIKE 'by-%'`);
    ensure(rows.length === 4, "people " + rows.length);
    for (const { id } of rows) ensure(/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(id), id);
  });
  const from = (network, c = client()) => {
    c.scope["x-test-network"] = network;
    return c;
  };
  const send = (c, address) =>
    c.hit("/email-otp/send-verification-otp", { email: address, type: "sign-in" });
  const wrong = (c, address) => c.hit("/sign-in/email-otp", { email: address, otp: "0".repeat(8) });
  await test("a stranger's wrong tries never keep a person out", async () => {
    const address = "besieged@example.com",
      password = randomUUID(),
      own = from("192.0.2.1");
    await own.ok("/sign-up/email", { email: address, password, name: "Own" });
    await own.ok("/email-otp/send-verification-otp", {
      email: address,
      type: "email-verification",
    });
    await own.ok("/email-otp/verify-email", { email: address, otp: await delivered(address) });
    // A code requested before the siege still opens after it.
    ensure((await send(from("192.0.2.2"), address)).status === 200, "code");
    const code = await delivered(address);
    const until = async (stop, attempt) => {
      for (let i = 0; i < stop; i++) ensure((await attempt()).status < 429, "early limit " + i);
      const last = await attempt();
      ensure(last.status === 429, "no limit " + last.why);
    };
    const stranger = from("198.51.100.1");
    await until(10, () => wrong(stranger, address));
    const guess = { email: address, password: "wrong password here" };
    await until(20, () => stranger.hit("/sign-in/email", guess));
    await from("192.0.2.2").ok("/sign-in/email-otp", { email: address, otp: code });
    await from("192.0.2.3").ok("/sign-in/email", { email: address, password });
  });
  await test("a browser that signed in before has its own allowance until it is revoked", async () => {
    const address = "known@example.com",
      other = "unknown@example.com",
      own = await byCode(address, from("192.0.2.1"));
    await link(own);
    const name = Object.keys(own.cookies).find((key) => key.endsWith("teloverse.known"));
    ensure(name, "no known browser");
    const sign = async (c, to = address) => {
      const asked = await send(c, to);
      if (asked.status === 429) return 429;
      ensure(asked.status === 200, asked.why);
      return (await c.hit("/sign-in/email-otp", { email: to, otp: await delivered(to) })).status;
    };
    await own.ok("/sign-out", {});
    // Many networks together use up what one address allows.
    for (const to of [address, other])
      for (let network = 1; network <= 6; network++)
        for (let i = 0; i < 10; i++) await wrong(from("198.51.100." + network), to);
    const cookie = own.cookies[name];
    const fresh = () => from("192.0.2.9", client({ [name]: cookie }));
    ensure((await wrong(from("192.0.2.8"), address)).status === 429, "total per address");
    ensure((await sign(own)) === 200, "known browser refused");
    ensure((await sign(fresh(), other)) === 429, "another person's address");
    const forged = client({ [name]: cookie.slice(0, -1) + (cookie.endsWith("A") ? "B" : "A") });
    ensure((await sign(from("192.0.2.9", forged))) === 429, "forged");
    // Its own tries are limited too.
    const mine = client({ [name]: own.cookies[name] });
    for (let i = 0; i < 10; i++) ensure((await wrong(mine, address)).status < 429, "own " + i);
    ensure((await wrong(mine, address)).status === 429, "unlimited known browser");
    await db.query("DELETE FROM auth.budget WHERE hits<20");
    await db.query("SELECT auth.end_sessions($1)", [own.scope["x-person"]]);
    ensure((await sign(client({ [name]: own.cookies[name] }))) === 429, "revoked browser");
  });
  await test("a security change ends the old service's way in", async () => {
    const setup = async (address) => {
      const c = await byCode(address);
      await link(c);
      await db.query("INSERT INTO signin_links VALUES($1,$2,$3,false,false)", [
        "old-" + address,
        c.scope["x-person"],
        "old-" + address,
      ]);
      return c;
    };
    const open = async (address) =>
      (
        await db.query("SELECT NOT revoked AS open FROM signin_links WHERE subject=$1", [
          "old-" + address,
        ])
      ).rows[0].open;
    const changes = {
      password: async (c, email) => {
        await c.ok("/email-otp/request-password-reset", { email });
        await c.ok("/email-otp/reset-password", {
          email,
          otp: await delivered(email),
          password: randomUUID(),
        });
      },
      "two-step": async (c) => {
        const { secret } = await c.ok("/security/two-step/enroll", {});
        const totp = URI.parse("otpauth://totp/Test?secret=" + secret);
        await c.ok("/security", { type: "enable", code: totp.generate() });
      },
      address: async (c, email) => {
        await c.ok("/security", { type: "email", email: "moved-" + email });
        for (const box of [email, "moved-" + email])
          await c.hit((await delivered(box)).slice(base.length), new URLSearchParams());
      },
    };
    for (const [name, change] of Object.entries(changes)) {
      const address = "secure-" + name + "@example.com",
        c = await setup(address);
      ensure(await open(address), "old link before");
      await change(c, address);
      ensure(!(await open(address)), name + " left the old way in");
      ensure((await byCode((name === "address" ? "moved-" : "") + address)) && true, "new way in");
    }
  });
  const entry = (address, externalId) => ({ ...directory.entry, userName: address, externalId });
  const post = (address, externalId) =>
    client().hit(directory.path, entry(address, externalId), directory.cred);
  const drop = (id) => client().ok(directory.path + "/" + id, null, directory.cred, "DELETE");
  const activate = (id, on) =>
    client().ok(directory.path + "/" + id, patch(on), directory.cred, "PATCH");
  await test("a directory entry nobody used can be made again", async () => {
    const address = "unused@example.com",
      first = randomUUID();
    let made = await post(address, first);
    for (const externalId of [first, randomUUID()]) {
      ensure(made.status === 201, made.why);
      await drop(made.data.id);
      made = await post(address, externalId);
      ensure(made.status === 201, "again " + made.why);
    }
    const { c, reply } = await company(address);
    ensure(await c.session(), "first company login " + reply.why);
    const other = "paused@example.com",
      paused = await create(other);
    await activate(paused.id, false);
    ensure(!(await (await company(other)).c.session()), "inactive login");
    await activate(paused.id, true);
    ensure(await (await company(other)).c.session(), "login after reactivation");
    // Someone who came in another way is not the directory's to attach.
    const own = "came-alone@example.com",
      alone = await create(own);
    await drop(alone.id);
    await byCode(own);
    ensure((await post(own, randomUUID())).status === 409, "attached a stranger");
  });
  await test("a removed person returns with a new directory entry, and only as far as invited", async () => {
    const person = await employee("rehired");
    const marks = async () =>
      (await db.query("SELECT FROM signin_removed WHERE person_id=$1", [person.who])).rowCount;
    await activate(person.entry.id, false);
    ensure((await marks()) === 1, "mark");
    await activate(person.entry.id, true);
    ensure((await marks()) === 1, "reactivation cleared the mark");
    await drop(person.entry.id);
    const again = await post(person.address, randomUUID());
    ensure(again.status === 201, again.why);
    ensure((await marks()) === 0, "mark stayed");
    ensure(!(await (await company(person.address)).c.session()), "company login before joining");
    const members = await db.query("SELECT FROM memberships WHERE account_id=$1 AND person_id=$2", [
      org,
      person.who,
    ]);
    ensure(!members.rowCount, "directory restored membership");
  });
  await test("a kept external id does not lead to someone who moved on", async () => {
    const person = await employee("moved-on"),
      externalId = person.entry.externalId;
    await drop(person.entry.id);
    await db.query('UPDATE auth."user" SET email=$2 WHERE email=$1', [
      person.address,
      "private@example.com",
    ]);
    const next = await post(person.address, externalId);
    ensure(next.status === 201, next.why);
    const { rows } = await db.query(
      `SELECT u.email FROM auth."scimUser" d JOIN auth."user" u ON u.id=d."userId" WHERE d.id=$1`,
      [next.data.id],
    );
    ensure(rows[0].email === person.address, "attached to the former person");
  });
  const scim = (method, target, body) =>
    client().hit(directory.path + (target ? "/" + target : ""), body, directory.cred, method);
  const patchOp = "urn:ietf:params:scim:api:messages:2.0:PatchOp",
    core = "urn:ietf:params:scim:schemas:core:2.0:User",
    enterprise = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User";
  const operations = (...Operations) => ({ schemas: [patchOp], Operations });
  await test("ordinary Okta and Entra requests work and addresses stay strict", async () => {
    const address = "okta-made@example.com",
      other = "entra-made@example.com";
    const okta = {
      schemas: [core],
      userName: address,
      name: { givenName: "Sample", familyName: "Person", middleName: "" },
      emails: [{ primary: true, value: address, type: "work", display: address }],
      displayName: "Sample Person",
      locale: "en-US",
      externalId: randomUUID(),
      groups: [],
      password: "never-stored-anywhere",
      active: true,
    };
    const entra = {
      schemas: [core, enterprise],
      externalId: randomUUID(),
      userName: other,
      active: "True",
      emails: [{ primary: "True", type: "work", value: other }],
      meta: { resourceType: "User" },
      name: { formatted: "Second Person", familyName: "Person", givenName: "Second" },
      roles: [],
      [enterprise]: { department: "Example", manager: { value: "example" } },
    };
    const made = [];
    for (const body of [okta, entra]) {
      const r = await scim("POST", null, body);
      ensure(r.status === 201 && r.data.active === true, "create " + r.why);
      made.push(r.data.id);
    }
    const kept = await db.query('SELECT u::text FROM auth."scimUser" u WHERE id=ANY($1)', [made]);
    ensure(!/never-stored|department/.test(JSON.stringify(kept.rows)), "kept unknown attributes");
    const put = await scim("PUT", made[0], { ...okta, id: made[0], displayName: "Renamed" });
    ensure(put.status === 200 && put.data.displayName === "Renamed", "replace " + put.why);
    const changed = await scim(
      "PATCH",
      made[1],
      operations(
        { op: "Replace", path: 'emails[type eq "work"].value', value: other },
        { op: "Replace", path: "name.familyName", value: "Changed" },
        { op: "Add", path: core + ":title", value: ["Lead"] },
        { op: "Add", path: enterprise + ":manager", value: [{ value: "example" }] },
        { op: "Add", value: { DisplayName: "Entra Changed", [enterprise + ":department"]: "x" } },
      ),
    );
    ensure(
      changed.status === 200 &&
        changed.data.name.familyName === "Changed" &&
        changed.data.displayName === "Entra Changed" &&
        changed.data.title === "Lead",
      "patch " + changed.why,
    );
    const nothing = await scim(
      "PATCH",
      made[1],
      operations({ op: "Add", path: "manager", value: [{ value: "example" }] }),
    );
    ensure(nothing.status === 200 && nothing.data.id === made[1], "unknown only " + nothing.why);
    for (const [path, value] of [
      ['emails[type eq "work"].value', "out@elsewhere.example"],
      ['emails[type eq "home"].value', "someone@example.com"],
      ["emails[primary eq true].value", "someone@example.com"],
      ["emails.value", "someone@example.com"],
      [core + ":USERNAME", "someone@example.com"],
      ["Emails", [{ VALUE: "out@elsewhere.example", primary: true }]],
    ])
      for (const op of [
        { op: "Replace", path, value },
        { op: "Add", value: { [path]: value } },
      ]) {
        const r = await scim("PATCH", made[1], operations(op));
        ensure([400, 403, 409].includes(r.status), path + " " + r.status);
      }
    const after = await scim("GET", made[1]);
    ensure(
      after.data.userName === other && after.data.emails.every((e) => e.value === other),
      "address moved",
    );
  });
  await test("a deactivation in any shape works on a lapsed plan", async () => {
    const entry = (person) => ({ ...directory.entry, userName: person.address });
    const shapes = {
      text: () => ["PATCH", operations({ op: "Replace", path: "active", value: "False" })],
      pathless: () => ["PATCH", operations({ op: "replace", value: { active: "false" } })],
      mixed: () => [
        "PATCH",
        operations({ op: "Replace", value: { Active: false, displayName: "Leaving" } }),
      ],
      several: () => [
        "PATCH",
        operations(
          { op: "Add", path: enterprise + ":department", value: "x" },
          { op: "Add", path: core + ":active", value: [false] },
        ),
      ],
      replaced: (person) => ["PUT", { ...entry(person), ACTIVE: "False", groups: [] }],
    };
    for (const [name, shape] of Object.entries(shapes)) {
      const person = await employee("lapsed-" + name);
      try {
        await db.query("UPDATE accounts SET plan='lapsed' WHERE id=$1", [org]);
        const [method, body] = shape(person);
        const r = await scim(method, person.entry.id, body);
        ensure(r.status === 200 && r.data.active === false, name + " " + r.why);
      } finally {
        await db.query("UPDATE accounts SET plan='default' WHERE id=$1", [org]);
      }
      const { rowCount } = await db.query(
        "SELECT FROM memberships WHERE person_id=$1 AND account_id=$2",
        [person.who, org],
      );
      ensure(!rowCount, name + " still a member");
    }
  });
  await test("a directory entry still updates after its member changed address", async () => {
    const person = await employee("renamed-member"),
      body = { ...directory.entry, ...pick(person.entry), displayName: "Updated" };
    await db.query('UPDATE auth."user" SET email=$2 WHERE email=$1', [
      person.address,
      "renamed-own@example.com",
    ]);
    const put = await scim("PUT", person.entry.id, body);
    ensure(put.status === 200 && put.data.displayName === "Updated", put.why);
    for (const on of [false, true])
      ensure((await scim("PATCH", person.entry.id, patch(on))).status === 200, "active " + on);
    const own = await scim("PUT", person.entry.id, {
      ...body,
      userName: "renamed-own@example.com",
    });
    ensure(own.status === 409, "entry followed the person " + own.status);
  });
  for (const provider of ["google", "apple"])
    await test("an existing person connects " + provider + " after signing in", async () => {
      const address = provider + "-later@example.com",
        c = await byCode(address);
      await link(c);
      const finish = async (browser, url) => {
        const params = new URLSearchParams({
          state: new URL(url).searchParams.get("state"),
          code: randomUUID(),
        });
        if (provider === "google") return browser.hit("/callback/google?" + params);
        const r = await browser.hit("/callback/apple", params, {
          origin: "https://appleid.apple.com",
        });
        ensure(r.loc.pathname === "/auth/callback/apple", r.why);
        return browser.hit("/callback/apple" + r.loc.search);
      };
      const signIn = async () => {
        const browser = client();
        const { url } = await browser.ok("/sign-in/social", {
          provider,
          callbackURL: base.replace(/\/auth$/, "") + "/success",
          disableRedirect: true,
        });
        return { browser, reply: await finish(browser, url) };
      };
      const connect = () => c.hit("/security", { type: "link", provider }, c.scope);
      try {
        mail.social = address;
        const refused = await signIn();
        ensure(
          refused.reply.loc.searchParams.get("connect") === provider &&
            !(await refused.browser.session()),
          "no connect step " + refused.reply.loc,
        );
        // Neither another browser nor another address can finish it.
        let begun = await connect();
        ensure(begun.status === 200, begun.why);
        await finish(client(), begun.data.url);
        ensure(!(await connections(address)).length, "another browser");
        begun = await connect();
        mail.social = "not-" + address;
        await finish(c, begun.data.url);
        ensure(!(await connections(address)).length, "another address");
        mail.social = address;
        begun = await connect();
        await finish(c, begun.data.url);
        ensure((await connections(address)).join() === provider, "not connected");
        const { browser, reply } = await signIn();
        ensure((await browser.ok("/get-session")).user.email === address, reply.why);
      } finally {
        delete mail.social;
      }
    });
}
const pick = ({ userName, externalId }) => ({ userName, externalId });
