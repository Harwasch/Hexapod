// Scheduled alongside retention. Only the sign-in service decrypts provider grants.
import { pathToFileURL } from "node:url";
import { symmetricDecrypt } from "better-auth/crypto";
import pg from "pg";

function enabled(env) {
  return (
    env.AUTH_SELF_HOSTED === "true" && env.ORGANIZATIONS === "true" && env.DATA_EXPORT === "true"
  );
}

export async function revokeDue(db, env, send = fetch) {
  if (!enabled(env)) return;
  const { rows } = await db.query("SELECT * FROM auth.pending_apple()");
  let failed = false;
  for (const row of rows) {
    try {
      if (!env.APPLE_CLIENT_ID || !env.APPLE_CLIENT_SECRET || !env.AUTH_SECRET) throw Error();
      const token = await symmetricDecrypt({
        key: env.AUTH_SECRET,
        data: row.refresh || row.access,
      });
      if (!token) throw Error();
      const reply = await send("https://appleid.apple.com/auth/revoke", {
        method: "POST",
        redirect: "error",
        signal: AbortSignal.timeout(10000),
        body: new URLSearchParams({
          client_id: env.APPLE_CLIENT_ID,
          client_secret: env.APPLE_CLIENT_SECRET,
          token,
          token_type_hint: row.refresh ? "refresh_token" : "access_token",
        }),
      });
      if (!reply.ok) throw Error();
      const result = await db.query(
        `UPDATE auth.account SET "refreshToken"=NULL,"accessToken"=NULL
        WHERE id=$1 AND "providerId"='apple' AND "refreshToken" IS NOT DISTINCT FROM $2
          AND "accessToken" IS NOT DISTINCT FROM $3`,
        [row.id, row.refresh, row.access],
      );
      if (result.rowCount !== 1) throw Error();
    } catch {
      failed = true;
    }
  }
  if (failed) throw Error("Apple revocation pending");
}

if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href &&
  enabled(process.env)
) {
  const db = new pg.Client({ connectionString: process.env.AUTH_DATABASE_URL });
  try {
    if (!process.env.AUTH_DATABASE_URL) throw Error();
    await db.connect();
    await revokeDue(db, process.env);
  } catch {
    console.error("Apple revocation pending");
    process.exitCode = 1;
  } finally {
    await db.end();
  }
}
