#!/usr/bin/env node
/** Self-contained, offline HTML using exactly the production page renderer and styles.
 * node apps/web/scripts/preview-offers.mjs /absolute/output/directory
 */
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const output = resolve(process.argv[2] ?? "apps/web/dist-offers-preview");
const built = await build({
  root,
  configFile: false,
  logLevel: "error",
  build: {
    ssr: resolve(root, "src/offers/page.ts"),
    write: false,
    minify: false,
  },
});
const chunk = built.output.find((item) => item.type === "chunk" && item.isEntry);
if (!chunk) throw new Error("Offer renderer did not build");
const { offerDocument } = await import(
  `data:text/javascript;base64,${Buffer.from(chunk.code).toString("base64")}`
);
// The display face rides inline as a data URI so the preview needs no server.
const font = (
  await readFile(resolve(root, "public/fonts/bricolage-grotesque-latin.woff2"))
).toString("base64");
const css = (await readFile(resolve(root, "src/offers/offers.css"), "utf8")).replace(
  'url("/fonts/bricolage-grotesque-latin.woff2")',
  `url(data:font/woff2;base64,${font})`,
);
await mkdir(output, { recursive: true });
for (const [source, filename] of [
  ["offers/index.html", "index.html"],
  ["offers/restoration/index.html", "restoration.html"],
  ["offers/zone-0/index.html", "zone-0.html"],
]) {
  let html = offerDocument(await readFile(resolve(root, source), "utf8"));
  html = html
    .replace(/<script type="module"[^>]*><\/script>/, "")
    .replace(/<link rel="preload"[^>]*>/, "")
    .replace(/<link rel="icon"[^>]*>/, "")
    .replace("</head>", `<style>${css}</style></head>`)
    .replaceAll('href="/offers/restoration"', 'href="restoration.html"')
    .replaceAll('href="/offers/zone-0"', 'href="zone-0.html"')
    .replaceAll('href="/offers"', 'href="index.html"')
    .replaceAll('href="/landing.html"', 'href="index.html"')
    .replace(
      '<div class="form-grid">',
      '<p class="fine" role="note">Preview only: this form sends nothing.</p><div class="form-grid">',
    );
  // Scene pause/replay and drag-to-scrub, as on the site. No fetch, imports or external assets.
  html = html.replace(
    "</body>",
    `<script>
      document.querySelectorAll('[data-scene]').forEach(function(figure) {
        var stage = figure.querySelector('.scene-stage'), toggle = figure.querySelector('.scene-toggle');
        var total = Number(figure.dataset.seconds) * 1000;
        var all = function() { return figure.getAnimations({ subtree: true }).filter(function(a) { return a instanceof CSSAnimation; }); };
        var state = function(s) { figure.dataset.state = s; toggle.dataset.state = s === 'scrub' ? 'ended' : s; };
        var seek = function(ms) { all().forEach(function(a) { a.pause(); a.currentTime = ms; }); };
        figure.dataset.ready = '';
        if (matchMedia('(prefers-reduced-motion: reduce)').matches) { seek(total); state('ended'); }
        else { state('playing'); setTimeout(function() { if (figure.dataset.state === 'playing') state('ended'); }, total + 200); }
        toggle.addEventListener('click', function() {
          var s = figure.dataset.state;
          if (s === 'playing') { all().forEach(function(a) { a.pause(); }); state('paused'); }
          else { all().forEach(function(a) { if (s !== 'paused') a.currentTime = 0; a.play(); }); state('playing'); }
        });
        var scrub = function(x) { var b = stage.getBoundingClientRect(); seek(Math.min(1, Math.max(0, (x - b.left) / b.width)) * total); };
        stage.addEventListener('pointerdown', function(e) { stage.setPointerCapture(e.pointerId); state('scrub'); scrub(e.clientX); });
        stage.addEventListener('pointermove', function(e) { if (stage.hasPointerCapture(e.pointerId)) scrub(e.clientX); });
      });
      document.querySelectorAll('form').forEach(function(form) { form.addEventListener('submit', function(event) { event.preventDefault(); }); });
    </script></body>`,
  );
  await writeFile(resolve(output, filename), html);
  console.info(resolve(output, filename));
}
