/** Assemble a disposable Pages build root. Never edit the normal Pages project. */
import { cpSync, mkdirSync, readFileSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export function stage(out, enabled) {
  if (enabled !== "true") return false;
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const base = readFileSync(join(root, "wrangler.toml"), "utf8");
  if (!/^\[vars\]$/m.test(base) || base.includes("compatibility_flags"))
    throw Error("Review Pages configuration");
  mkdirSync(out, { mode: 0o700 });
  const to = (...parts) => join(out, ...parts);
  cpSync(join(root, "functions"), to("functions"), { recursive: true });
  mkdirSync(to("functions", "auth"));
  writeFileSync(
    to("functions", "auth", "[[path]].js"),
    'export { onRequest } from "../../apps/auth/pages.mjs";\n',
  );
  mkdirSync(to("apps", "web"), { recursive: true });
  symlinkSync(join(root, "apps", "web", "dist"), to("apps", "web", "dist"), "dir");
  symlinkSync(join(root, "apps", "auth"), to("apps", "auth"), "dir");
  writeFileSync(
    to("wrangler.toml"),
    base.replace(
      /^\[vars\]$/m,
      'compatibility_flags = ["nodejs_compat"]\n\n[vars]\nAUTH_SELF_HOSTED = "true"',
    ),
  );
  return true;
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (!stage(process.argv[2], process.env.AUTH_SELF_HOSTED))
    console.info("Using the regular Pages project");
}
