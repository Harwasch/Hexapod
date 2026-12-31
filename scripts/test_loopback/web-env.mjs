// Test subprocesses only. Never inherit a deployment's approval or publish a build.
import { spawnSync } from "node:child_process";
import { pathToFileURL } from "node:url";
import { candidate, draft } from "../../apps/web/scripts/legal.mjs";

export function webTestEnvironment(options) {
  const env = { ...options };
  delete env.LEGAL_APPROVAL;
  delete env.LEGAL_REVIEW;
  delete env.LEGAL_VERSION;
  if (env.LEGAL_LIVE === "true") {
    if (env.TERMS_VERSION !== "test" || env.PRIVACY_VERSION !== "test")
      throw Error("Use the test document version");
    env.LEGAL_VERSION = "test";
    env.LEGAL_APPROVAL = JSON.stringify({
      ...Object.fromEntries(Object.keys(draft.fields).map((name) => [name, "Local test"])),
      "SECURITY EMAIL": "contact@example.com",
      "SECURITY EXPIRY": "2099-08-01",
      "EFFECTIVE DATE": "2026-01-01",
    });
    env.LEGAL_REVIEW = candidate(env).review;
  }
  return env;
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const suite = process.argv[2];
  if (!["unit", "browser"].includes(suite)) throw Error("Select a local web test suite");
  const args =
    suite === "browser"
      ? ["--filter", "@twin/web", "exec", "playwright", "test", "--workers=4"]
      : ["--filter", "@twin/web", "exec", "vitest", "run", "src/account", "--maxWorkers=4"];
  const result = spawnSync("pnpm", [...args, ...process.argv.slice(3)], {
    stdio: "inherit",
    env: webTestEnvironment(process.env),
  });
  process.exitCode = result.status ?? 1;
}
