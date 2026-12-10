#!/usr/bin/env node
/**
 * Shareable copies of the lab pages: each page as a folder with a root index.html and only the
 * files it loads (scripts, styles, worker, posters, font), all on relative paths.
 *   node apps/web/scripts/preview-lab.mjs /absolute/output/directory
 * Output: <dir>/hillside/… and <dir>/robot-eye/…
 */
import { cp, mkdir, readdir, readFile, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";

const root = fileURLToPath(new URL("../", import.meta.url));
const output = resolve(process.argv[2] ?? "dist-lab-preview");
const staging = join(output, ".build");
await rm(output, { recursive: true, force: true });

/** Node cannot import TypeScript directly: renderers load through Vite's SSR build instead. */
async function renderer(path) {
  return import(`${root}${path}`).catch(async () => {
    const ssr = await build({
      root,
      configFile: false,
      logLevel: "error",
      build: { ssr: resolve(root, path), write: false, minify: false },
    });
    const chunk = ssr.output.find((item) => item.type === "chunk" && item.isEntry);
    if (!chunk) throw new Error(`${path} did not build`);
    return import(`data:text/javascript;base64,${Buffer.from(chunk.code).toString("base64")}`);
  });
}
const { labDocument } = await renderer("src/lab/page.ts");
// /lab/hillside is the restoration offer page (its 3D hero); robot's eye is the lab shell.
const { offerDocument } = await renderer("src/offers/page.ts");

await build({
  root,
  configFile: false,
  base: "./",
  logLevel: "error",
  publicDir: false,
  resolve: { alias: { "@": resolve(root, "src") } },
  plugins: [
    {
      name: "lab-pages",
      transformIndexHtml: { order: "pre", handler: (html) => labDocument(offerDocument(html)) },
    },
  ],
  build: {
    outDir: staging,
    emptyOutDir: true,
    target: "es2022",
    rolldownOptions: {
      input: {
        hillside: resolve(root, "lab/hillside/index.html"),
        robotEye: resolve(root, "lab/robot-eye/index.html"),
      },
    },
  },
});

const relink = (text) =>
  text
    .replaceAll("../../assets/", "assets/")
    .replace(/<link rel="icon"[^>]*>/, "")
    .replaceAll('"/fonts/', '"fonts/')
    .replaceAll("url(/fonts/", "url(../fonts/")
    .replaceAll('url("/fonts/', 'url("../fonts/')
    .replace(/"\/lab\/((?:hillside|robot-eye)-(?:tall|wide)\.webp)"/g, '"$1"');

for (const page of ["hillside", "robot-eye"]) {
  const dir = join(output, page);
  await mkdir(join(dir, "fonts"), { recursive: true });
  await cp(join(staging, "assets"), join(dir, "assets"), { recursive: true });
  for (const file of await readdir(join(dir, "assets"))) {
    if (/\.(css|js)$/.test(file)) {
      const path = join(dir, "assets", file);
      await writeFile(path, relink(await readFile(path, "utf8")));
    }
  }
  const html = await readFile(join(staging, "lab", page, "index.html"), "utf8");
  // The preview has no offer pages beside it: the links stay on the page.
  const local = relink(html)
    .replaceAll('href="/offers/restoration#reserve"', 'href="#pricing"')
    .replaceAll('href="/offers"', 'href="#main"');
  await writeFile(join(dir, "index.html"), local);
  for (const size of ["tall", "wide"]) {
    await cp(join(root, "public/lab", `${page}-${size}.webp`), join(dir, `${page}-${size}.webp`));
  }
  await cp(
    join(root, "public/fonts/bricolage-grotesque-latin.woff2"),
    join(dir, "fonts/bricolage-grotesque-latin.woff2"),
  );
  console.info(dir);
}
await rm(staging, { recursive: true, force: true });
