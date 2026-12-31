import test from "node:test";
import assert from "node:assert/strict";
import { onRequest as legacy } from "../../../functions/neon-auth/[[path]].js";
import { onRequest } from "../../../functions/auth/[[path]].js";
import { options } from "../options.mjs";
import { makeSender } from "../mail.mjs";
import { dispatch, limits } from "../service.mjs";
const origin = "https://app.example.com";
const request = (path, method = "GET") =>
  new Request(origin + path, { method, headers: { origin } });
test("off uses the untouched Neon proxy only", async (t) => {
  const upstream = t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(init.headers.get("cookie"), "__Secure-neon-auth.sample=fake");
    assert.equal(init.headers.get("origin"), origin);
    return Response.json(
      { ok: true },
      {
        headers: {
          "set-cookie":
            "__Secure-neon-auth.sample=fake; Domain=example.com; HttpOnly; SameSite=None",
        },
      },
    );
  });
  for (const value of [undefined, "false", "1"]) {
    const env = {
      AUTH_SELF_HOSTED: value,
      NEON_AUTH_URL: "https://app.neonauth.example.neon.tech/auth",
    };
    for (const [path, method] of [
      ["get-session", "GET"],
      ["sign-in/email-otp", "POST"],
      ["sso/register", "POST"],
    ]) {
      const get = async (flags) => {
        const req = request("/neon-auth/" + path, method);
        req.headers.set("cookie", "__Secure-neon-auth.sample=fake; teloverse.other=fake");
        return legacy({ env: flags, request: req });
      };
      const a = await get({ NEON_AUTH_URL: env.NEON_AUTH_URL }),
        b = await get(env);
      assert.equal(a.status, path === "sso/register" ? 404 : 200);
      assert.equal(a.status, b.status);
      assert.deepEqual([...a.headers], [...b.headers]);
      assert.equal(await a.text(), await b.text());
      if (a.status === 200) {
        assert.equal(
          a.headers.get("set-cookie"),
          "__Secure-neon-auth.sample=fake; HttpOnly; Secure; SameSite=Lax",
        );
        assert.equal(upstream.mock.calls.at(-1).arguments[0], env.NEON_AUTH_URL + "/" + path);
      }
      assert.equal(
        (await onRequest({ env, request: request("/auth/" + path, method) })).status,
        404,
      );
    }
  }
  assert.equal(upstream.mock.callCount(), 12);
});
test("no activation by a path or flag alone", async () => {
  for (const path of [
    "sign-in/sso",
    "sso/saml2/sp/acs/saml",
    "scim/v2/Users",
    "delete-user",
    "change-email",
    "change-password",
    "two-factor/disable",
    "list-sessions",
    "sso/register",
    "token",
    "sign-in/email/",
  ]) {
    const r = await dispatch(request("/auth/" + path, "POST"), {
      AUTH_SELF_HOSTED: "true",
      AUTH_ORIGIN: origin,
    });
    assert.equal(r.status, 404, path);
  }
});
test("development and memory delivery never log message data", async (t) => {
  const log = t.mock.method(console, "info", () => undefined);
  const mail = { email: "mail@example.com", otp: crypto.randomUUID() };
  await makeSender({ AUTH_MAIL: "console", AUTH_ORIGIN: "http://localhost:3000" })(mail);
  assert.deepEqual(
    log.mock.calls.map((x) => x.arguments),
    [["Teloverse mail queued"]],
  );
  assert.throws(() => makeSender({ AUTH_MAIL: "console", AUTH_ORIGIN: origin }));
});
test("address and IP rate limits are cumulative across requests", async () => {
  const calls = [];
  const db = {
    query: async (_, params) => {
      calls.push(params);
      return { rowCount: 1 };
    },
  };
  await limits(db, "127.0.0.1", " A@EXAMPLE.COM ");
  await limits(db, "127.0.0.1", "a@example.com");
  assert.equal(calls.length, 4);
  assert.deepEqual(calls[0], calls[2]);
  assert.deepEqual(calls[1], calls[3]);
  assert(!JSON.stringify(calls).includes("example.com"));
  await assert.rejects(limits({ query: async () => ({ rowCount: 0 }) }, "127.0.0.1"));
});

test("SSO requires a verified address on the configured provider domain", async () => {
  const plugins = options(
    { AUTH_ORIGIN: origin, SSO: "true" },
    null,
    null,
    [{ providerId: "work", domain: "example.com" }],
    "/sso/callback/work",
    {},
  ).plugins;
  const resolve = plugins.find((p) => p.id === "sso").options.resolveUser;
  for (const [email, emailVerified, expected] of [
    ["member@example.com", true, "continue"],
    ["member@example.com", false, "reject"],
    ["member@else.example.com", true, "reject"],
  ]) {
    assert.equal(
      (await resolve({ providerId: "work", providerUser: { email, emailVerified } })).action,
      expected,
    );
  }
});
test("configured mail uses only the HTTPS gateway and fails on delivery errors", async (t) => {
  const network = t.mock.method(
    globalThis,
    "fetch",
    async () => new Response(null, { status: 500 }),
  );
  const env = {
    AUTH_MAIL_URL: "https://mail.example.com/send",
    AUTH_MAIL_SECRET: crypto.randomUUID(),
  };
  await assert.rejects(
    makeSender(env)({ email: "test@example.com", type: "sign-in", otp: crypto.randomUUID() }),
  );
  assert.equal(network.mock.calls[0].arguments[1].redirect, "error");
  assert.throws(() => makeSender({ ...env, AUTH_MAIL_URL: "http://mail.example.com/send" }));
});
test("freshness survives cookie replacement and cannot be supplied by the client", async () => {
  const previous = { current: { userId: "fixed", loginAt: new Date(0), method: "primary" } };
  const settings = options({ AUTH_ORIGIN: origin }, null, null, [], "/security", previous);
  const create = settings.databaseHooks.session.create.before;
  const result = await create({ userId: "fixed", loginAt: new Date(), method: "passkey" });
  assert.equal(+result.data.loginAt, 0);
  assert.equal(result.data.method, "primary");
  assert.equal(await create({ userId: "other" }), false);
});
