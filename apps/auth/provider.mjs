import { inflateRawSync } from "node:zlib";
import { createHash, randomUUID } from "node:crypto";
import { singleAssertion } from "./saml.mjs";

const digest = (state, nonce) =>
  createHash("sha256")
    .update(JSON.stringify([state, nonce]))
    .digest("hex");
const name = (secure) => (secure ? "__Host-teloverse.provider" : "teloverse.provider");
export function browserCookie(nonce, secure) {
  return (
    name(secure) +
    "=" +
    nonce +
    "; Path=/; HttpOnly; Max-Age=" +
    (nonce ? 300 : 0) +
    (secure ? "; SameSite=None; Secure" : "; SameSite=Lax")
  );
}
export async function remember(db, url, provider, link, secure, headers, refuse) {
  const query = new URL(url).searchParams;
  const saml = query.get("SAMLRequest");
  if (!saml && !link) return;
  const state = query.get(saml ? "RelayState" : "state");
  const id = saml
    ? inflateRawSync(Buffer.from(saml, "base64"), { maxOutputLength: 65536 })
        .toString()
        .match(/\sID="([^"]+)"/)?.[1]
    : null;
  if (!state || (saml && !id)) refuse(403);
  const nonce = randomUUID();
  await db.query("INSERT INTO provider_intent VALUES($1,$2,$3,$4,$5,now()+interval '5 minutes')", [
    digest(state, nonce),
    provider,
    id,
    link?.sid,
    link?.org,
  ]);
  headers.append("set-cookie", browserCookie(nonce, secure));
}

export async function consume(db, req, url, raw, provider, acs, refuse) {
  const field = name(url.protocol === "https:") + "=";
  const matches = (req.headers.get("cookie") ?? "")
    .split(";")
    .map((c) => c.trim())
    .filter((c) => c.startsWith(field));
  if (matches.length !== 1) {
    if (acs) refuse(403);
    return;
  }
  const query = acs ? new URLSearchParams(raw) : url.searchParams;
  const states = query.getAll(acs ? "RelayState" : "state");
  if (states.length !== 1 || !states[0]) refuse(403);
  const {
    rows: [intent],
  } = await db.query(
    `DELETE FROM provider_intent WHERE digest=$1 AND provider=$2
    AND expires_at>now() RETURNING sid,org,request_id`,
    [digest(states[0], matches[0].slice(field.length)), provider],
  );
  if (acs && (!intent?.request_id || !singleAssertion(raw, intent.request_id))) refuse(403);
  if (!intent?.sid) return intent;
  const {
    rows: [live],
  } = await db.query(
    `SELECT security_info(s.id,$2) AS info,u.id,u.email FROM "session" s
    JOIN "user" u ON u.id=s."userId" WHERE s.id=$1 AND fresh('disable',s.id) AND u."emailVerified"`,
    [intent.sid, intent.org],
  );
  if (
    !live?.info?.person ||
    live.info.suspended ||
    (!["google", "apple"].includes(provider) && live.info.provider !== provider) ||
    (live.info.missing &&
      (live.info.missing !== "company_login_required" || provider !== live.info.provider))
  )
    refuse(403);
  return { ...intent, user: live.id, email: live.email };
}

export async function unlink(db, user, provider, refuse) {
  // A verified inbox is itself a sign-in method. Serialize alternative
  // removals so that two concurrent requests cannot unlink the last one.
  const conn = await db.connect();
  try {
    await conn.query("BEGIN");
    await conn.query('SELECT id FROM "user" WHERE id=$1 FOR UPDATE', [user.id]);
    const result = await conn.query(
      `DELETE FROM account WHERE "userId"=$1 AND "providerId"=$2 AND (
     EXISTS(SELECT FROM "user" WHERE id=$1 AND "emailVerified")
     OR EXISTS(SELECT FROM passkey WHERE "userId"=$1 AND tested)
     OR EXISTS(SELECT FROM account WHERE "userId"=$1 AND "providerId"<>$2 AND "providerId"='credential' AND password IS NOT NULL))`,
      [user.id, provider],
    );
    if (!result.rowCount) refuse(409);
    await conn.query(
      `DELETE FROM "session" WHERE "userId"=$1 AND
      (split_part(method,'sso:',2)=$2 OR split_part(method,'social:',2)=$2)`,
      [user.id, provider],
    );
    await conn.query("COMMIT");
  } catch (e) {
    await conn.query("ROLLBACK");
    throw e;
  } finally {
    conn.release();
  }
}
