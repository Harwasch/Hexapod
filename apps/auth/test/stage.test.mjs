import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, mkdtempSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";

test("an ordinary Pages build has only the existing routes and compatibility settings", async () => {
  const config = readFileSync(new URL("../../../wrangler.toml", import.meta.url), "utf8");
  assert.doesNotMatch(config, /nodejs_compat|AUTH_SELF_HOSTED/);
  assert(!existsSync(new URL("../../../functions/auth", import.meta.url)));
  const { stage } = await import("../stage.mjs");
  const parent = mkdtempSync(join(tmpdir(), "auth-stage-"));
  const out = join(parent, "site");
  try {
    for (const flag of [undefined, "false", "1"]) {
      assert.equal(stage(out, flag), false);
      assert(!existsSync(out));
    }
    assert(stage(out, "true"));
    const built = readFileSync(join(out, "wrangler.toml"), "utf8");
    assert.match(built, /^compatibility_flags = \["nodejs_compat"\]$/m);
    assert.match(built, /^AUTH_SELF_HOSTED = "true"$/m);
    for (const route of ["auth", "neon-auth", "r2"])
      assert(existsSync(join(out, "functions", route, "[[path]].js")));
    assert.throws(() => stage(out, "true"));
  } finally {
    rmSync(parent, { recursive: true, force: true });
  }
});
