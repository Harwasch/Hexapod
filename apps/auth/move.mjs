// Offline, privileged and atomic. Never transfer session material or infer identity from email.
import { createHash, randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";
import pg from "pg";
const digest = (value) => createHash("sha256").update(value).digest("hex");
function requireMatch(ok) {
  if (!ok) throw Error("Move conflict");
}
function clean(value) {
  return (
    typeof value === "string" && value.length > 0 && value.length <= 512 && !value.includes("\0")
  );
}
export async function move(db, { old, next, users }, mode) {
  requireMatch(["dry-run", "check", "apply", "rollback"].includes(mode));
  requireMatch(Array.isArray(users) && users.length && old !== next);
  for (const issuer of [old, next])
    requireMatch(new URL(issuer).origin === issuer && issuer.startsWith("https://"));
  await db.query("BEGIN ISOLATION LEVEL SERIALIZABLE");
  try {
    await db.query("SELECT pg_advisory_xact_lock(hashtext('auth.import'))");
    const ids = new Set();
    for (const { id, email, emailVerified, google } of users) {
      requireMatch(
        clean(id) &&
          !ids.has(id) &&
          typeof emailVerified === "boolean" &&
          clean(email) &&
          /^[^@\s]+@[^@\s]+$/.test(email) &&
          email === email.toLowerCase() &&
          email.length <= 320,
      );
      requireMatch(google === undefined || clean(google));
      ids.add(id);
      const a = digest(old + "\0" + id),
        b = digest(next + "\0" + id);
      const { rows: people } = await db.query(
        "SELECT id,principal_id,deleted_at FROM public.people WHERE principal_id IN ($1,$2) FOR UPDATE",
        [a, b],
      );
      requireMatch(people.length === 1 && people[0].principal_id === a && !people[0].deleted_at);
      const person = people[0].id;
      const snapshot = digest(JSON.stringify([a, b, person, email, emailVerified, google]));
      const {
        rows: [record],
      } = await db.query("SELECT * FROM auth.imported WHERE subject=$1", [id]);
      const { rows: links } = await db.query(
        "SELECT * FROM public.signin_links WHERE principal_id IN ($1,$2)",
        [a, b],
      );
      for (const l of links)
        requireMatch(
          l.person_id === person &&
            l.hosted === (l.principal_id === b) &&
            l.subject === id &&
            !l.revoked,
        );
      if (record) {
        requireMatch(links.length === 2 && record.snapshot === snapshot);
        const {
          rows: [existing],
        } = await db.query(
          'SELECT email,"emailVerified","createdAt"="updatedAt" AS untouched FROM auth."user" WHERE id=$1',
          [id],
        );
        requireMatch(
          existing && existing.email === email && existing.emailVerified === emailVerified,
        );
        if (google)
          requireMatch(
            (
              await db.query(
                'SELECT FROM auth.account WHERE "userId"=$1 AND "providerId"=\'google\' AND "accountId"=$2',
                [id, google],
              )
            ).rowCount === 1,
          );
        if (mode === "rollback") {
          requireMatch(existing.untouched);
          for (const table of ["session", "passkey", "twoFactor", "scimUser"]) {
            requireMatch(
              !(await db.query('SELECT FROM auth."' + table + '" WHERE "userId"=$1', [id]))
                .rowCount,
            );
          }
          requireMatch(
            (await db.query('SELECT FROM auth.account WHERE "userId"=$1', [id])).rowCount ===
              (google ? 1 : 0),
          );
          await db.query(
            "DELETE FROM public.signin_links WHERE principal_id=$1 OR (principal_id=$2 AND NOT $3)",
            [b, a, record.old_link],
          );
          await db.query('DELETE FROM auth."user" WHERE id=$1', [id]);
          await db.query("DELETE FROM auth.imported WHERE subject=$1", [id]);
        }
        continue;
      }
      requireMatch(mode === "dry-run" || mode === "apply");
      requireMatch(links.every((l) => !l.hosted));
      await db.query('INSERT INTO auth."user"(id,name,email,"emailVerified") VALUES($1,$2,$2,$3)', [
        id,
        email,
        emailVerified,
      ]);
      if (google)
        await db.query(
          `INSERT INTO auth.account(id,"userId","providerId","accountId","updatedAt") VALUES($1,$2,'google',$3,now())`,
          [randomUUID(), id, google],
        );
      if (!links.length)
        await db.query("INSERT INTO public.signin_links VALUES ($1,$2,$3,false,false)", [
          a,
          person,
          id,
        ]);
      await db.query("INSERT INTO public.signin_links VALUES ($1,$2,$3,true,false)", [
        b,
        person,
        id,
      ]);
      await db.query("INSERT INTO auth.imported VALUES($1,$2,$3)", [
        id,
        snapshot,
        links.length === 1,
      ]);
    }
    await db.query(mode === "dry-run" || mode === "check" ? "ROLLBACK" : "COMMIT");
    return users.length;
  } catch {
    await db.query("ROLLBACK");
    throw Error("Move conflict. No changes saved.");
  }
}
export async function runImport(env, input, mode = "dry-run") {
  if (!env.AUTH_MOVE_URL || env.AUTH_SELF_HOSTED !== "true") throw Error();
  const db = new pg.Client({ connectionString: env.AUTH_MOVE_URL });
  let data = "";
  for await (const chunk of input) data += chunk;
  await db.connect();
  try {
    console.info("Users checked", await move(db, JSON.parse(data), mode));
  } finally {
    await db.end();
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await runImport(process.env, process.stdin, process.argv[2]).catch(() => {
    console.error("Move refused");
    process.exitCode = 1;
  });
