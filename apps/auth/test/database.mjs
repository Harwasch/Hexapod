import { returnTrip, returnConflicts } from "./return.mjs";
import assert from "node:assert/strict";
import pg from "pg";
import { migrate } from "../migrate.mjs";
import { move } from "../move.mjs";
import { randomUUID as id, createHash } from "node:crypto";
export async function database(url) {
  const target = new URL(url);
  assert(
    ["localhost", "127.0.0.1"].includes(target.hostname) &&
      target.pathname.startsWith("/signin_test_"),
  );
  const role = (user) => {
    const u = new URL(target);
    u.username = user;
    u.password = "";
    return u.href;
  };
  const admin = new pg.Client({ connectionString: url });
  await admin.connect();
  await admin.query("CREATE SCHEMA IF NOT EXISTS auth AUTHORIZATION signin_migrator");
  await admin.query(
    (await import("node:fs")).readFileSync(new URL("../bootstrap.sql", import.meta.url), "utf8"),
  );
  await migrate(role("signin_migrator"));
  await migrate(role("signin_migrator"));
  await admin.query(
    "GRANT SELECT ON public.staff,public.account_erasures,public.expired_principals TO app_runtime",
  );
  await admin.query("GRANT INSERT, SELECT ON public.audit_events TO app_runtime");
  await admin.query("GRANT USAGE ON SEQUENCE public.audit_events_id_seq TO app_runtime");
  // Exercise the HTTP gate as an application login with its ordinary table grants.
  await admin.query(
    "GRANT SELECT ON public.people,public.memberships,public.accounts TO app_runtime",
  );
  await admin.query("GRANT UPDATE(last_account_id,email) ON public.people TO app_runtime");
  for (const [name, relation] of [
    ["signin_runtime", "public.people"],
    ["app_runtime", 'auth."user"'],
  ]) {
    const c = new pg.Client({ connectionString: role(name) });
    await c.connect();
    await assert.rejects(c.query("SELECT * FROM " + relation), { code: "42501" });
    await assert.rejects(c.query("CREATE TABLE auth.forbidden(value int)"), { code: "42501" });
    const denied =
      name === "signin_runtime"
        ? [
            "SELECT * FROM public.memberships",
            "SELECT * FROM public.accounts",
            "SELECT * FROM public.signin_links",
            "SELECT * FROM public.signin_sessions",
            "SELECT * FROM auth.imported",
            "DELETE FROM auth.passkey WHERE false",
            "UPDATE auth.passkey SET tested=true WHERE false",
            "SELECT auth.end_sessions(null)",
            "SELECT public.signin_remove(null,null)",
          ]
        : [
            'SELECT * FROM auth."session"',
            'SELECT * FROM auth."twoFactor"',
            "SELECT * FROM auth.account",
            "SELECT * FROM auth.jwks",
            "SELECT * FROM auth.passkey",
            "SELECT auth.security_info(null,null)",
          ];
    for (const sql of denied) await assert.rejects(c.query(sql), { code: "42501" });
    if (name === "app_runtime") await c.query("SELECT auth.end_sessions($1)", [id()]);
    await c.end();
  }
  console.info("PASS isolated roles and repeat migrations");
  // Reported with the flows, so that a removed rule names this check.
  const back = ["going back survives reused, swapped and squatted addresses"];
  await returnTrip(admin)
    .then(() => returnConflicts(admin))
    .catch((error) => back.push(error.message));
  const old = "https://old.example.com",
    next = "https://new.example.com",
    user = id();
  const principal = createHash("sha256")
    .update(old + "\0" + user)
    .digest("hex");
  const person = id();
  await admin.query("insert into people(id,principal_id,created_at) values($1,$2,now())", [
    person,
    principal,
  ]);
  const data = {
    old,
    next,
    users: [{ id: user, email: "move@example.com", emailVerified: true, google: id() }],
  };
  const count = async () =>
    +(await admin.query("select count(*) from signin_links where person_id=$1", [person])).rows[0]
      .count;
  await move(admin, data, "dry-run");
  assert.equal(await count(), 0);
  await assert.rejects(move(admin, data, "check"));
  await move(admin, data, "apply");
  await move(admin, data, "apply");
  await move(admin, data, "check");
  assert.equal(await count(), 2);
  await assert.rejects(
    move(admin, { ...data, users: [{ ...data.users[0], google: id() }] }, "apply"),
  );
  await assert.rejects(move(admin, { ...data, users: [...data.users, ...data.users] }, "apply"));
  await move(admin, data, "rollback");
  assert.equal(await count(), 0);
  assert.equal((await admin.query("select * from people where id=$1", [person])).rowCount, 1);
  console.info("PASS import dry run, repeat, check, collision and rollback");
  await move(admin, data, "apply");
  const app = new pg.Client({ connectionString: role("app_runtime") });
  await app.connect();
  await assert.rejects(app.query("SELECT auth.erase_user($1)", [person]));
  const apple = id();
  await admin.query(
    `INSERT INTO auth.account(id,"accountId","providerId","userId","refreshToken","createdAt","updatedAt")
    SELECT $1,$1,'apple',subject,$2,now(),now() FROM public.signin_links WHERE person_id=$3 AND hosted`,
    [apple, id(), person],
  );
  assert.equal(
    (await admin.query("SELECT id FROM auth.pending_apple() WHERE id=$1", [apple])).rowCount,
    0,
  );
  await admin.query("UPDATE people SET deleted_at=now()-interval '8 days' WHERE id=$1", [person]);
  assert.equal(
    (await admin.query("SELECT id FROM auth.pending_apple() WHERE id=$1", [apple])).rowCount,
    1,
  );
  await assert.rejects(app.query("SELECT auth.erase_user($1)", [person]));
  await admin.query('UPDATE auth.account SET "refreshToken"=NULL WHERE id=$1', [apple]);
  assert.equal((await app.query("SELECT auth.erase_user($1) AS n", [person])).rows[0].n, 1);
  assert.equal((await app.query("SELECT auth.erase_user($1) AS n", [person])).rows[0].n, 0);
  assert.equal(
    (await admin.query("SELECT FROM signin_links WHERE person_id=$1 AND NOT revoked", [person]))
      .rowCount,
    0,
  );
  await app.end();
  await admin.query("DELETE FROM public.people WHERE id=$1", [person]);
  console.info("PASS delayed erasure and tombstones");
  return { admin, connectionString: role("signin_runtime"), checks: [back] };
}
