#!/usr/bin/env node
// Proves, against a production build, that the pages which must not load CesiumJS do not.
//
//   node apps/web/scripts/check-bundle.mjs            # reads apps/web/dist
//   node apps/web/scripts/check-bundle.mjs /tmp/dist  # or any other build directory
//   WEB_SITE=app node apps/web/scripts/check-bundle.mjs  # one site's build (sites.ts)
//
// One site's build is held to its own pages: a page of the other site in it is a failure, so
// the globe cannot come back into the app unnoticed.
//
// Every entry but the globe has no use for one: `admin.html` is a table of runs,
// `upload.html` is what a phone opens over cellular to pick one file, `view.html` renders a
// scan with Spark, `worlds.html` is a separate product, `landing.html` is the landing page
// (three.js scenes, loaded on demand). e2e watches the dev server for a cesium request, which proves the
// *source* imports none -- but the dev server serves unbundled modules, so it cannot see
// what the bundler does with them. That gap is real: a shared chunking rule once put `tslib`
// inside `cesium-*.js`, and the admin page modulepreloaded the whole 4.9 MB engine for three
// helpers its dialogs use (vite.config.ts says how). Only the built files can show that.
//
// So this reads each page the way a browser would before any code runs -- its entry
// scripts, modulepreloads and stylesheets -- and follows every *static* import of every
// script it finds: that is what the page loads before its first frame, and what it measures.
// For the Cesium-free pages it then follows dynamic `import()`s too, because a chunk loaded
// on demand is still loaded: the landing page's three.js scenes arrive that way, and an
// engine import that slipped into them would reach every visitor a second later. A page
// fails if anything it reaches, up front or on demand, is a Cesium chunk: one
// named `cesium-*` (the chunk vite.config.ts makes for the engine) or one that carries the
// engine's GLSL built-ins (`czm_`), which nothing but CesiumJS contains, so a renamed or
// merged chunk is caught too. It prints what each page loads, globe included, so the same
// run is the before/after measurement of the bundle.
//
// The globe page has two more lines of its own. Its entry script (the `index-*.js` that
// index.html names) has a gzip budget, `INDEX_ENTRY_GZIP_BUDGET`, so growth is a decision
// rather than a drift. And it must not reach the Land feature before its first frame: AppShell
// loads the Land panel, its bridges and the workspace sign-in (oidc-client-ts) on demand, so a
// build with VITE_ENABLE_LAND_EXPLORATION off never sends any of it to a visitor (the chunks are
// built, and nothing requests them). One static import
// would quietly undo that, so the page fails if anything it loads carries `LAND_MARKERS`.
//
// Exit status: 0 when every Cesium-free page is Cesium-free and the globe page keeps its two
// lines, 1 when one does not, 2 when the build directory or an entry is missing -- a check
// that silently passed on an empty directory would be worse than none.

