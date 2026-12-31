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
class Report extends Error {}
export async function move(db, { old, next, users, skip }, mode, report = () => undefined) {
  const returning = ["return-dry-run", "return", "return-check"].includes(mode);
  requireMatch(returning || ["dry-run", "check", "apply", "rollback"].includes(mode));
  requireMatch((returning || (Array.isArray(users) && users.length)) && old !== next);
  for (const issuer of [old, next])
    requireMatch(new URL(issuer).origin === issuer && issuer.startsWith("https://"));
  await db.query("BEGIN ISOLATION LEVEL SERIALIZABLE");
  try {
    await db.query("SELECT pg_advisory_xact_lock(hashtext('auth.import'))");
    if (returning) {
      const count = await restore(db, old, next, mode === "return-check");
      await db.query(mode === "return" ? "COMMIT" : "ROLLBACK");
      return count;
    }
    const ids = new Set(),
      issues = [];
    let count = 0;
    for (const [index, row] of users.entries()) {
      const { id, email, emailVerified, google } = row ?? {};
      const label = "row " + (index + 1) + ": ";
      await db.query("SAVEPOINT import_row");
      let reason = ids.has(id) ? "duplicate subject" : "invalid fields";
      try {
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
        reason = "identity collision";
        const a = digest(old + "\0" + id),
          b = digest(next + "\0" + id);
        const { rows: people } = await db.query(
          "SELECT id,principal_id,deleted_at FROM public.people WHERE principal_id IN ($1,$2) FOR UPDATE",
          [a, b],
        );
        if (
          !people.length ||
          (people.length === 1 && people[0].principal_id === a && people[0].deleted_at)
        ) {
          const deleted = !!people.length;
          reason = deleted ? "deleted" : "never opened";
          if (skip?.[deleted ? "deleted" : "neverOpened"] === true) {
            report(label + reason);
            continue;
          }
          throw Error();
        }
        requireMatch(people.length === 1 && people[0].principal_id === a);
        count++;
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
          reason = "snapshot or identity changed";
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
            reason = "already in use";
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
        reason = "not imported";
        requireMatch(mode === "dry-run" || mode === "apply");
        reason = "conflicting identity or address";
        requireMatch(links.every((l) => !l.hosted));
        await db.query(
          'INSERT INTO auth."user"(id,name,email,"emailVerified") VALUES($1,$2,$2,$3)',
          [id, email, emailVerified],
        );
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
      } catch {
        await db.query("ROLLBACK TO SAVEPOINT import_row");
        issues.push(label + reason);
      } finally {
        await db.query("RELEASE SAVEPOINT import_row");
      }
    }
    if (issues.length) throw new Report(issues.join("\n"));
    await db.query(mode === "dry-run" || mode === "check" ? "ROLLBACK" : "COMMIT");
    return count;
  } catch (error) {
    await db.query("ROLLBACK");
    if (error instanceof Report) throw error;
  }
  // Driver errors can contain private row data. Return only a fixed message.
  throw Error("Move conflict. No changes saved.");
}
export async function runImport(env, input, mode = "dry-run") {
  if (!env.AUTH_MOVE_URL || env.AUTH_SELF_HOSTED !== "true") throw Error();
  const db = new pg.Client({ connectionString: env.AUTH_MOVE_URL });
  let data = "";
  for await (const chunk of input) data += chunk;
  await db.connect();
  try {
    console.info(
      "Users checked",
      await move(db, JSON.parse(data), mode, (message) => console.info(message)),
    );
  } finally {
    await db.end();
  }
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await runImport(process.env, process.stdin, process.argv[2]).catch((error) => {
    if (error instanceof Report) console.error(error.message);
    console.error("Move refused");
    process.exitCode = 1;
  });

// Run with registrations paused, against both schemas on the same cluster.
// Require the same subject and person on repeat. Never join by email.
async function restore(db, old, next, check) {
  const { rows } = await db.query(`SELECT l.subject,l.person_id,l.principal_id,l.revoked,
    p.principal_id AS principal,p.deleted_at,p.legacy_account_id,
    u.email,u."emailVerified" AS verified,u.name
    FROM public.signin_links l LEFT JOIN public.people p ON p.id=l.person_id
    LEFT JOIN auth."user" u ON u.id=l.subject
    WHERE l.hosted ORDER BY l.subject FOR UPDATE OF l`);
  const issues = [];
  for (const [index, r] of rows.entries()) {
    const label = "row " + (index + 1) + ": ";
    const id = r.subject,
      key = digest(old + "\0" + id),
      hosted = digest(next + "\0" + id);
    await db.query("SAVEPOINT return_row");
    let reason = "identity collision";
    try {
      requireMatch(r.principal_id === hosted);
      const {
        rows: [alias],
      } = await db.query(
        "SELECT person_id,subject,hosted,revoked FROM public.signin_links WHERE principal_id=$1",
        [key],
      );
      requireMatch(
        !alias || (!alias.hosted && alias.subject === id && alias.person_id === r.person_id),
      );
      const {
        rows: [previous],
      } = await db.query(
        'SELECT email,"emailVerified" AS verified FROM neon_auth."user" WHERE id=$1 FOR UPDATE',
        [id],
      );
      requireMatch(!previous || alias);
      const deleted = r.deleted_at || (!r.principal && r.revoked);
      if (check) {
        requireMatch(
          !(await db.query('SELECT FROM neon_auth."session" WHERE "userId"=$1', [id])).rowCount,
        );
        requireMatch(
          !(
            await db.query(
              `SELECT FROM neon_auth.account WHERE "userId"=$1 AND "providerId"='credential'`,
              [id],
            )
          ).rowCount,
        );
      } else {
        await db.query('DELETE FROM neon_auth."session" WHERE "userId"=$1', [id]);
        // An old password or a removed provider must not become active again.
        await db.query(
          `DELETE FROM neon_auth.account a WHERE a."userId"=$1 AND
          ($2 OR a."providerId"<>'google' OR NOT EXISTS
          (SELECT FROM auth.account b WHERE b."userId"=$1 AND b."providerId"='google' AND b."accountId"=a."accountId"))`,
          [id, !!deleted],
        );
        if (previous)
          await db.query(
            "DELETE FROM neon_auth.verification WHERE strpos(lower(identifier),lower($1))>0",
            [previous.email],
          );
      }
      if (deleted) {
        if (check) requireMatch(!previous && r.revoked && (!alias || alias.revoked));
        else {
          await db.query('DELETE FROM neon_auth."user" WHERE id=$1', [id]);
          await db.query("UPDATE public.signin_links SET revoked=true WHERE person_id=$1", [
            r.person_id,
          ]);
        }
        continue;
      }
      requireMatch(
        !r.revoked && !alias?.revoked && (r.principal === key || r.principal === hosted),
      );
      reason = "missing verified sign-in address";
      requireMatch(r.email && r.verified);
      reason = "conflicting destination";
      if (check) {
        requireMatch(
          alias && r.principal === key && previous?.email === r.email && previous.verified,
        );
        if (r.legacy_account_id)
          requireMatch(
            (
              await db.query("SELECT FROM public.accounts WHERE id=$1 AND principal_id=$2", [
                r.legacy_account_id,
                key,
              ])
            ).rowCount === 1,
          );
        continue;
      }
      if (previous)
        await db.query(
          'UPDATE neon_auth."user" SET email=$2,"emailVerified"=true,"updatedAt"=now() WHERE id=$1',
          [id, r.email],
        );
      else
        await db.query(
          'INSERT INTO neon_auth."user"(id,email,name,"emailVerified","createdAt","updatedAt") VALUES($1,$2,$3,true,now(),now())',
          [id, r.email, r.name],
        );
      if (!alias)
        await db.query("INSERT INTO public.signin_links VALUES($1,$2,$3,false,false)", [
          key,
          r.person_id,
          id,
        ]);
      await db.query("UPDATE public.people SET principal_id=$2,email=$3 WHERE id=$1", [
        r.person_id,
        key,
        r.email,
      ]);
      if (r.legacy_account_id)
        requireMatch(
          (
            await db.query(
              "UPDATE public.accounts SET principal_id=$2,email=$3 WHERE id=$1 AND principal_id=$4",
              [r.legacy_account_id, key, r.email, r.principal],
            )
          ).rowCount === 1,
        );
    } catch {
      await db.query("ROLLBACK TO SAVEPOINT return_row");
      issues.push(label + reason);
    } finally {
      await db.query("RELEASE SAVEPOINT return_row");
    }
  }
  if (issues.length) throw new Report(issues.join("\n"));
  return rows.length;
}
