// Remember that a person signed in with this browser. It grants no access. It only
// counts this browser's own tries apart from what strangers do to the address.
import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";
const DAYS = 180;
const name = (secure) => (secure ? "__Host-teloverse.known" : "teloverse.known");
const digest = (value) => createHash("sha256").update(value).digest("hex");
const sign = (id, env) =>
  createHmac("sha256", env.AUTH_SECRET)
    .update("known-browser:" + id)
    .digest("base64url");

export function carried(req, env, secure) {
  const field = name(secure) + "=";
  const values = (req.headers.get("cookie") ?? "")
    .split(";")
    .map((c) => c.trim())
    .filter((c) => c.startsWith(field));
  const [id, proof] = values.length === 1 ? values[0].slice(field.length).split(".") : [];
  if (!id || !proof) return null;
  const expected = Buffer.from(sign(id, env)),
    given = Buffer.from(proof);
  return given.length === expected.length && timingSafeEqual(given, expected) ? digest(id) : null;
}
/** The browser's key when it belongs to the person with this address. */
export async function recognise(db, key, email) {
  if (!key || !email) return null;
  const { rowCount } = await db.query(
    `SELECT FROM known_browser b JOIN "user" u ON u.id=b.uid
     WHERE b.digest=$1 AND b.expires_at>now() AND u.email=$2`,
    [key, email.trim().toLowerCase()],
  );
  return rowCount ? key : null;
}
/** Follow the new login. Its end revokes the browser with it. */
export async function know(db, sid, key, env, secure, headers) {
  const id = randomBytes(24).toString("base64url");
  const { rowCount } = await db.query(
    `INSERT INTO known_browser SELECT $1,"userId",id,now()+make_interval(days=>$3)
     FROM "session" WHERE id=$2`,
    [digest(id), sid, DAYS],
  );
  if (!rowCount) return;
  if (key) await db.query("DELETE FROM known_browser WHERE digest=$1", [key]);
  headers.append(
    "set-cookie",
    `${name(secure)}=${id}.${sign(id, env)}; Path=/; HttpOnly; Max-Age=${DAYS * 86400}; SameSite=Lax` +
      (secure ? "; Secure" : ""),
  );
}
/** Signing out here leaves the browser known. */
export const keep = (db, key) =>
  db.query("UPDATE known_browser SET sid=NULL WHERE digest=$1", [key]);
