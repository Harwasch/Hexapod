import { memoryAdapter } from "better-auth/adapters/memory";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import test from "node:test";
import { betterAuth } from "better-auth";
import { emailOTP } from "better-auth/plugins";

test("an email sign-in returns a user and a session cookie that signs out", async () => {
  let code;
  const origin = "http://localhost";
  const email = randomBytes(8).toString("hex") + "@example.com";
  const auth = betterAuth({
    baseURL: origin,
    database: memoryAdapter({ user: [], verification: [], session: [], account: [] }),
    secret: randomBytes(32).toString("hex"),
    telemetry: { enabled: false },
    plugins: [
      emailOTP({
        async sendVerificationOTP({ otp }) {
          code = otp;
        },
      }),
    ],
  });
  function request(path, body, cookie) {
    return auth.handler(
      new Request(origin + "/api/auth/" + path, {
        method: body ? "POST" : "GET",
        headers: {
          "Content-Type": "application/json",
          Origin: origin,
          ...(cookie && { Cookie: cookie }),
        },
        ...(body && { body: JSON.stringify(body) }),
      }),
    );
  }
  const send = await request("email-otp/send-verification-otp", { email, type: "sign-in" });
  assert.equal(send.status, 200);
  assert.ok(code);
  const signIn = () => request("sign-in/email-otp", { email, otp: code });
  const response = await signIn();
  assert.equal(response.status, 200);
  const { token, user } = await response.json();
  assert.ok(token && user.id);
  const cookie = response.headers
    .getSetCookie()
    .map((v) => v.split(";")[0])
    .join("; ");
  assert.ok(cookie);
  const session = async () => (await request("get-session", null, cookie)).json();
  assert.ok((await session()).user.id === user.id);
  assert.equal((await signIn()).status, 400);
  assert.equal((await request("sign-out", {}, cookie)).status, 200);
  assert.ok((await session()) === null);
});
