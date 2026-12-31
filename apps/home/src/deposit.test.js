import { afterEach, describe, expect, it, vi } from "vitest";
import { onRequestGet, onRequestPost } from "../functions/deposit.js";

const env = { STRIPE_PUBLISHABLE_KEY: "pk_test_x", STRIPE_SECRET_KEY: "sk_test_x" };
const ask = (body, origin = "https://home.example", e = env) =>
  onRequestPost({
    env: e,
    request: new Request("https://home.example/deposit", {
      method: "POST",
      headers: { Origin: origin },
      body: JSON.stringify(body),
    }),
  });
const token = "q3VtN8sYw1Zr5KdLx7Bm2AqW9eRt4uYp";
// Our API answers first, whether it holds that request; then Stripe.
const stripe = (status, body, held = 200) => {
  const f = vi.fn(async (url) =>
    String(url).startsWith("https://api.stripe.com/")
      ? Response.json(body, { status })
      : Response.json({ received: false }, { status: held }),
  );
  vi.stubGlobal("fetch", f);
  return f;
};
afterEach(() => vi.unstubAllGlobals());

describe("the drone scan deposit", () => {
  it("offers no key until both are set, and never the secret one", async () => {
    expect(await onRequestGet({ env: {} }).json()).toEqual({ key: null });
    expect(await onRequestGet({ env: { STRIPE_PUBLISHABLE_KEY: "pk" } }).json()).toEqual({
      key: null,
    });
    expect(await onRequestGet({ env }).json()).toEqual({ key: "pk_test_x" });
  });

  it("takes no real money yet", async () => {
    const live = { STRIPE_PUBLISHABLE_KEY: "pk_live_x", STRIPE_SECRET_KEY: "sk_live_x" };
    const f = stripe(200, {});
    expect(await onRequestGet({ env: live }).json()).toEqual({ key: null });
    expect((await ask({ token }, "https://home.example", live)).status).toBe(503);
    expect(f).not.toHaveBeenCalled();
  });

  it("charges its own price, whatever the page asks", async () => {
    const f = stripe(200, { client_secret: "cs", id: "pi" });
    const r = await ask({ token, amount: 1 });
    expect(await r.json()).toEqual({ secret: "cs" });
    expect(f.mock.calls[1][1].body.get("amount")).toBe("10000");
  });

  it("opens one payment per request, and none without one", async () => {
    const f = stripe(200, { client_secret: "cs" });
    await ask({ token });
    await ask({ token });
    await ask({ token: token.toLowerCase() });
    const opened = f.mock.calls.filter(([url]) => url.startsWith("https://api.stripe.com/"));
    const keys = opened.map(([, sent]) => sent.headers["Idempotency-Key"]);
    expect(keys[0]).toBe(keys[1]);
    expect(keys[2]).not.toBe(keys[0]);
    expect(JSON.stringify(opened.map(([, s]) => [s.headers, [...s.body]]))).not.toContain(token);
    for (const [held, said] of [
      [404, 404],
      [410, 404],
      [500, 502],
    ]) {
      const g = stripe(200, { client_secret: "cs" }, held);
      expect((await ask({ token })).status).toBe(said);
      expect(g).toHaveBeenCalledTimes(1);
    }
  });

  it("asks Stripe for nothing when the request is wrong", async () => {
    const f = stripe(200, {});
    expect((await ask({ token: "nope" })).status).toBe(400);
    expect((await ask({ token }, "https://other.example")).status).toBe(403);
    expect((await ask({ token }, "https://home.example", {})).status).toBe(503);
    expect(f).not.toHaveBeenCalled();
  });

  it("keeps Stripe's own error to itself", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    stripe(401, { error: { message: "Invalid API Key sk_test_x" } });
    const r = await ask({ token });
    expect(r.status).toBe(502);
    expect(await r.text()).not.toContain("sk_test");
  });
});
