// /deposit, a Cloudflare Pages function: takes the refundable deposit for a drone scan with Stripe.
// GET gives the page Stripe's public key, or null while no account is connected, and the page then
// shows its preview. POST opens a payment of exactly DEPOSIT for one email address. The card itself
// goes from the browser straight to Stripe. The secret key never leaves here.
import { DEPOSIT } from "./price.js";

const answer = (body, status = 200) =>
  Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
// Test keys only. Real ones first need a limit or a bot check on POST: without one, a script could open
// payments here without end, which is how stolen cards get tried out.
const connected = (env) =>
  /^pk_test_/.test(env.STRIPE_PUBLISHABLE_KEY) && /^(sk|rk)_test_/.test(env.STRIPE_SECRET_KEY);

export const onRequestGet = ({ env }) =>
  answer({ key: connected(env) ? env.STRIPE_PUBLISHABLE_KEY : null });

export async function onRequestPost({ request, env }) {
  if (!connected(env)) return answer({ error: "unavailable" }, 503);
  if (request.headers.get("Origin") !== new URL(request.url).origin)
    return answer({ error: "forbidden" }, 403);
  const { email } = await request.json().catch(() => ({}));
  if (typeof email !== "string" || email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
    return answer({ error: "email" }, 400);
  const made = await fetch("https://api.stripe.com/v1/payment_intents", {
    method: "POST",
    headers: { Authorization: `Bearer ${env.STRIPE_SECRET_KEY}` },
    body: new URLSearchParams({
      amount: DEPOSIT.amount,
      currency: DEPOSIT.currency,
      // Cards only, which is also how Apple Pay and Google Pay arrive.
      "payment_method_types[]": "card",
      receipt_email: email,
      description: "Refundable deposit to reserve a drone scan",
      "metadata[kind]": "drone-scan-deposit",
    }),
  });
  if (!made.ok) {
    console.error("Stripe refused the deposit", made.status);
    return answer({ error: "unavailable" }, 502);
  }
  return answer({ secret: (await made.json()).client_secret });
}
