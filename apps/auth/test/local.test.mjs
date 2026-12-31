import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { createRequire } from "node:module";
import { once } from "node:events";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { setTimeout as sleep } from "node:timers/promises";
import { pages, stop } from "./local.mjs";

// A function without sign-in or a database: only the local runtime is under test.
async function visit(count, env) {
  const dir = mkdtempSync(join(tmpdir(), "sign-in-local-"));
  let child;
  try {
    mkdirSync(join(dir, "functions"));
    mkdirSync(join(dir, "static"));
    writeFileSync(
      join(dir, "functions/[[path]].js"),
      'export const onRequest = () => new Response("ok");',
    );
    const probe = createServer().listen(0, "127.0.0.1");
    await once(probe, "listening");
    const { port } = probe.address();
    await new Promise((resolve) => probe.close(resolve));
    child = pages(dir, port, env?.(dir));
    const get = (signal) =>
      fetch("http://127.0.0.1:" + port, { signal }).then((response) => response.text());
    let ready;
    for (let i = 0; i < 150 && !ready && child.exitCode === null; i++) {
      ready = await get().catch(() => null);
      if (!ready) await sleep(200);
    }
    assert.equal(ready, "ok", "Local runtime failed to start");
    for (let i = 0; i < count; i++) assert.equal(await get(AbortSignal.timeout(15000)), "ok");
    return existsSync(join(dir, ".wrangler/state/v3/observability"));
  } finally {
    await stop(child);
    rmSync(dir, { recursive: true, force: true, maxRetries: 5 });
  }
}

test("the local workerd runtime writes no traces to disk", async () => {
  assert.equal(await visit(1), false);
});

const strace = spawnSync("strace", ["--kill-on-exit", "-o", "/dev/null", "true"]).status === 0;
test(
  "a slow disk does not hold up an answer on workerd",
  { skip: !strace && "needs strace" },
  async () => {
    const load = createRequire(createRequire(import.meta.url).resolve("wrangler/package.json"));
    const { default: workerd } = createRequire(load.resolve("miniflare"))("workerd");
    // Starting takes about 40 flushes. The hundredth takes longer than a flow waits.
    await visit(200, (dir) => {
      const path = join(dir, "workerd");
      writeFileSync(
        path,
        `#!/bin/sh\nexec strace --kill-on-exit -f -o /dev/null -e trace=fsync,fdatasync -e inject=fsync,fdatasync:delay_enter=20000000:when=100 '${workerd}' "$@"\n`,
      );
      chmodSync(path, 0o700);
      return { MINIFLARE_WORKERD_PATH: path };
    });
  },
);