import { existsSync, readdirSync, readFileSync } from "node:fs";
import { basename, dirname, join, posix, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

/**
 * Pages that must not reach CesiumJS, and the one that is measured but allowed to. Not listed:
 * `finder.html`, the site finder the landing page opens in a frame, which is a globe page on
 * purpose (it runs the app's globe and parcel picker so that the landing page need not).
 */
export const CESIUM_FREE_PAGES = [
  "admin.html",
  "upload.html",
  "view.html",
  "scene.html",
  "camera.html",
  "scan.html",
  "worlds.html",
  "landing.html",
  "report.html",
];
export const GLOBE_PAGE = "index.html";
export const EMBED_PAGE = "globe-embed.html";
// Small bridge and shared providers; the separately budgeted engine dominates load.
export const EMBED_ENTRY_GZIP_BUDGET = 40_000;
export const EMBED_TOTAL_GZIP_BUDGET = 1_800_000;

/**
 * Gzip bytes the globe page's entry script may weigh: 179.1 kB measured (Node's gzip, as
 * `measure` counts) on 2026-10-17, once the Land feature loaded on demand, plus 10 %. Raise it
 * on purpose, with the new measurement in this comment, when the entry grows for a reason.
 */
export const INDEX_ENTRY_GZIP_BUDGET = 197_000;

/**
 * Strings only the Land feature's own code contains: the Land panel's saved-land list and its
 * workspace's tabs (class names in their markup), and the sign-in method of oidc-client-ts,
 * which nothing but the Land workspace uses. Any of them in what the globe page loads before
 * its first frame means a static import brought the feature back. (Not the panel's test id:
 * the shell's own framing helper looks the panel up by it.)
 */
export const LAND_MARKERS = ["land-library", "land-workspace-tabs", "signinRedirect"];

/** A link from the app to a page of the globe site (sites.ts), which it must not have. */
const GLOBE_SITE_LINK = /\b(?:view|upload|admin|worlds|landing|finder)\.html\b|globe\.twin-web/;

/** Engine chunks by name, and by the GLSL built-in prefix only CesiumJS's shaders use. */
const CESIUM_CHUNK_NAME = /^cesium[-.]/i;
const CESIUM_CONTENT_MARKER = "czm_";

/** The attribute `name` of one HTML tag, or undefined. */
function attribute(tag, name) {
  const match = new RegExp(`\\s${name}\\s*=\\s*("([^"]*)"|'([^']*)'|([^\\s>]+))`, "i").exec(tag);
  return match ? (match[2] ?? match[3] ?? match[4]) : undefined;
}

/**
 * The same-origin files an HTML document loads before any script runs: module scripts,
 * modulepreloads and stylesheets, as paths relative to the build root. Cross-origin URLs
 * (a font CDN, say) are not part of the bundle and are left out.
 */
export function documentResources(html) {
  const found = [];
  for (const match of html.matchAll(/<(script|link)\b[^>]*>/gi)) {
    const tag = match[0];
    let url;
    if (match[1].toLowerCase() === "script") {
      url = attribute(tag, "src");
    } else {
      const rel = (attribute(tag, "rel") ?? "").toLowerCase().split(/\s+/);
      if (rel.includes("modulepreload") || rel.includes("stylesheet")) url = attribute(tag, "href");
    }
    if (!url || /^(?:[a-z]+:)?\/\//i.test(url) || url.startsWith("data:")) continue;
    found.push(url.split(/[?#]/)[0].replace(/^\//, ""));
  }
  return found;
}

/** The module scripts an HTML document runs (its entries), relative to the build root. */
export function entryScripts(html) {
  const found = [];
  for (const match of html.matchAll(/<script\b[^>]*>/gi)) {
    const url = attribute(match[0], "src");
    if (!url || /^(?:[a-z]+:)?\/\//i.test(url) || url.startsWith("data:")) continue;
    found.push(url.split(/[?#]/)[0].replace(/^\//, ""));
  }
  return found;
}

/**
 * The relative specifiers a built ES module imports statically: `import x from "./a.js"`,
 * `import "./a.js"`, `export { x } from "./a.js"`, minified or not. `import("./a.js")` and
 * `import.meta` are not matched.
 */
export function staticImports(code) {
  const found = new Set();
  const pattern =
    /(?:^|[^\w$.])(?:import|export)(?!\s*\()(?!\.meta)\s*(?:[\w$*{}\s,]*?\bfrom\s*)?(["'])(\.{1,2}\/[^"']+)\1/g;
  for (const match of code.matchAll(pattern)) found.add(match[2]);
  return [...found];
}

/**
 * The relative specifiers a built ES module imports on demand: `import("./a.js")`, with any
 * of the three quotes (Vite writes backticks).
 */
export function dynamicImports(code) {
  const found = new Set();
  for (const match of code.matchAll(/\bimport\(\s*(["'`])(\.{1,2}\/[^"'`]+)\1\s*\)/g)) {
    found.add(match[2]);
  }
  return [...found];
}

/** Whether a built file is (or contains) the CesiumJS engine. */
export function isCesiumChunk(path, contents) {
  return CESIUM_CHUNK_NAME.test(basename(path)) || contents.includes(CESIUM_CONTENT_MARKER);
}

/**
 * Everything one page loads before its first frame, following static imports from every
 * script the document names; with `dynamic`, everything it can load at all, following
 * `import()`s as well. Paths are relative to `root`; `missing` lists what the page names that
 * the build does not contain.
 */
export function pageGraph(root, page, { dynamic = false } = {}) {
  const html = readFileSync(join(root, page), "utf8");
  const files = new Map();
  const missing = [];
  const queue = documentResources(html);
  while (queue.length > 0) {
    const path = queue.shift();
    if (files.has(path)) continue;
    const absolute = join(root, path);
    if (!existsSync(absolute)) {
      missing.push(path);
      continue;
    }
    const contents = readFileSync(absolute);
    files.set(path, contents);
    if (!/\.m?js$/.test(path)) continue;
    const code = contents.toString("utf8");
    for (const specifier of [...staticImports(code), ...(dynamic ? dynamicImports(code) : [])]) {
      queue.push(posix.normalize(posix.join(posix.dirname(path), specifier)));
    }
  }
  return { files, missing };
}

function kilobytes(bytes) {
  return `${(bytes / 1000).toLocaleString("en-US", { maximumFractionDigits: 0 })} kB`;
}

/** Raw and gzip byte counts of a page's scripts and stylesheets. */
export function measure(files) {
  const total = { js: { raw: 0, gzip: 0, count: 0 }, css: { raw: 0, gzip: 0, count: 0 } };
  for (const [path, contents] of files) {
    const kind = path.endsWith(".css") ? total.css : /\.m?js$/.test(path) ? total.js : undefined;
    if (!kind) continue;
    kind.raw += contents.length;
    kind.gzip += gzipSync(contents).length;
    kind.count += 1;
  }
  return total;
}

/**
 * The globe page's own lines: its entry script within `INDEX_ENTRY_GZIP_BUDGET`, and no Land
 * code in anything it loads before its first frame. Returns whether either was crossed.
 */
function checkGlobePage(root, page, files, log) {
  let failed = false;
  for (const entry of entryScripts(readFileSync(join(root, page), "utf8"))) {
    const contents = files.get(entry);
    if (!contents) continue;
    const gzip = gzipSync(contents).length;
    const verdict = gzip > INDEX_ENTRY_GZIP_BUDGET ? "over" : "within";
    const line = `  ${page} entry ${entry}: ${kilobytes(gzip)} gz, ${verdict} its ${kilobytes(INDEX_ENTRY_GZIP_BUDGET)} budget`;
    if (verdict === "over") {
      log.error(`${line} (INDEX_ENTRY_GZIP_BUDGET in this script says how to raise it)`);
      failed = true;
    } else log.info(line);
  }
  for (const [path, contents] of files) {
    if (!/\.m?js$/.test(path)) continue;
    const text = contents.toString("utf8");
    const marker = LAND_MARKERS.find((m) => text.includes(m));
    if (!marker) continue;
    log.error(`  ${page} loads the Land feature before its first frame: ${path} ("${marker}")`);
    failed = true;
  }
  return failed;
}

/** Runs the check over one build directory. Returns the exit status; prints a report. */
export function checkBundle(root, log = console, site = null) {
  if (!existsSync(root)) {
    log.error(`check-bundle: no build at ${root} (run \`pnpm --filter @twin/web build\`)`);
    return 2;
  }
  let status = 0;
  const every = [GLOBE_PAGE, EMBED_PAGE, ...CESIUM_FREE_PAGES];
  const kept = site ? site.pages.map((name) => `${name}.html`) : every;
  if (
    kept.includes("admin.html") &&
    (process.env.STAFF_LOGIN === "true" || process.env.VITE_STAFF_LOGIN === "true")
  ) {
    // Also check emitted chunks outside the page's import graph.
    const assets = join(root, "assets");
    let staff = false;
    for (const file of readdirSync(assets)) {
      if (!file.endsWith(".js")) continue;
      const source = readFileSync(join(assets, file), "utf8");
      if (source.includes("Staff sign-in")) staff = true;
      if (
        /Write token|Use token|Paste the token|API_WRITE_TOKEN|SESSION MANAGER ACCESS TOKEN/i.test(
          source,
        )
      ) {
        log.error(`  Legacy token prompt in ${file}`);
        status = 1;
      }
    }
    if (!staff) {
      log.error("  Staff sign-in missing");
      status = 1;
    }
  }
  // The app's root is its list of places, not a globe.
  const placesAtRoot = site?.name === "app";
  if (placesAtRoot) kept.push(GLOBE_PAGE);
  for (const page of every.filter((name) => !kept.includes(name))) {
    if (!existsSync(join(root, page))) continue;
    log.error(`  ${page} belongs to the other site and is in the ${site.name} build`);
    status = 1;
  }
  for (const page of every.filter((name) => kept.includes(name))) {
    if (!existsSync(join(root, page))) {
      log.error(`check-bundle: ${page} is missing from ${root}`);
      status = 2;
      continue;
    }
    const { files, missing } = pageGraph(root, page);
    const { js, css } = measure(files);
    log.info(
      `${page.padEnd(12)} JS ${String(js.count).padStart(2)} files ${kilobytes(js.raw).padStart(9)} raw ` +
        `${kilobytes(js.gzip).padStart(9)} gz · CSS ${kilobytes(css.raw)} raw ${kilobytes(css.gzip)} gz`,
    );
    for (const path of missing) {
      log.error(`  ${page} names ${path}, which is not in the build`);
      status = 2;
    }
    if (page === EMBED_PAGE) {
      const entries = entryScripts(readFileSync(join(root, page), "utf8"));
      if (!entries.length || entries.some((entry) => !files.has(entry))) status = 2;
      if (
        js.gzip > EMBED_TOTAL_GZIP_BUDGET ||
        entries.some(
          (entry) =>
            files.has(entry) && gzipSync(files.get(entry)).length > EMBED_ENTRY_GZIP_BUDGET,
        )
      ) {
        log.error(`  ${page} exceeds embed entry/total gzip budget`);
        if (status === 0) status = 1;
      }
      continue;
    }
    if (page === GLOBE_PAGE && !placesAtRoot) {
      if (checkGlobePage(root, page, files, log) && status === 0) status = 1;
      continue;
    }
    const scripts = [...files].filter(([path]) => /\.m?js$/.test(path));
    if (scripts.length === 0) {
      log.error(`  ${page} loads no script at all; is this the right build directory?`);
      status = 2;
    }
    for (const [path, contents] of scripts) {
      if (!isCesiumChunk(path, contents.toString("utf8"))) continue;
      log.error(`  ${page} loads CesiumJS: ${path} (${kilobytes(contents.length)})`);
      if (status === 0) status = 1;
    }
    // On demand: what the page's dynamic imports reach, beyond what it loads up front.
    for (const [path, contents] of pageGraph(root, page, { dynamic: true }).files) {
      const link = placesAtRoot && /\.m?js$/.test(path) && GLOBE_SITE_LINK.exec(contents);
      if (link) {
        log.error(`  ${page} links to the globe site: ${path} ("${link[0]}")`);
        if (status === 0) status = 1;
      }
      if (files.has(path) || !/\.m?js$/.test(path)) continue;
      if (!isCesiumChunk(path, contents.toString("utf8"))) continue;
      log.error(`  ${page} loads CesiumJS on demand: ${path} (${kilobytes(contents.length)})`);
      if (status === 0) status = 1;
    }
  }
  if (status === 0) {
    const free = CESIUM_FREE_PAGES.filter((page) => kept.includes(page));
    log.info(`check-bundle: ${free.join(", ")} load no CesiumJS, even on demand`);
    log.info(
      placesAtRoot
        ? `check-bundle: ${GLOBE_PAGE} is the list of places, and nothing links to the globe site`
        : `check-bundle: ${GLOBE_PAGE} keeps its entry budget and loads no Land code up front`,
    );
  }
  return status;
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const here = dirname(fileURLToPath(import.meta.url));
  const root = resolve(process.argv[2] ?? join(here, "..", "dist"));
  const { SITE_PAGES, siteFrom } = process.env.WEB_SITE ? await import("../src/sites.ts") : {};
  const name = siteFrom?.(process.env.WEB_SITE);
  process.exitCode = checkBundle(root, console, name && { name, pages: SITE_PAGES[name] });
}
