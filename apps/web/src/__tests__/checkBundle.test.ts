/**
 * `scripts/check-bundle.mjs`, the CI check that the admin, phone and scan-viewer pages of a
 * production build load no CesiumJS, and that the globe page keeps its entry script within
 * budget and loads no Land code before its first frame. It is run as CI runs it -- `node <script> <dist>` --
 * against small hand-made builds, because the exit status is the whole contract: a check
 * that passed on the bug it exists for (the admin page modulepreloading the engine through a
 * shared `tslib`) or on an empty directory would be worse than none.
 */
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import {
  closeSync,
  openSync,
  readFileSync,
  mkdirSync,
  mkdtempSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";

import { afterEach, describe, expect, it } from "vitest";

const SCRIPT = resolve(__dirname, "../../scripts/check-bundle.mjs");
/** The script's own budget, read the way CI's build would meet it. */
const { INDEX_ENTRY_GZIP_BUDGET } = (await import(SCRIPT)) as { INDEX_ENTRY_GZIP_BUDGET: number };

function page(entry: string, preloads: string[] = []): string {
  const links = preloads
    .map((href) => `<link rel="modulepreload" crossorigin href="/assets/${href}">`)
    .join("\n");
  return `<!doctype html><html><head>
<link rel="stylesheet" href="https://fonts.example.com/css">
<script type="module" crossorigin src="/assets/${entry}"></script>
${links}
</head><body></body></html>`;
}

/** A build in a temporary directory: `{ "admin.html": "...", "assets/a.js": "..." }`. */
function build(files: Record<string, string>): string {
  const root = mkdtempSync(join(tmpdir(), "check-bundle-"));
  roots.push(root);
  for (const [path, contents] of Object.entries(files)) {
    mkdirSync(dirname(join(root, path)), { recursive: true });
    writeFileSync(join(root, path), contents);
  }
  return root;
}

/** Every page clean: the globe imports the engine, the others do not. */
function cleanBuild(): Record<string, string> {
  return {
    "globe-embed.html": page("embed-1.js", ["cesium-1.js"]),
    "assets/embed-1.js": `export {};`,
    "index.html": page("index-1.js", ["cesium-1.js", "helpers-1.js"]),
    "admin.html": page("admin-1.js", ["helpers-1.js", "client-1.js"]),
    "upload.html": page("upload-1.js"),
    "view.html": page("view-1.js"),
    "scene.html": page("room-1.js"),
    "assets/room-1.js": `export {};`,
    "camera.html": page("camera-1.js"),
    "scan.html": page("camera-1.js"),
    "assets/camera-1.js": `export {};`,
    "worlds.html": page("worlds-1.js"),
    "landing.html": page("landing-1.js"),
    "report.html": page("report-1.js"),
    "assets/index-1.js": `import{a as e}from"./cesium-1.js";import"./helpers-1.js";e();`,
    "assets/cesium-1.js": `const s="uniform float czm_frameNumber;";export{s as a};`,
    "assets/helpers-1.js": `var o=Object.assign;export{o as a};`,
    "assets/admin-1.js": `import{a as t}from"./helpers-1.js";import{r}from"./client-1.js";t(r);`,
    "assets/client-1.js": `import{a}from"./helpers-1.js";export const r=a;`,
    "assets/upload-1.js": `export {};`,
    "assets/worlds-1.js": `export {};`,
    "assets/landing-1.js": `export {};`,
    "assets/report-1.js": `export {};`,
    "assets/view-1.js": `const later=()=>import("./viewer-1.js");export{later};`,
    "assets/viewer-1.js": `export const spark=1;`,
    // The Land panel, on demand: AppShell's lazy import, never a static one.
    "assets/LandPanel-1.js": `export const p={className:\`land-library\`};`,
  };
}

function run(root: string, site = ""): { status: number | null; output: string } {
  // File-backed capture also works in restricted Linux sandboxes that refuse Node pipes.
  const directory = mkdtempSync(join(tmpdir(), "bundle-output-"));
  roots.push(directory);
  const output = join(directory, "output.log");
  const fd = openSync(output, "w");
  try {
    const result = spawnSync(process.execPath, [SCRIPT, root], {
      stdio: ["ignore", fd, fd],
      env: { ...process.env, WEB_SITE: site },
    });
    if (result.error) throw result.error;
    return { status: result.status, output: readFileSync(output, "utf8") };
  } finally {
    closeSync(fd);
  }
}

const roots: string[] = [];
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true });
});

/** The app's own build: places at the root, and none of the globe site's pages. */
function appBuild(): Record<string, string> {
  const globe = ["admin", "upload", "view", "worlds", "landing"].map((name) => `${name}.html`);
  const files = Object.fromEntries(
    Object.entries(cleanBuild()).filter(([path]) => !globe.includes(path)),
  );
  files["index.html"] = files["scene.html"]!;
  return files;
}

