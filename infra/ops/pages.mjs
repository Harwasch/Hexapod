/** Apply to a fresh, fully assembled Pages bundle before publishing it. */
import { readFileSync, readdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

function checked(value) {
  const url = new URL(value);
  if (
    url.origin !== value ||
    !["https:", "wss:"].includes(url.protocol) ||
    !/^[a-z0-9.-]+$/.test(url.hostname)
  )
    throw new Error("Expected an exact secure origin");
  return value;
}

function apiOrigin(env) {
  if (!env.OPS_API) return "";
  if (!env.OPS_API.startsWith("https:")) throw new Error("Expected HTTPS API");
  return checked(env.OPS_API);
}

export function policy(site, env, entry = "") {
  const mode = env.CSP_MODE ?? "off";
  if (mode === "off") return "";
  if (!["report", "enforce"].includes(mode)) throw new Error("Expected report, enforce or off");
  const api = apiOrigin(env);
  const origins = env.CSP_ORIGINS?.split(",").map(checked) ?? [];
  const assets = [api, ...origins.filter((s) => s.startsWith("https:"))].filter(Boolean).join(" ");
  const home = site === "home";
  // The only inline program is the phone handoff in public/signed-in.html.
  const hints = home
    ? [...entry.matchAll(/<link rel="preconnect" href="([^"]+)"/g)].map(([, url]) => checked(url))
    : [];
  const script = home
    ? "https://js.stripe.com"
    : "'wasm-unsafe-eval' 'sha256-LGN+F/oMCv+aWEpcKqOc64FungC+itwci1JwQgLnNq8='";
  const maps = home
    ? ""
    : "https://tile.openstreetmap.org https://tile.googleapis.com https://*.cesium.com";
  const extra = home
    ? "https://api.stripe.com"
    : "https://nominatim.openstreetmap.org https://overpass-api.de";
  const directives = [
    "default-src 'none'",
    "base-uri 'none'",
    "object-src 'none'",
    "form-action 'self'",
    "script-src 'self' " + script,
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self' data:",
    "worker-src 'self' blob:",
    "manifest-src 'self'",
    home
      ? "frame-src 'self' https://js.stripe.com https://hooks.stripe.com"
      : "frame-src 'self' blob:",
    "connect-src 'self' blob: data: " +
      [maps, extra, api, ...hints, ...origins].filter(Boolean).join(" "),
    ("img-src 'self' data: blob: " + maps + " " + assets).trim(),
    ("media-src 'self' blob: " + assets).trim(),
    "report-uri " + api + "/api/v1/csp-report",
  ];
  return (
    (mode === "report" ? "Content-Security-Policy-Report-Only: " : "Content-Security-Policy: ") +
    directives.join("; ")
  );
}

export function prepare(dir, site, env) {
  if (!["home", "web"].includes(site)) throw new Error("Expected home or web");
  const line = policy(
    site,
    env,
    site === "home" && env.CSP_MODE && env.CSP_MODE !== "off"
      ? readFileSync(join(dir, "index.html"), "utf8")
      : "",
  );
  if (line) {
    const path = join(dir, "_headers");
    const original = readFileSync(path, "utf8");
    if (!/^\/\*\n/m.test(original) || original.includes("default-src") || line.length > 1950)
      throw new Error("Review headers on a fresh bundle");
    writeFileSync(path, original.replace(/^\/\*\n/m, "/*\n  " + line + "\n"));
  }
  if (env.OUTAGE_PAGE !== "true") return;
  const script = '<script src="/availability.js" data-api="' + apiOrigin(env) + '"></script>';
  for (const file of readdirSync(dir, { recursive: true }).filter((name) =>
    name.endsWith(".html"),
  )) {
    const path = join(dir, file);
    const html = readFileSync(path, "utf8");
    if (!html.includes("<title>") || html.includes("/availability.js"))
      throw new Error("Review entry document " + file);
    writeFileSync(path, html.replace("<title>", script + "<title>"));
  }
  writeFileSync(
    join(dir, "availability.js"),
    readFileSync(new URL("availability.js", import.meta.url)),
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const site = process.argv[2];
  prepare(join("apps", site, "dist"), site, process.env);
}
