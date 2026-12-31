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
            // Their old row may later hold an address that someone new has here.
            if (mode === "apply")
              await db.query("INSERT INTO auth.skipped VALUES($1) ON CONFLICT DO NOTHING", [id]);
            if (mode === "rollback")
              await db.query("DELETE FROM auth.skipped WHERE subject=$1", [id]);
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
        await db.query("DELETE FROM auth.skipped WHERE subject=$1", [id]);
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
// Require the same subject and person on repeat. Never join by email. The managed
// service keys people by uuid or by text, so compare its ids as text. Two steps:
// close and free every address that changed hands, then write the current ones.
async function restore(db, old, next, check) {
  const { rows } = await db.query(`SELECT l.subject,l.person_id,l.principal_id,l.revoked,
    p.principal_id AS principal,p.deleted_at,p.legacy_account_id,
    u.email,u."emailVerified" AS verified,u.name
    FROM public.signin_links l LEFT JOIN public.people p ON p.id=l.person_id
    LEFT JOIN auth."user" u ON u.id=l.subject
    WHERE l.hosted ORDER BY l.subject FOR UPDATE OF l`);
  const issues = [],
    linked = new Set(rows.map((r) => r.subject));
  // The operator's protected output names the subject, never an address.
  async function each(list, work) {
    const done = [];
    for (const r of list) {
      await db.query("SAVEPOINT return_row");
      const step = { reason: "identity collision" };
      try {
        if (await work(r, step)) done.push(r);
      } catch {
        await db.query("ROLLBACK TO SAVEPOINT return_row");
        issues.push("row " + (rows.indexOf(r) + 1) + ": subject " + r.subject + ": " + step.reason);
      } finally {
        await db.query("RELEASE SAVEPOINT return_row");
      }
    }
    return done;
  }
  const forget = (address) =>
    db.query("DELETE FROM neon_auth.verification WHERE strpos(lower(identifier),lower($1))>0", [
      address,
    ]);
  const park = (id) =>
    db.query(
      'UPDATE neon_auth."user" SET email=$2,"emailVerified"=false,"updatedAt"=now() WHERE id::text=$1',
      [id, "parked-" + digest(id) + "@teloverse.invalid"],
    );

  const living = await each(rows, async (r, step) => {
    const id = r.subject;
    r.key = digest(old + "\0" + id);
    r.hosted = digest(next + "\0" + id);
    requireMatch(r.principal_id === r.hosted);
    const {
      rows: [alias],
    } = await db.query(
      "SELECT person_id,subject,hosted,revoked FROM public.signin_links WHERE principal_id=$1",
      [r.key],
    );
    r.alias = alias;
    requireMatch(
      !alias || (!alias.hosted && alias.subject === id && alias.person_id === r.person_id),
    );
    const {
      rows: [previous],
    } = await db.query(
      'SELECT email,"emailVerified" AS verified FROM neon_auth."user" WHERE id::text=$1 FOR UPDATE',
      [id],
    );
    r.previous = previous;
    requireMatch(!previous || alias);
    const deleted = r.deleted_at || (!r.principal && r.revoked);
    if (check) {
      requireMatch(
        !(await db.query('SELECT FROM neon_auth."session" WHERE "userId"::text=$1', [id])).rowCount,
      );
      requireMatch(
        !(
          await db.query(
            `SELECT FROM neon_auth.account WHERE "userId"::text=$1 AND "providerId"='credential'`,
            [id],
          )
        ).rowCount,
      );
    } else {
      await db.query('DELETE FROM neon_auth."session" WHERE "userId"::text=$1', [id]);
      // An old password or a removed provider must not become active again.
      await db.query(
        `DELETE FROM neon_auth.account a WHERE a."userId"::text=$1 AND
        ($2 OR a."providerId"<>'google' OR NOT EXISTS
        (SELECT FROM auth.account b WHERE b."userId"=$1 AND b."providerId"='google' AND b."accountId"=a."accountId"))`,
        [id, !!deleted],
      );
      if (previous) await forget(previous.email);
    }
    if (deleted) {
      if (check) requireMatch(!previous && r.revoked && (!alias || alias.revoked));
      else {
        await db.query('DELETE FROM neon_auth."user" WHERE id::text=$1', [id]);
        await db.query("UPDATE public.signin_links SET revoked=true WHERE person_id=$1", [
          r.person_id,
        ]);
      }
      return false;
    }
    requireMatch(!r.revoked && (r.principal === r.key || r.principal === r.hosted));
    step.reason = "missing verified sign-in address";
    requireMatch(r.email && r.verified);
    step.reason = "conflicting destination";
    if (check) {
      requireMatch(alias && !alias.revoked && r.principal === r.key);
      requireMatch(previous?.email === r.email && previous.verified);
      if (r.legacy_account_id)
        requireMatch(
          (
            await db.query("SELECT FROM public.accounts WHERE id=$1 AND principal_id=$2", [
              r.legacy_account_id,
              r.key,
            ])
          ).rowCount === 1,
        );
      return false;
    }
    return true;
  });

  // Free the addresses. Everyone linked gets their own back below. An unverified
  // leftover proved nothing, and a row left out of the move belongs to no account here,
  // so neither keeps an address from its verified owner. Anyone else stops the return.
  const skipped = new Set(
    (await db.query("SELECT subject FROM auth.skipped")).rows.map((r) => r.subject),
  );
  const freed = await each(living, async (r, step) => {
    step.reason = "conflicting destination";
    if (r.previous && r.previous.email !== r.email) await park(r.subject);
    const { rows: holders } = await db.query(
      `SELECT id::text AS id,"emailVerified" AS verified FROM neon_auth."user"
       WHERE lower(email)=lower($1) AND id::text<>$2 FOR UPDATE`,
      [r.email, r.subject],
    );
    for (const holder of holders) {
      if (linked.has(holder.id)) continue;
      requireMatch(!holder.verified || skipped.has(holder.id));
      await park(holder.id);
      for (const table of ['"session"', "account"])
        await db.query("DELETE FROM neon_auth." + table + ' WHERE "userId"::text=$1', [holder.id]);
      await forget(r.email);
    }
    return true;
  });

  await each(freed, async (r, step) => {
    step.reason = "conflicting destination";
    if (r.previous)
      await db.query(
        'UPDATE neon_auth."user" SET email=$2,"emailVerified"=true,"updatedAt"=now() WHERE id::text=$1',
        [r.subject, r.email],
      );
    else
      await db.query(
        'INSERT INTO neon_auth."user"(id,email,name,"emailVerified","createdAt","updatedAt") VALUES($1,$2,$3,true,now(),now())',
        [r.subject, r.email, r.name],
      );
    if (!r.alias)
      await db.query("INSERT INTO public.signin_links VALUES($1,$2,$3,false,false)", [
        r.key,
        r.person_id,
        r.subject,
      ]);
    // A security change ended the old link. Its old sessions and passwords are gone now.
    else if (r.alias.revoked)
      await db.query("UPDATE public.signin_links SET revoked=false WHERE principal_id=$1", [r.key]);
    await db.query("UPDATE public.people SET principal_id=$2,email=$3 WHERE id=$1", [
      r.person_id,
      r.key,
      r.email,
    ]);
    if (r.legacy_account_id)
      requireMatch(
        (
          await db.query(
            "UPDATE public.accounts SET principal_id=$2,email=$3 WHERE id=$1 AND principal_id=$4",
            [r.legacy_account_id, r.key, r.email, r.principal],
          )
        ).rowCount === 1,
      );
    return true;
  });
  if (issues.length) throw new Report(issues.join("\n"));
  return rows.length;
}