describe("check-bundle.mjs", () => {
  it("passes the app's own site", () => {
    const { status, output } = run(build(appBuild()), "app");
    expect(output).toContain("index.html is the list of places");
    expect(status).toBe(0);
  });

  it("fails the app's site when a globe page is in it", () => {
    const { status, output } = run(build({ ...appBuild(), "view.html": page("view-1.js") }), "app");
    expect(output).toContain("view.html belongs to the other site");
    expect(status).toBe(1);
  });

  it("fails the app's site when a place links to the globe site", () => {
    const files = { ...appBuild(), "assets/room-1.js": `export const l={href:\`/view.html\`};` };
    const { status, output } = run(build(files), "app");
    expect(output).toContain('links to the globe site: assets/room-1.js ("view.html")');
    expect(status).toBe(1);
  });

  it("passes a build whose only Cesium page is the globe, and measures every page", () => {
    const { status, output } = run(build(cleanBuild()));
    expect(output).toContain("load no CesiumJS");
    expect(output).toMatch(/index\.html\s+JS\s+3 files/);
    expect(output).toMatch(/admin\.html\s+JS\s+3 files/);
    expect(output).toMatch(/scene\.html\s+JS\s+1 files/);
    expect(status).toBe(0);
  });

  it("keeps the live scene independent of the globe", () => {
    const files = cleanBuild();
    files["assets/room-1.js"] = `import "./cesium-1.js";`;
    const { status, output } = run(build(files));
    expect(output).toContain("scene.html loads CesiumJS: assets/cesium-1.js");
    expect(status).toBe(1);
  });

  it("fails when a static import two hops from the page reaches the engine chunk", () => {
    // The bug it exists for: the admin page's shared chunk importing helpers from cesium-*.
    const files = cleanBuild();
    files["assets/client-1.js"] = `import{o}from"./cesium-1.js";export const r=o;`;
    const { status, output } = run(build(files));
    expect(output).toContain("admin.html loads CesiumJS: assets/cesium-1.js");
    expect(status).toBe(1);
  });

  it("catches the engine by its shader built-ins when the chunk has another name", () => {
    const files = cleanBuild();
    files["assets/upload-1.js"] = `import"./vendor-1.js";`;
    files["assets/vendor-1.js"] = `const s="czm_viewport";export{s};`;
    const { status, output } = run(build(files));
    expect(output).toContain("upload.html loads CesiumJS: assets/vendor-1.js");
    expect(status).toBe(1);
  });

  it("follows a dynamic import, but measures only what loads before the first frame", () => {
    // view-1.js in the clean build lazily imports viewer-1.js: not counted in its first load.
    const { status, output } = run(build(cleanBuild()));
    expect(output).toMatch(/view\.html\s+JS\s+1 files/);
    expect(status).toBe(0);
  });

  it("fails a Cesium-free page whose on-demand chunk reaches the engine", () => {
    // The landing page's scenes load by `import()`: an engine import there still ships.
    const files = cleanBuild();
    files["assets/landing-1.js"] = "const scene=()=>import(`./scene-1.js`);export{scene};";
    files["assets/scene-1.js"] = `import{a}from"./cesium-1.js";export const s=a;`;
    const { status, output } = run(build(files));
    expect(output).toContain("landing.html loads CesiumJS on demand: assets/cesium-1.js");
    expect(status).toBe(1);
  });

  it("holds the globe page's entry script to its gzip budget", () => {
    const clean = run(build(cleanBuild()));
    expect(clean.output).toMatch(/index\.html entry assets\/index-1\.js: .* gz, within its/);
    const files = cleanBuild();
    // Random bytes do not compress: a little over the budget once gzipped.
    const bulk = randomBytes(Math.ceil(INDEX_ENTRY_GZIP_BUDGET * 1.1)).toString("base64");
    files["assets/index-1.js"] = `import"./cesium-1.js";const b="${bulk}";export{b};`;
    const { status, output } = run(build(files));
    expect(output).toMatch(/index\.html entry assets\/index-1\.js: .* gz, over its/);
    expect(status).toBe(1);
  });

  it("fails when the globe page reaches the Land feature before its first frame", () => {
    // A lazy Land panel passes; the same chunk imported statically, two hops away, does not.
    const lazyLand = cleanBuild();
    lazyLand["assets/index-1.js"] =
      `import"./cesium-1.js";const l=()=>import("./LandPanel-1.js");export{l};`;
    expect(run(build(lazyLand)).status).toBe(0);
    const files = cleanBuild();
    files["assets/helpers-1.js"] = `import"./LandPanel-1.js";var o=Object.assign;export{o as a};`;
    const { status, output } = run(build(files));
    expect(output).toContain(
      'index.html loads the Land feature before its first frame: assets/LandPanel-1.js ("land-library")',
    );
    expect(status).toBe(1);
    // The workspace sign-in (oidc-client-ts) is Land's too.
    const signIn = cleanBuild();
    signIn["assets/index-1.js"] = `import"./cesium-1.js";const u={signinRedirect(){}};export{u};`;
    expect(run(build(signIn)).output).toContain('("signinRedirect")');
  });

  it("refuses a missing build or a page that names a file the build lacks", () => {
    expect(run(join(tmpdir(), "check-bundle-does-not-exist")).status).toBe(2);
    const files = cleanBuild();
    files["admin.html"] = page("admin-missing.js");
    const { status, output } = run(build(files));
    expect(output).toContain("admin.html names assets/admin-missing.js");
    expect(status).toBe(2);
  });
});

it("requires the embed and enforces its own entry budget", () => {
  const files = cleanBuild();
  delete files["globe-embed.html"];
  expect(run(build(files)).status).toBe(2);
  const large = cleanBuild();
  large["assets/embed-1.js"] = `const data="${randomBytes(100_000).toString("hex")}";`;
  const result = run(build(large));
  expect(result.status).toBe(1);
  expect(result.output).toContain("exceeds embed entry/total gzip budget");
});
