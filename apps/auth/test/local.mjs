// Runs a folder of Pages Functions on workerd, for tests on this machine only.
import { spawn } from "node:child_process";
import { once } from "node:events";
import { fileURLToPath } from "node:url";

const loopback = new URL("../../../scripts/test_loopback/network.mjs", import.meta.url).href;
const wrangler = fileURLToPath(new URL("../node_modules/.bin/wrangler", import.meta.url));
export function pages(cwd, port, env = {}) {
  return spawn(
    wrangler,
    [
      "pages",
      "dev",
      "static",
      "--ip",
      "127.0.0.1",
      "--port",
      String(port),
      "--inspector-port",
      "0",
      "--compatibility-date",
      "2026-09-01",
      "--compatibility-flags",
      "nodejs_compat",
      "--log-level",
      "error",
    ],
    {
      cwd,
      stdio: "ignore",
      detached: true,
      env: {
        ...process.env,
        WRANGLER_SEND_METRICS: "false",
        // Wrangler's local trace store flushes to disk several times a request, on the
        // thread that answers. One slow flush holds up every request in the process.
        X_LOCAL_OBSERVABILITY: "false",
        ...env,
        NODE_OPTIONS: `${process.env.NODE_OPTIONS ?? ""} --import=${loopback}`.trim(),
      },
    },
  );
}
export async function stop(child) {
  if (!child || child.exitCode !== null || child.signalCode) return;
  const closed = once(child, "exit");
  process.kill(-child.pid, "SIGTERM");
  await closed;
}
