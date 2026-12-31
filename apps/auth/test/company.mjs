// Independent flows: AUTH_FLOW runs any of them alone.
import { randomUUID } from "node:crypto";
import { URI } from "otpauth";
import { samlResponse } from "./provider.mjs";

export async function companyTests(kit) {
  const { test, client, ensure, byCode, link, start, db, org, base, directory } = kit;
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
      team: () => db.query("UPDATE accounts SET deleted_at=now() WHERE id=$1", [org]),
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
        await db.query("UPDATE accounts SET deleted_at=NULL WHERE id=$1", [org]);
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
}
