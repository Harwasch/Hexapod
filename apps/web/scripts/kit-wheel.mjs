import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import kit from "../src/scene/agent/kit.json" with { type: "json" };

if (process.env.WEB_SITE !== "globe" && process.env.GLOBE_EMBED !== "1") {
  const source = fileURLToPath(new URL("../../../tools/agent-kit", import.meta.url));
  const target = fileURLToPath(new URL("../dist/kit", import.meta.url));
  const scratch = mkdtempSync(join(tmpdir(), "kit-wheel-"));
  try {
    execFileSync("uv", ["build", "--wheel", "--out-dir", scratch, source], { stdio: "inherit" });
    mkdirSync(target, { recursive: true });
    // A version change must update the install command in the same build.
    copyFileSync(join(scratch, kit.wheel), join(target, kit.wheel));
    console.info(`Copied /kit/${kit.wheel}`);
  } finally {
    rmSync(scratch, { recursive: true, force: true });
  }
}
