// Limits count people, not the proxy they share. Only the site's own function
// may name a visitor, and it proves itself with a secret both ends hold.
import { createHash, timingSafeEqual } from "node:crypto";
import { isIP } from "node:net";
const NAMED = "x-teloverse-client",
  PROOF = "x-teloverse-proxy";
const secret = (env) => (env.AUTH_PROXY_SECRET?.length >= 32 ? env.AUTH_PROXY_SECRET : null);
const digest = (value) => createHash("sha256").update(value).digest();

/** The visitor behind the site's function, otherwise the peer address. */
export function visitor(headers, env, peer) {
  const known = secret(env),
    named = headers.get(NAMED);
  if (known && isIP(named ?? "")) {
    if (timingSafeEqual(digest(headers.get(PROOF) ?? ""), digest(known))) return named;
  }
  return peer ?? "unknown";
}

/** Headers for a site function that passes a request on to another server of
 * ours. Cloudflare sets CF-Connecting-IP itself, so a browser cannot choose it. */
export function through(request, env) {
  const headers = new Headers(request.headers);
  headers.delete(NAMED);
  headers.delete(PROOF);
  const known = secret(env),
    ip = request.headers.get("cf-connecting-ip");
  if (known && ip) {
    headers.set(NAMED, ip);
    headers.set(PROOF, known);
  }
  return headers;
}
