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
const stripe = (status, body) => {
  const f = vi.fn(async () => Response.json(body, { status }));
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
    expect((await ask({ email: "a@b.co" }, "https://home.example", live)).status).toBe(503);
    expect(f).not.toHaveBeenCalled();
  });

  it("charges its own price, whatever the page asks", async () => {
    const f = stripe(200, { client_secret: "cs", id: "pi" });
    const r = await ask({ email: "a@b.co", amount: 1 });
    expect(await r.json()).toEqual({ secret: "cs" });
    expect(f.mock.calls[0][1].body.get("amount")).toBe("10000");
    expect(f.mock.calls[0][1].body.get("receipt_email")).toBe("a@b.co");
  });

  it("asks Stripe for nothing when the request is wrong", async () => {
    const f = stripe(200, {});
    expect((await ask({ email: "nope" })).status).toBe(400);
    expect((await ask({ email: "a@b.co" }, "https://other.example")).status).toBe(403);
    expect((await ask({ email: "a@b.co" }, "https://home.example", {})).status).toBe(503);
    expect(f).not.toHaveBeenCalled();
  });

  it("keeps Stripe's own error to itself", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    stripe(401, { error: { message: "Invalid API Key sk_test_x" } });
    const r = await ask({ email: "a@b.co" });
    expect(r.status).toBe(502);
    expect(await r.text()).not.toContain("sk_test");
  });
});
