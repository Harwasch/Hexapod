import { mkdir, stat } from "node:fs/promises";
import { createRequire } from "node:module";
import { preview } from "./screen-preview.mjs";
import { paletteFor, print } from "./print.mjs";
const test = createRequire(
  import.meta.resolve("../../../web/node_modules/@playwright/test/index.mjs"),
);
const { PNG } = createRequire(test.resolve("playwright"))("playwright-core/lib/utilsBundle");
const out = new URL("flight-screen/a2/", import.meta.url);
await mkdir(out, { recursive: true });
let bytes = 0;
async function save(file, { width, height, data }, colors) {
  const path = new URL(file + ".png", out);
  await print(path, width, height, data, colors);
  bytes += (await stat(path)).size;
}
await preview(async (page, open) => {
  const shots = [];
  async function group(size, prefix, states, large = false) {
    const images = [];
    for (const state of states) {
      await open("a2", size, state, large);
      images.push(PNG.sync.read(await page.screenshot()));
    }
    // Identical exposed pixels stay identical even after indexing to PNG.
    const colors = paletteFor(Buffer.concat(images.map((i) => i.data)));
    for (const [i, id] of states.entries()) {
      shots.push(prefix + id);
      await save(prefix + id, images[i], colors);
    }
  }
  const basic = ["explore", "question", "clear"];
  await group([393, 852], "", [...basic, "paused", "home", "lost", "camera"]);
  await group([375, 667], "375-", basic);
  await group([430, 932], "430-", basic);
  await group([320, 568], "large-", ["question"], true);
  await page.route("**/proof/*.png", (r) =>
    r.fulfill({ path: new URL(r.request().url().split("/").pop(), out).pathname }),
  );
  await page.setViewportSize({ width: 1492, height: 978 });
  const row = (names) => names.map((name) => `<img src="/proof/${name}.png">`).join("");
  await page.setContent(`<style>
    @font-face{font-family:Instrument;src:url(../../App/Fonts/InstrumentSans-SemiBold.ttf)}
    body{margin:0;padding:15px 18px;color:#eee;background:#262829;font:16px Instrument}
    section{display:flex;gap:14px;margin-top:10px;align-items:start}img{border-radius:10px;width:196px}
    div{margin-top:20px;display:grid;grid-template-columns:630px 630px 1fr}
    </style>Glide &nbsp; / &nbsp; 393 × 852<section>${row(shots.slice(0, 7))}</section>
    <div><span>375 × 667</span><span>430 × 932</span><span>320 × 568 · 145%</span></div>
    <section>${row(shots.slice(7))}</section>`);
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.all([...document.images].map((i) => i.decode()));
  });
  await save("../a2", PNG.sync.read(await page.screenshot()));
  console.log(shots.length, "stills and contact sheet", bytes, "bytes");
  if (bytes >= 15_000_000) throw Error("Proofs exceed 15 MB");
});
