import { execFileSync } from "node:child_process";
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  readFileSync,
  readdirSync,
  mkdtempSync,
  mkdirSync,
  writeFileSync,
  existsSync,
} from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { createRequire } from "node:module";
import { prepare, policy } from "./pages.mjs";

const load = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const origin = "http://127.0.0.1:" + process.env.E2E_PORT;
const api = "https://api.example.com";

test("off leaves a build alone, enforcement is explicit", () => {
  const dir = mkdtempSync(join(tmpdir(), "pages-"));
  writeFileSync(join(dir, "index.html"), "<head></head>");
  writeFileSync(join(dir, "_headers"), "/*\n");
  prepare(dir, "web", {});
  assert.equal(readFileSync(join(dir, "_headers"), "utf8"), "/*\n");
  assert.equal(readFileSync(join(dir, "index.html"), "utf8"), "<head></head>");
  assert(!existsSync(join(dir, "availability.js")));
  assert.throws(() => policy("web", { CSP_MODE: "yes" }));
  for (const value of [
    "https://example.com; script-src *",
    "*",
    "http://example.com",
    "https://example.com/path",
    "https://example.com\n",
  ]) {
    assert.throws(() => policy("web", { CSP_MODE: "report", CSP_ORIGINS: value }));
  }
  assert.throws(() => policy("web", { CSP_MODE: "report", OPS_API: "wss://example.com" }));
  assert.throws(() => policy("web", { CSP_MODE: "report", CSP_ORIGINS: "https://*.example.com" }));
  assert.throws(() => prepare(dir, "unknown", {}));
  assert.throws(() => prepare(dir, "web", { OUTAGE_PAGE: "true" }));
  writeFileSync(join(dir, "index.html"), "<title>Test</title>");
  prepare(dir, "web", { OUTAGE_PAGE: "true" });
  assert.throws(() => prepare(dir, "web", { OUTAGE_PAGE: "true" }));
  writeFileSync(join(dir, "_headers"), "/docs/*\n");
  assert.throws(() => prepare(dir, "web", { CSP_MODE: "report" }));
  writeFileSync(join(dir, "_headers"), "/*\n");
  assert.throws(() =>
    prepare(dir, "web", { CSP_MODE: "report", CSP_ORIGINS: Array(100).fill(api).join(",") }),
  );
  prepare(dir, "web", { CSP_MODE: "report" });
  assert.throws(() => prepare(dir, "web", { CSP_MODE: "report" }));
  for (const mode of ["report", "enforce"]) {
    const line = policy("web", {
      CSP_MODE: mode,
      CSP_ORIGINS: "https://cdn.example.com",
      OPS_API: api,
    });
    assert(
      line.startsWith(
        mode === "report" ? "Content-Security-Policy-Report-Only: " : "Content-Security-Policy: ",
      ),
    );
    for (const rule of [
      "default-src 'none'",
      "object-src 'none'",
      "base-uri 'none'",
      "form-action 'self'",
      "worker-src 'self' blob:",
      "https://cdn.example.com",
      "report-uri " + api + "/api/v1/csp-report",
    ])
      assert(line.includes(rule), rule);
    assert(!line.includes("'unsafe-eval'"));
    assert(!line.match(/script-src[^;]*unsafe-inline/));
    assert(!line.includes("stripe.com"));
  }
});

