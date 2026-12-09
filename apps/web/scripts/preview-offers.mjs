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
const css = await readFile(resolve(root, "src/offers/offers.css"), "utf8");
await mkdir(output, { recursive: true });
for (const [source, filename] of [
  ["offers/index.html", "index.html"],
  ["offers/restoration/index.html", "restoration.html"],
  ["offers/zone-0/index.html", "zone-0.html"],
]) {
  let html = offerDocument(await readFile(resolve(root, source), "utf8"));
  html = html
    .replace(/<script type="module"[^>]*><\/script>/, "")
    .replace("</head>", `<style>${css}</style></head>`)
    .replaceAll('href="/offers/restoration"', 'href="restoration.html"')
    .replaceAll('href="/offers/zone-0"', 'href="zone-0.html"')
    .replaceAll('href="/offers"', 'href="index.html"')
    .replaceAll('href="/landing.html"', 'href="index.html"')
    .replace(
      '<div class="form-grid">',
      '<p class="form-privacy small" role="note">Preview only — this form does not send or store anything.</p><div class="form-grid">',
    );
  // Only the animation pause control is interactive. No fetch, imports or external assets.
  html = html.replace(
    "</body>",
    `<script>
      document.querySelectorAll('.motion-toggle').forEach(function(button) {
        button.addEventListener('click', function() {
          var scene = button.closest('.scene');
          var paused = scene.dataset.paused !== 'true';
          button.textContent = paused ? 'Play animation' : 'Pause animation';
          scene.dataset.paused = String(paused);
        });
      });
      document.querySelectorAll('form').forEach(function(form) { form.addEventListener('submit', function(event) { event.preventDefault(); }); });
    </script></body>`,
  );
  await writeFile(resolve(output, filename), html);
  console.info(resolve(output, filename));
}
