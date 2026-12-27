// node tools/bench/instant.mjs [--cpu] [--loopback]
// Build the same receiver for Chromium and the single-pixel CPU reference.
// Neither mode needs a server, a phone, a credential or a production room.
import { createRequire } from "node:module";
import { dirname, resolve } from "node:path";
import { runInThisContext } from "node:vm";

const web = createRequire(new URL("../../apps/web/package.json", import.meta.url));
const { build } = await import(web.resolve("vite"));
const [bundle] = await build({
  configFile: false,
  logLevel: "error",
  resolve: { alias: { three: resolve(dirname(web.resolve("three")), "three.module.js") } },
  build: {
    lib: {
      entry: resolve(import.meta.dirname, "instant-render.mjs"),
      name: "Instant",
      formats: ["iife"],
    },
    write: false,
    minify: false,
  },
});
const script = bundle.output[0].code;
const cpu = process.argv.includes("--cpu");
const loopback = process.argv.includes("--loopback");
// Reuse the JPEG codec in the pinned Playwright installation.
const playwright = createRequire(web.resolve("@playwright/test"));
const core = createRequire(playwright.resolve("playwright"));
const { jpegjs } = core(resolve(dirname(core.resolve("playwright-core")), "lib/utilsBundle.js"));
const photos = [
  [230, 40, 20],
  [20, 210, 40],
].map(([r, g, b]) => {
  const data = Buffer.alloc(320 * 240 * 4);
  for (let i = 0; i < data.length; i += 4) data.set([r, g, b, 255], i);
  return jpegjs.encode({ width: 320, height: 240, data }, 55).data.toString("base64");
});
const options = { cpu, loopback, photos };
let result;
if (cpu) {
  globalThis.createImageBitmap = async (blob) => ({
    ...jpegjs.decode(Buffer.from(await blob.arrayBuffer())),
    close() {
      this.data = null;
    },
  });
  const bench = runInThisContext(script + "\nInstant");
  result = await bench.simulate(options);
} else {
  const browser = await web("@playwright/test").chromium.launch({
    args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"],
  });
  try {
    const page = await browser.newPage();
    await page.addScriptTag({ content: script });
    result = await page.evaluate((opts) => globalThis.Instant.simulate(opts), options);
  } finally {
    await browser.close();
  }
}
console.info(JSON.stringify({ cpu, loopback, ...result }, null, 2));
