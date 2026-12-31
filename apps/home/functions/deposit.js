// /deposit, a Cloudflare Pages function: takes the refundable deposit for a drone scan with Stripe.
// GET gives the page Stripe's public key, or null while no account is connected, and the page then
// shows its preview. POST opens the one payment, of exactly DEPOSIT, that belongs to a scan request.
// The card itself goes from the browser straight to Stripe. The secret key never leaves here.
import { DEPOSIT } from "./price.js";

const STATUS = "https://twin-api.fly.dev/api/v1/scan-requests/video/status";

const answer = (body, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
// Test keys only, until Harrison says yes to real money.
const connected = (env) =>
  /^pk_test_/.test(env.STRIPE_PUBLISHABLE_KEY) && /^(sk|rk)_test_/.test(env.STRIPE_SECRET_KEY);

export const onRequestGet = ({ env }) =>
  answer({ key: connected(env) ? env.STRIPE_PUBLISHABLE_KEY : null });

export async function onRequestPost({ request, env }) {
  if (!connected(env)) return answer({ error: "unavailable" }, 503);
  if (request.headers.get("Origin") !== new URL(request.url).origin)
    return answer({ error: "forbidden" }, 403);
  // A payment needs a scan request we really hold, known by the token of its private link, and a
  // request has one payment. The API limits how many requests anyone can make, so a script can't open
  // payments here without end, which is how stolen cards get tried out.
  const { token } = (await request.json().catch(() => null)) ?? {};
  if (typeof token !== "string" || !/^[\w-]{20,64}$/.test(token))
    return answer({ error: "request" }, 400);
  const held = await fetch(STATUS, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  }).catch(() => null);
  if (held?.status === 404 || held?.status === 410) return answer({ error: "request" }, 404);
  if (!held?.ok) return answer({ error: "unavailable" }, 502);
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
  // As the API stores it (scan_requests.video_token_hash), so a payment leads back to its request.
  const id = [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("");
  const made = await fetch("https://api.stripe.com/v1/payment_intents", {
    method: "POST",
    // The same request always gets the same payment back, so a second try can't charge twice.
    headers: {
      Authorization: `Bearer ${env.STRIPE_SECRET_KEY}`,
      "Idempotency-Key": `deposit-${id}`,
    },
    body: new URLSearchParams({
      amount: DEPOSIT.amount,
      currency: DEPOSIT.currency,
      // Cards only, which is also how Apple Pay and Google Pay arrive.
      "payment_method_types[]": "card",
      description: "Refundable deposit to reserve a drone scan",
      "metadata[kind]": "drone-scan-deposit",
      "metadata[request]": id,
    }),
  });
  if (!made.ok) {
    console.error("Stripe refused the deposit", made.status);
    return answer({ error: "unavailable" }, 502);
  }
  return answer({ secret: (await made.json()).client_secret });
}
