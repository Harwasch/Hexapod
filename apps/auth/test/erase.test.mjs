import { test } from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { symmetricEncrypt } from "better-auth/crypto";
import { revokeDue } from "../erase.mjs";

test("revoke only a due Apple grant and keep the grant on failure", async () => {
  const secret = randomBytes(32).toString("hex");
  const env = {
    AUTH_SELF_HOSTED: "true",
    DATA_EXPORT: "true",
    ORGANIZATIONS: "true",
    AUTH_SECRET: secret,
    APPLE_CLIENT_ID: "test",
    APPLE_CLIENT_SECRET: randomBytes(32).toString("hex"),
  };
  const grant = randomBytes(32).toString("hex");
  const row = {
    id: "one",
    refresh: await symmetricEncrypt({ key: secret, data: grant }),
    access: null,
  };
  let cleared = false;
  const queries = [];
  const db = {
    query: async (sql, params) => {
      queries.push(sql);
      if (sql.includes("pending_apple")) return { rows: [row] };
      if (sql.includes("UPDATE")) {
        assert.deepEqual(params, [row.id, row.refresh, row.access]);
        cleared = true;
        return { rowCount: 1 };
      }
      return {};
    },
  };
  let attempts = 0;
  const send = async (url, init) => {
    attempts++;
    assert.equal(url, "https://appleid.apple.com/auth/revoke");
    assert.equal(init.redirect, "error");
    assert.ok(init.body.get("token") === grant);
    assert.equal(init.body.get("token_type_hint"), "refresh_token");
    return new Response(null, { status: attempts === 1 ? 503 : 200 });
  };
  for (const flag of ["AUTH_SELF_HOSTED", "DATA_EXPORT", "ORGANIZATIONS"]) {
    await revokeDue(db, { ...env, [flag]: "false" }, send);
  }
  assert.equal(queries.length, 0);
  await assert.rejects(revokeDue(db, env, send));
  assert.equal(cleared, false);
  await revokeDue(db, env, send);
  assert.equal(attempts, 2);
  assert.ok(cleared);
});
