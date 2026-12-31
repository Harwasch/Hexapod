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
