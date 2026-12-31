import assert from "node:assert/strict";
import { test } from "node:test";
import { legalPages } from "../../apps/web/scripts/legal.mjs";
import { webTestEnvironment } from "./web-env.mjs";

test("the off browser never has an approval", () => {
  const env = webTestEnvironment({ LEGAL_LIVE: "false", LEGAL_REVIEW: "old" });
  assert.equal(env.LEGAL_REVIEW, undefined);
  assert.equal(legalPages(env, "app", false), false);
});

test("the test website uses only local sample documents at the API version", () => {
  const env = webTestEnvironment({
    LEGAL_LIVE: "true",
    LEGAL_APPROVAL: "other",
    TERMS_VERSION: "test",
    PRIVACY_VERSION: "test",
  });
  assert.equal(env.LEGAL_VERSION, "test");
  assert.ok(legalPages(env, "app", false));
  assert.throws(() => legalPages({ ...env, LEGAL_VERSION: "changed" }, "app", false));
});
