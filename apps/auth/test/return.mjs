import assert from "node:assert/strict";
import { randomUUID, createHash } from "node:crypto";
import { move } from "../move.mjs";

export async function returnTrip(db) {
  const old = "https://old.example.com",
    next = "https://new.example.com",
    origins = { old, next };
  const key = (issuer, id) =>
    createHash("sha256")
      .update(issuer + "\0" + id)
      .digest("hex");
  const q = (sql, ...params) => db.query(sql, params);
  const one = async (...args) => (await q(...args)).rows[0];
  await q(`CREATE SCHEMA neon_auth;
    CREATE TABLE neon_auth."user"(id text PRIMARY KEY,email text UNIQUE NOT NULL,"emailVerified" boolean NOT NULL,name text NOT NULL,"createdAt" timestamptz DEFAULT now(),"updatedAt" timestamptz DEFAULT now());
    CREATE TABLE neon_auth."session"("userId" text);
    CREATE TABLE neon_auth.account("userId" text,"providerId" text,"accountId" text);
    CREATE TABLE neon_auth.verification(identifier text);
  `);
  const users = [];
  const people = [];
  for (const name of ["moved", "password", "address", "deleted", "new"]) {
    const id = randomUUID(),
      person = randomUUID(),
      home = randomUUID(),
      email = name + "@example.com";
    const principal = key(name === "new" ? next : old, id);
    await q(
      "INSERT INTO accounts(id,principal_id,created_at) VALUES($1,$2,now())",
      home,
      principal,
    );
    await q(
      "INSERT INTO people(id,principal_id,email,legacy_account_id,created_at) VALUES($1,$2,$3,$4,now())",
      person,
      principal,
      email,
      home,
    );
    await q("INSERT INTO memberships VALUES($1,$2,'owner',now())", home, person);
    if (name === "new") {
      await q(
        'INSERT INTO auth."user"(id,email,name,"emailVerified") VALUES($1,$2,$2,true)',
        id,
        email,
      );
      await q("INSERT INTO signin_links VALUES($1,$2,$3,true,false)", principal, person, id);
    } else {
      users.push({ id, email, emailVerified: true });
      await q(
        'INSERT INTO neon_auth."user"(id,email,name,"emailVerified") VALUES($1,$2,$2,true)',
        id,
        email,
      );
      await q('INSERT INTO neon_auth."session" VALUES($1)', id);
      await q("INSERT INTO neon_auth.account VALUES($1,'credential',$1)", id);
    }
    people.push({ id, person, home, name, email });
  }
  const snapshot = { ...origins, users };
  await move(db, snapshot, "apply");
  for (const { name, id, person } of people) {
    if (name === "password")
      await q(
        `INSERT INTO auth.account(id,"accountId","userId","providerId","updatedAt",password)
        VALUES($1,$2,$2,'credential',now(),gen_random_uuid()::text)`,
        randomUUID(),
        id,
      );
    if (name === "address")
      await q(`UPDATE auth."user" SET email='changed@example.com' WHERE id=$1`, id);
    if (name === "deleted") {
      await q("UPDATE people SET deleted_at=now() WHERE id=$1", person);
      await q("SELECT auth.end_sessions($1)", person);
    } else {
      await q(
        `INSERT INTO auth."session"(id,"userId",token,"expiresAt","updatedAt","loginAt",method)
          VALUES($1,$2,gen_random_uuid()::text,now()+interval '1 hour',now(),now(),'primary')`,
        randomUUID(),
        id,
      );
    }
  }
  await assert.rejects(move(db, snapshot, "rollback"));
  await assert.rejects(move(db, origins, "return-check"));
  const extra = randomUUID();
  await q(
    `INSERT INTO neon_auth."user"(id,email,"emailVerified",name) VALUES($1,'new@example.com',true,'Separate')`,
    extra,
  );
  await assert.rejects(move(db, origins, "return"));
  assert.equal((await one('SELECT count(*) FROM neon_auth."session"')).count, "4");
  await q('DELETE FROM neon_auth."user" WHERE id=$1', extra);
  await move(db, origins, "return-dry-run");
  assert.equal((await one('SELECT count(*) FROM neon_auth."session"')).count, "4");
  for (const mode of ["return", "return", "return-check"])
    assert.equal(await move(db, origins, mode), 5);
  for (const { id, person, home, name, email } of people) {
    const legacy = await one('SELECT email FROM neon_auth."user" WHERE id=$1', id);
    if (name === "deleted") {
      assert.equal(legacy, undefined);
      assert.equal(
        (await one("SELECT count(*) FROM signin_links WHERE person_id=$1 AND NOT revoked", person))
          .count,
        "0",
      );
    } else {
      assert.equal(legacy.email, name === "address" ? "changed@example.com" : email);
      const principal = key(old, id);
      assert.equal(
        (await one("SELECT id FROM people WHERE principal_id=$1", principal)).id,
        person,
      );
      assert.equal(
        (await one("SELECT id FROM accounts WHERE principal_id=$1", principal)).id,
        home,
      );
      assert.equal(
        (await one("SELECT count(*) FROM signin_links WHERE person_id=$1 AND NOT revoked", person))
          .count,
        "2",
      );
    }
  }
  assert.equal((await one('SELECT count(*) FROM neon_auth."session"')).count, "0");
  assert.equal((await one("SELECT count(*) FROM neon_auth.account")).count, "0");
  assert.equal(
    (await one("SELECT count(*) FROM auth.account WHERE password IS NOT NULL")).count,
    "1",
  );
  await q("DROP SCHEMA neon_auth CASCADE");
  for (const { person, home, id } of people) {
    await q('DELETE FROM auth."user" WHERE id=$1', id);
    await q("DELETE FROM auth.imported WHERE subject=$1", id);
    await q("DELETE FROM signin_links WHERE person_id=$1", person);
    await q("DELETE FROM people WHERE id=$1", person);
    await q("DELETE FROM accounts WHERE id=$1", home);
  }
}

