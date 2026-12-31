import "../../../scripts/test_loopback/network.mjs";
import { createServer } from "node:http";
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { randomBytes, createHash } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { mock, cert } from "./provider.mjs";
import { tests } from "./flows.mjs";
import { database } from "./database.mjs";

const app = Number(process.env.E2E_PORT),
  mode = process.argv[2];
if (!app || !["node", "pages"].includes(mode)) throw Error("Set E2E_PORT and select node or pages");
const { admin, connectionString, checks } = await database(process.env.AUTH_TEST_DATABASE_URL);
const mail = new Map(),
  server = createServer(mock(mail));
server.listen(0, "127.0.0.1");
await once(server, "listening");
const random = () => randomBytes(32).toString("hex"),
  breached = random();
const origin = "http://localhost:" + app,
  idp = "http://127.0.0.1:" + server.address().port,
  scim = random();
const config = {
  AUTH_SELF_HOSTED: "true",
  SSO: "true",
  SCIM: "true",
  AUTH_ORIGIN: origin,
  AUTH_DATABASE_URL: connectionString,
  AUTH_SECRET: random(),
  AUTH_SOCIAL: JSON.stringify({
    google: { clientId: "proof", clientSecret: random() },
    apple: { clientId: "proof", clientSecret: random() },
  }),
  AUTH_SSO: JSON.stringify([
    {
      providerId: "oidc",
      domain: "example.com",
      oidcConfig: {
        issuer: idp,
        clientId: "proof",
        clientSecret: random(),
        pkce: true,
        authorizationEndpoint: idp + "/authorize",
        tokenEndpoint: idp + "/token",
        jwksEndpoint: idp + "/keys",
        userInfoEndpoint: idp + "/userinfo",
        discoveryEndpoint: idp + "/.well-known/openid-configuration",
      },
    },
    {
      providerId: "saml",
      domain: "example.com",
      samlConfig: {
        mapping: { emailVerified: "verified" },
        issuer: "urn:proof",
        audience: "urn:proof",
        idpMetadata: { entityID: idp },
        entryPoint: idp + "/saml",
        cert,
      },
    },
  ]),
  AUTH_DIRECTORY: JSON.stringify([{ id: "directory", token: scim }]),
  range: createHash("sha1").update(breached).digest("hex").toUpperCase(),
  mock: idp,
};
const dir = mkdtempSync(join(tmpdir(), "sign-in-")),
  entry = JSON.stringify(resolve("test/runtime.mjs"));
mkdirSync(join(dir, "functions"));
mkdirSync(join(dir, "static"));
const setup = "const config=" + JSON.stringify(config) + ";const serve=fixture(config);";
writeFileSync(
  join(dir, "functions/[[path]].js"),
  "import {fixture} from " +
    entry +
    ";" +
    setup +
    "export function onRequest({request,waitUntil}){return serve(request,null,task=>waitUntil(new Promise(resolve=>setTimeout(resolve,0)).then(task)))}",
  { mode: 0o600 },
);
writeFileSync(
  join(dir, "node.mjs"),
  "import {fixture,start} from " + entry + ";" + setup + "start(config,serve)",
  { mode: 0o600 },
);
let child;
async function stop() {
  if (!child || child.exitCode !== null || child.signalCode) return;
  const closed = once(child, "exit");
  process.kill(-child.pid, "SIGTERM");
  await closed;
}
async function restart() {
  await stop();
  const pages = [
    "pages",
    "dev",
    "static",
    "--ip",
    "127.0.0.1",
    "--port",
    String(app),
    "--inspector-port",
    "0",
    "--compatibility-date",
    "2026-09-01",
    "--compatibility-flags",
    "nodejs_compat",
    "--log-level",
    "error",
  ];
  child = spawn(
    mode === "pages" ? resolve("node_modules/.bin/wrangler") : process.execPath,
    mode === "pages"
      ? pages
      : ["--import", resolve("../../scripts/test_loopback/network.mjs"), "node.mjs"],
    {
      cwd: dir,
      stdio: "ignore",
      detached: true,
      env: { ...process.env, PORT: String(app), WRANGLER_SEND_METRICS: "false" },
    },
  );
  for (let i = 0; i < 150; i++) {
    if (child.exitCode !== null) break;
    const r = await fetch(origin + "/auth/challenge").catch(() => null);
    if (r?.ok) {
      await r.text();
      return;
    }
    await sleep(200);
  }
  throw Error("Local runtime failed to start");
}
try {
  await restart();
  await tests({ origin, idp, scim, breached, db: admin, mail, restart, checks });
} finally {
  await stop();
  server.closeAllConnections();
  server.close();
  await admin.end();
  rmSync(dir, { recursive: true, force: true });
}