test("every built document boots under both policies", async () => {
  assert(process.env.E2E_PORT);
  const { chromium } = load("@playwright/test");
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE,
    args: ["--enable-unsafe-swiftshader", "--use-angle=swiftshader", "--ignore-gpu-blocklist"],
  });
  try {
    const docs = JSON.parse(
      execFileSync(
        "uv",
        [
          "run",
          "python",
          "-c",
          `
import json
from fastapi.testclient import TestClient
from app.main import create_app
from app.config import Settings
results=[]
for mode in ("report","enforce"):
    with TestClient(create_app(Settings(_env_file=None,docs_csp=mode,api_warm_start=False))) as http:
        for path in ("/api/v1/docs","/docs/oauth2-redirect"):
            r=http.get(path)
            results.append([path,r.text,{k:v for k,v in r.headers.items() if k.startswith("content-security-policy")}])
print(json.dumps(results))
`,
        ],
        { cwd: "apps/api", encoding: "utf8" },
      ),
    );
    for (const [path, body, headers] of docs) {
      assert.equal(Object.keys(headers).length, 1);
      const page = await browser.newPage();
      const errors = [];
      await page.exposeFunction("recordViolation", (rule) => errors.push(rule));
      await page.addInitScript(() =>
        document.addEventListener("securitypolicyviolation", (e) =>
          window.recordViolation(e.effectiveDirective),
        ),
      );
      await page.route("**/*", (route) =>
        route.request().url() === origin + path
          ? route.fulfill({ body, headers, contentType: "text/html" })
          : route.abort(),
      );
      await page.goto(origin + path);
      await page.evaluate(() => document.fonts.ready);
      assert.deepEqual(errors, []);
      await page.close();
    }
    for (const site of ["web", "home"]) {
      const root = join("apps", site, "dist");
      const files = readdirSync(root, { recursive: true })
        .filter((name) => name.endsWith(".html"))
        .sort();
      assert(files.length >= (site === "web" ? 15 : 2), "Build both complete bundles first");
      for (const mode of ["report", "enforce"]) {
        const dir = mkdtempSync(join(tmpdir(), "ops-pages-"));
        for (const file of files) {
          mkdirSync(join(dir, file, ".."), { recursive: true });
          writeFileSync(join(dir, file), readFileSync(join(root, file)));
        }
        writeFileSync(
          join(dir, "_headers"),
          readFileSync(site === "web" ? "infra/pages/_headers" : "infra/home/_headers"),
        );
        prepare(dir, site, { CSP_MODE: mode, OUTAGE_PAGE: "true" });
        const header = readFileSync(join(dir, "_headers"), "utf8").match(
          /^\/\*\n {2}(Content-Security-Policy[^:]*): (.*)$/m,
        );
        assert(header);
        for (const file of files) {
          const page = await browser.newPage({
            serviceWorkers: "block",
            viewport: { width: 360, height: 760 },
          });
          try {
            const errors = [];
            await page.exposeFunction("recordViolation", (rule) => errors.push(rule));
            await page.addInitScript(() =>
              document.addEventListener("securitypolicyviolation", (e) =>
                window.recordViolation(e.effectiveDirective + " " + e.blockedURI.split("?")[0]),
              ),
            );
            await page.route("**/*", async (route) => {
              const u = new URL(route.request().url());
              if (u.origin !== origin) return route.abort();
              if (u.pathname === "/api/v1/test-outage")
                return route.fulfill({ status: 503, json: { code: "database_unavailable" } });
              if (u.pathname.startsWith("/api/")) return route.fulfill({ status: 404, json: {} });
              const current = join(dir, u.pathname);
              const path =
                existsSync(current) && !u.pathname.endsWith("/") ? current : join(root, u.pathname);
              if (!existsSync(path) || u.pathname.endsWith("/"))
                return route.fulfill({ status: 404, body: "" });
              return route.fulfill({ path, headers: { [header[1]]: header[2] } });
            });
            const response = await page.goto(origin + "/" + file);
            assert.equal(response.status(), 200);
            await page.evaluate(() =>
              document.fonts.ready.then(
                () =>
                  new Promise((resolve) =>
                    requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
                  ),
              ),
            );
            assert.deepEqual(errors, [], site + "/" + file + " " + mode + " " + errors.join(","));
            if (file === "terms/index.html") {
              // Confirm the listener actually sees a violation, and the two modes differ.
              const executed = await page.evaluate(async () => {
                const violation = new Promise((resolve) =>
                  document.addEventListener("securitypolicyviolation", () => resolve(), {
                    once: true,
                  }),
                );
                const el = document.createElement("script");
                el.textContent = "window.canary=true";
                document.head.append(el);
                await violation;
                return !!window.canary;
              });
              assert.equal(executed, mode === "report");
              assert.deepEqual(errors, ["script-src-elem inline"]);
            }
            if (file === "scene.html") {
              assert.equal(
                await page.evaluate(async () => (await fetch("/api/v1/test-outage")).status),
                503,
              );
              const dialog = page.getByRole("dialog", { name: "Temporarily unavailable" });
              await dialog.waitFor({ timeout: 5000 });
              await page.keyboard.press("Enter");
              assert.equal(await dialog.count(), 0);
              assert.deepEqual(errors, []);
            }
          } finally {
            await page.close();
          }
        }
        console.info(site, mode, files.length);
      }
    }
  } finally {
    await browser.close();
  }
});

test("outage handling only claims our retryable database response", async () => {
  const { runInNewContext } = await import("node:vm");
  const document = {
    currentScript: { dataset: { api } },
    body: {
      append: (node) => {
        document.dialog = node;
      },
    },
    getElementById: () => document.dialog,
    createElement: () => ({
      setAttribute(name, value) {
        this[name] = value;
      },
      append(...children) {
        this.children = children;
      },
      style: {},
      showModal() {
        this.open = true;
      },
    }),
  };
  let response;
  const window = { fetch: async () => response };
  runInNewContext(readFileSync(new URL("availability.js", import.meta.url), "utf8"), {
    document,
    window,
  });
  const correct = {
    status: 503,
    url: api + "/api/v1/scenes",
    headers: new Headers({ "content-type": "application/json" }),
    clone: () => Response.json({ code: "database_unavailable" }),
  };
  for (const change of [
    { status: 500 },
    { url: "https://other.example.com/api/v1/scenes" },
    { clone: () => Response.json({ code: "busy" }) },
    { headers: new Headers() },
  ]) {
    response = { ...correct, ...change };
    assert.equal(await window.fetch("sample"), response);
    assert(!document.dialog);
  }
  response = correct;
  assert.equal(await window.fetch("sample"), correct);
  assert.equal(document.dialog.id, "availability");
  const shown = document.dialog;
  assert(shown.open);
  assert.equal(shown["aria-labelledby"], shown.children[0].id);
  assert.equal(shown.children[0].textContent, "Temporarily unavailable");
  await window.fetch("sample");
  assert.equal(document.dialog, shown);
});