// The managed service may key people by uuid or by text. Addresses move between
// people while the new service is on, whichever id happens to sort first.
export async function returnConflicts(db) {
  const old = "https://old.example.com",
    next = "https://new.example.com",
    origins = { old, next };
  const key = (issuer, id) =>
    createHash("sha256")
      .update(issuer + "\0" + id)
      .digest("hex");
  const q = (sql, ...params) => db.query(sql, params);
  const early = "00000000-0000-4000-8000-00000000000a",
    late = "ffffffff-0000-4000-8000-00000000000f";
  for (const type of ["text", "uuid"]) {
    async function person(id, email, moved = true) {
      const who = randomUUID(),
        home = randomUUID(),
        principal = key(moved ? old : next, id);
      await q(
        "INSERT INTO accounts(id,principal_id,created_at) VALUES($1,$2,now())",
        home,
        principal,
      );
      await q(
        "INSERT INTO people(id,principal_id,email,legacy_account_id,created_at) VALUES($1,$2,$3,$4,now())",
        who,
        principal,
        email,
        home,
      );
      if (moved) {
        await q(
          'INSERT INTO neon_auth."user"(id,email,name,"emailVerified") VALUES($1,$2,$2,true)',
          id,
          email,
        );
        await q("INSERT INTO neon_auth.account VALUES($1,'google','google-'||$2)", id, id);
        await move(
          db,
          { ...origins, users: [{ id, email, emailVerified: true, google: "google-" + id }] },
          "apply",
        );
      } else {
        await q(
          'INSERT INTO auth."user"(id,email,name,"emailVerified") VALUES($1,$2,$2,true)',
          id,
          email,
        );
        await q("INSERT INTO signin_links VALUES($1,$2,$3,true,false)", principal, who, id);
      }
      return { id, who };
    }
    const rename = (id, email) => q('UPDATE auth."user" SET email=$2 WHERE id=$1', id, email);
    const squatter = (id, email, verified) =>
      q(
        'INSERT INTO neon_auth."user"(id,email,name,"emailVerified") VALUES($1,$2,$2,$3)',
        id,
        email,
        verified,
      );
    const addresses = async () =>
      Object.fromEntries(
        (await q('SELECT id::text AS id,email FROM neon_auth."user"')).rows.map((r) => [
          r.id,
          r.email,
        ]),
      );
    const back = async () => {
      for (const mode of ["return-dry-run", "return", "return", "return-check"])
        await move(db, origins, mode);
      return addresses();
    };
    const scenarios = {
      async reused(first, second) {
        await person(first, "shared@example.com");
        await rename(first, "moved-on@example.com");
        await person(second, "shared@example.com", false);
        assert.deepEqual(await back(), {
          [first]: "moved-on@example.com",
          [second]: "shared@example.com",
        });
      },
      async swapped(first, second) {
        await person(first, "a@example.com");
        await person(second, "z@example.com");
        await rename(first, "between@example.com");
        await rename(second, "a@example.com");
        await rename(first, "z@example.com");
        assert.deepEqual(await back(), { [first]: "z@example.com", [second]: "a@example.com" });
        assert.equal((await q("SELECT FROM neon_auth.account")).rowCount, 2);
      },
      async erased(first, second) {
        const { who } = await person(first, "again@example.com");
        await q("UPDATE people SET deleted_at=now()-interval '8 days' WHERE id=$1", who);
        await q("SELECT auth.erase_user($1)", who);
        await q("DELETE FROM people WHERE id=$1", who);
        await person(second, "again@example.com", false);
        assert.deepEqual(await back(), { [second]: "again@example.com" });
      },
      async leftover(first, second) {
        await squatter(first, "wanted@example.com", false);
        await q("INSERT INTO neon_auth.account VALUES($1,'credential','x')", first);
        await q('INSERT INTO neon_auth."session" VALUES($1)', first);
        await q("INSERT INTO neon_auth.verification VALUES('sign-in-wanted@example.com')");
        await person(second, "wanted@example.com", false);
        const left = await back();
        assert.equal(left[second], "wanted@example.com");
        assert.match(left[first], /\.invalid$/);
        for (const table of ['"session"', "account", "verification"])
          assert.equal((await q("SELECT FROM neon_auth." + table)).rowCount, 0);
      },
      // Left out of the move, then joined again. Their old row keeps nobody from going back,
      // and one that was later moved after all is a person again.
      async skipped(first, second) {
        const other = randomUUID();
        for (const [id, email] of [
          [first, "never-opened@example.com"],
          [other, "gone@example.com"],
        ]) {
          await squatter(id, email, true);
          await q("INSERT INTO neon_auth.account VALUES($1,'google','x')", id);
        }
        await q('INSERT INTO neon_auth."session" VALUES($1)', first);
        const gone = randomUUID();
        await q(
          "INSERT INTO people(id,principal_id,email,created_at,deleted_at) VALUES($1,$2,$3,now(),now())",
          gone,
          key(old, other),
          "gone@example.com",
        );
        const users = [
          { id: first, email: "never-opened@example.com", emailVerified: true },
          { id: other, email: "gone@example.com", emailVerified: true },
        ];
        const leave = (mode) =>
          move(db, { ...origins, users, skip: { neverOpened: true, deleted: true } }, mode);
        await person(second, "never-opened@example.com", false);
        for (const mode of ["dry-run", "check"]) await leave(mode);
        await assert.rejects(back(), /conflicting destination/);
        await leave("apply");
        await leave("rollback");
        await assert.rejects(back(), /conflicting destination/);
        await leave("apply");
        await leave("apply");
        const left = await back();
        assert.equal(left[second], "never-opened@example.com");
        assert.match(left[first], /\.invalid$/);
        assert.equal(left[other], "gone@example.com");
        assert.equal((await q('SELECT FROM neon_auth."session"')).rowCount, 0);
        assert.equal((await q("SELECT FROM neon_auth.account")).rowCount, 1);
        // Whoever is moved after all holds their address like anyone else.
        const late = randomUUID(),
          user = { id: late, email: "late@example.com", emailVerified: true };
        await move(db, { ...origins, users: [user], skip: { neverOpened: true } }, "apply");
        await person(late, user.email);
        const { rows } = await q("SELECT subject FROM auth.skipped ORDER BY subject");
        assert.deepEqual(
          rows.map((r) => r.subject),
          [first, other].sort(),
        );
      },
      async verified(first, second) {
        await squatter(first, "owned@example.com", true);
        await person(second, "owned@example.com", false);
        await assert.rejects(back(), (error) => {
          assert.match(
            error.message,
            new RegExp("subject " + second + ": conflicting destination"),
          );
          assert(!error.message.includes("@"));
          return true;
        });
        assert.deepEqual(await addresses(), { [first]: "owned@example.com" });
      },
      // Their old link ended with a security change. Going back opens it again,
      // without the old sessions and passwords. A deleted person's stays closed.
      async ended(first, second) {
        const { who } = await person(first, "secured@example.com");
        const gone = await person(second, "held@example.com");
        await q("UPDATE signin_links SET revoked=true WHERE NOT hosted");
        await q("UPDATE people SET deleted_at=now() WHERE id=$1", gone.who);
        assert.deepEqual(await back(), { [first]: "secured@example.com" });
        const open = await q("SELECT person_id FROM signin_links WHERE NOT revoked");
        assert.deepEqual(
          open.rows.map((r) => r.person_id),
          [who, who],
        );
      },
    };
    for (const [name, run] of Object.entries(scenarios))
      for (const ids of [
        [early, late],
        [late, early],
      ]) {
        await q("BEGIN");
        await q(`CREATE SCHEMA neon_auth`);
        await q(
          `CREATE TABLE neon_auth."user"(id ${type} PRIMARY KEY,email text UNIQUE NOT NULL,"emailVerified" boolean NOT NULL,name text NOT NULL,"createdAt" timestamptz DEFAULT now(),"updatedAt" timestamptz DEFAULT now())`,
        );
        await q(`CREATE TABLE neon_auth."session"("userId" ${type})`);
        await q(
          `CREATE TABLE neon_auth.account("userId" ${type},"providerId" text,"accountId" text)`,
        );
        await q("CREATE TABLE neon_auth.verification(identifier text)");
        await q("COMMIT");
        try {
          await run(...ids);
        } catch (error) {
          error.message = [name, type, ids[0] === early ? "first" : "second", error.message].join(
            " ",
          );
          throw error;
        } finally {
          await q("DROP SCHEMA neon_auth CASCADE");
          await q("DELETE FROM signin_links");
          await q("DELETE FROM people");
          await q("DELETE FROM accounts WHERE principal_id IS NOT NULL");
          await q('DELETE FROM auth."user"');
          await q("DELETE FROM auth.imported");
          await q("DELETE FROM auth.skipped");
        }
      }
  }
}
